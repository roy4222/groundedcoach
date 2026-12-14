"""D6a 步驟 1：報告四段的事實骨架。純函式，不碰 MCP、不碰語言模型。

介面（ROY-654 定）：

    build_candidates(session, rules, judge_results, policy, rest_advice=None, lang="en",
                     passing=None, fixable=None) -> CoachDraft

- 四段：這組概況、要改的（新手最多 2 個、其他最多 3 個）、做得好的（最多 1 個）、下一組建議（含休息秒數）；
  看不到的項目另放 cannot_judge，不佔名額；被名額擠掉的放 omitted，不是消失。
- 數字、規則代號、休息秒數都由這裡填；每句先填規則檔內建的訊息，不叫語言模型也是一份合法的報告
  （CoachDraft.to_report()）。步驟 2 的 Coach 只換掉句子的 text。
- 候選從哪來：每下的 `rule_checks`（D2d）優先；沒有就退回 `flags`，但只認規則檔裡有的代號，
  而且數據列的值要真的越過門檻才當證據。退件原因（low_confidence 之類）不是規則，只進概況。
- 證據的欄位一定是那一下數據列的頂層純量欄位（和查核 C5 一致：metrics、rule_checks 這類巢狀值不認）。
  欄位不在、或值沒越過門檻 → 這一下不當證據，記在 errors。
- 決策模型的答案只並列放進 basis（kind=both），不在這裡判定規則和模型誰對（D6b4）。
- 只計入的下（counted）會產生候選；check_ids 照 `r<第幾下>:<rule_id>`，對得上 D6b5 每下×每條規則的檢查列。
- 做得好的（ROY-759）：只能指到每一下都「通過」的規則。`passing` 是通過的檢查列 id（D6b5 檢查列
  outcome＝ok：規則沒觸發、和決策模型的裁定也能講）；給了就照它挑，沒給（None）只看規則。
  句子說「通過「檢查名稱」這項檢查」，名稱用 verifier/templates.py 的 CHECK_NAMES（中性的名稱），
  不用規則檔的訊息、也不用缺點的名字（那是要改的提醒，放在做得好會自相矛盾）。
- 要改的、下一組只引用能講的檢查（ROY-776）：`fixable` 是 D6b5 檢查列 outcome＝fix 的 id（規則有旗標、
  和決策模型的裁定也能講）。查核擋句的單位是句子引用的檢查，所以：
  - 一條規則有的下能講、有的下不能講 → 句子只引用能講的那幾下；
  - 一下都不能講（或這一場的主要視角不是規則要的，查核 C3 會擋）→ 照舊放全部的下，排在能講的後面，
    不看嚴重度、不算名額、一律放進要改的交給查核擋（擋下的進 removed 與 cannot_judge；查核後
    sections.to_fix 只列留下的句子，名額不會超過）。不會被記成 omitted（over_quota 或
    below_min_severity；前端把 omitted 畫成小提醒）：嚴重度不到 policy 門檻也一樣（ROY-801）。
    能講的照舊：嚴重度不到記 below_min_severity、名額滿記 over_quota；
  - 下一組的重點是要改的裡排最前面、能講的那條；要改的都不能講時，改用被擠掉的候選裡能講的那條。
    不能講、嚴重度又不到門檻的候選不當重點，也不觸發改用被擠掉的那條（能講時它也不會當重點；ROY-801）。
  沒給（None）就每下都當能講（舊行為）。
- 句子照 lang：中文報告的項目名稱用 verifier/templates.py 的 TOPIC_NAMES_ZH，不放英文代號。

`rules` 可以是規則檔（exercises/<動作>/rules.json，`form_checks[].id`）或 standards resource 的內容
（`gc://standards/rules/{exercise}`，`rules[].rule_id`）。
`judge_results`、`rest_advice` 的格式（40、45 站要照這個放進 ctx.data）寫在 agents/coach.py 的
DATA_JUDGE、DATA_REST 旁邊。對不到規則的題目記 errors（judge_unmapped），不默默丟掉。
`policy` 照 C1c（profile_get_policy）：level、max_to_fix、tone、report_min_severity、escalate_joints、cautions。

指令：`uv run python -m groundedcoach.agents.claims --session <檔> --rules <檔> --policy <檔> …`
印出候選清單與「有根據的候選數／總數」。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard

from groundedcoach.counting.rep_table import OPS
from groundedcoach.errors import GCError
from groundedcoach.schema.coach import (
    CANNOT_JUDGE_CODES,
    SENTENCE_FIELDS,
    SEVERITIES,
    Section,
)
from groundedcoach.verifier.checks.c4_rule_exists import REJECT_REASONS
from groundedcoach.verifier.templates import UNNAMED_TOPIC_ZH, check_name, topic_name

LANGS = ("en", "zh")
SCHEMA_VERSION = "1.1"  # 合約 C1 的 SCHEMA_VERSION（測試會對匯出檔的 const）
MAX_TO_FIX = 3  # 合約上限
BEGINNER_MAX_TO_FIX = 2
DEFAULT_LEVEL = "beginner"  # policy 沒給 level 時（C1c：沒填背景＝新手）
DEFAULT_SEVERITY = "medium"
TEMPO_SEVERITY = "low"  # 特徵是秒數（節奏）的規則預設嚴重度
MODEL_THRESHOLD = 0.7  # 合約 judge：≥0.7 算 yes（提案門檻、未校正）
# D2d rule_checks 的 unobservable 原因（合約 session.ts RuleCheck.reason）
RULE_CHECK_REASONS = ("view_not_supported", "joint_out_of_frame", "low_confidence")
JUDGED = ("flagged", "ok", "ok_no_value", "bad")  # 這幾種狀態＝規則判得出來（不進 cannot_judge）
# 草稿階段查核還沒跑：合約 verifier 欄要有值，用「還沒查」標，不假裝 verified
PENDING_VERIFIER: dict[str, Any] = {
    "status": "undecidable",
    "inner_verdict": "unsupported",
    "check": None,
    "reason": "Coach draft; the verifier has not run yet.",
    "reason_code": "not_verified",
    "original_text": None,
}

_VIEW_NAME = {
    "en": {"front": "front", "side": "side", "34": "three-quarter", "unknown": "unknown"},
    "zh": {"front": "正面", "side": "側面", "34": "斜側面", "unknown": "未知"},
}
_REJECT_PHRASE = {
    "en": {
        "outside_set": "outside the set",
        "partial_range": "partial range",
        "low_confidence": "hard to see on camera",
        "too_fast": "too fast",
        "too_slow": "too slow",
        "paused": "paused",
    },
    "zh": {
        "outside_set": "在組外",
        "partial_range": "幅度不完整",
        "low_confidence": "鏡頭看不清楚",
        "too_fast": "太快",
        "too_slow": "太慢",
        "paused": "停頓",
    },
}
_CANNOT_JUDGE_TEXT = {
    "en": {
        "view_not_supported": "{topic} needs a {views} view; this video is a {view} view.",
        "joint_out_of_frame": "{topic}: the joints it needs were out of frame.",
        "low_confidence": "{topic}: the camera could not see the joints clearly enough.",
        "no_data": "{topic}: this set has no measurement for it.",
        "model_cannot_see": "{topic}: the form model could not see it in the key frames.",
        "unobservable_by_design": "{topic} cannot be measured from body keypoints.",
    },
    "zh": {
        "view_not_supported": "{topic}要{views}視角，這支影片是{view}。",
        "joint_out_of_frame": "{topic}：需要的關節不在畫面裡。",
        "low_confidence": "{topic}：鏡頭看不清楚需要的關節。",
        "no_data": "{topic}：這一組沒有它的量測值。",
        "model_cannot_see": "{topic}：決策模型在關鍵幀裡看不到。",
        "unobservable_by_design": "{topic}：骨架點量不到。",
    },
}
_UNIT_WORD = {
    "en": {"_deg": "degrees", "_sec": "seconds", "_norm": "torso lengths", "_pct": "percent"},
    "zh": {"_deg": "度", "_sec": "秒", "_norm": "倍軀幹長", "_pct": "%"},
}
# 休息建議沒有給依據文字時的說法（level、value_status 是代號，中文報告換成字）
_LEVEL_ZH = {"beginner": "新手", "intermediate": "中階", "advanced": "進階"}
_VALUE_STATUS_ZH = {"proposed": "提案值", "source": "有出處的值"}


class ClaimsError(GCError, ValueError):
    """輸入的格式不對（不是資料裡的錯：資料的錯記在 CoachDraft.errors）。"""


# ---- 規則 -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Cond:
    feature: str
    op: str
    value: float

    def met(self, x: Any) -> bool:
        return _is_num(x) and OPS[self.op](x, self.value)

    def show(self) -> str:
        return f"{self.op} {_num_text(self.value)}"


@dataclass(frozen=True)
class Rule:
    id: str
    feature: str
    op: str
    value: float
    value_status: str
    source_url: str | None
    views: tuple[str, ...]
    joints: tuple[str, ...]
    message: Mapping[str, str]
    or_conds: tuple[Cond, ...] = ()
    severity: str | None = None
    joint: str | None = None  # 句子的 joint；規則沒寫就取 required_joints 第一個

    @property
    def primary(self) -> Cond:
        return Cond(self.feature, self.op, self.value)

    @property
    def conds(self) -> tuple[Cond, ...]:
        return (self.primary, *self.or_conds)

    def cond_for(self, feature: str) -> Cond | None:
        return next((c for c in self.conds if c.feature == feature), None)

    @property
    def sentence_joint(self) -> str | None:
        return self.joint or (self.joints[0] if self.joints else None)

    @property
    def is_tempo(self) -> bool:
        return self.feature.endswith("_sec")


@dataclass(frozen=True)
class RuleSet:
    exercise: str | None
    rules: Mapping[str, Rule]  # 照規則檔順序
    unobservable: tuple[str, ...] = ()

    def order(self, rule_id: str) -> int:
        return list(self.rules).index(rule_id)


def _is_num(x: Any) -> TypeGuard[float]:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def _cond(raw: Mapping[str, Any], where: str) -> Cond:
    try:
        feature, op, value = raw["feature"], raw["op"], raw["value"]
    except KeyError as e:
        raise ClaimsError(f"{where}: missing {e.args[0]}") from None
    if op not in OPS or not _is_num(value) or not isinstance(feature, str):
        raise ClaimsError(f"{where}: bad condition {feature!r} {op!r} {value!r}")
    return Cond(feature, op, float(value))


def _rule(raw: Mapping[str, Any], where: str) -> Rule:
    rid = raw.get("rule_id") or raw.get("id")
    if not isinstance(rid, str) or not rid:
        raise ClaimsError(f"{where}: rule without id")
    main = _cond(raw, f"{where} {rid}")
    extra: Mapping[str, Any] = raw["extra"] if isinstance(raw.get("extra"), Mapping) else {}
    ors = raw.get("or", extra.get("or")) or []
    source = raw.get("source")
    source_url = source.get("url") if isinstance(source, Mapping) else source
    views = raw.get("applicable_views", raw.get("required_view")) or []
    message = raw.get("message") or {}
    return Rule(
        id=rid,
        feature=main.feature,
        op=main.op,
        value=main.value,
        value_status=str(raw.get("value_status") or "proposed"),
        source_url=source_url if isinstance(source_url, str) and source_url else None,
        views=tuple(views),
        joints=tuple(raw.get("required_joints") or ()),
        message={k: str(v) for k, v in message.items()},
        or_conds=tuple(_cond(o, f"{where} {rid}.or") for o in ors),
        severity=raw.get("severity", extra.get("severity")),
        joint=raw.get("joint", extra.get("joint")),
    )


def normalize_rules(rules: Any) -> RuleSet:
    """規則檔或 standards resource 的內容 → RuleSet。"""
    if isinstance(rules, RuleSet):
        return rules
    if not isinstance(rules, Mapping):
        raise ClaimsError(f"rules must be a dict, got {type(rules).__name__}")
    raw: Mapping[str, Any] = rules
    items = raw.get("form_checks", raw.get("rules"))
    if not isinstance(items, list):
        raise ClaimsError("rules: need form_checks[] (rules.json) or rules[] (standards)")
    out: dict[str, Rule] = {}
    for i, item in enumerate(items):
        r = _rule(item, f"rules[{i}]")
        if r.id in out:
            raise ClaimsError(f"rules: duplicate rule id {r.id!r}")
        out[r.id] = r
    return RuleSet(raw.get("exercise"), out, tuple(raw.get("unobservable") or ()))


# ---- policy ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Policy:
    level: str
    max_to_fix: int
    tone: str | None
    min_severity: str
    escalate_joints: tuple[str, ...]
    cautions: tuple[Mapping[str, Any], ...]
    defaulted: bool  # policy 缺 level，用了新手預設


def normalize_policy(policy: Mapping[str, Any] | None) -> Policy:
    p = dict(policy or {})
    level = p.get("level")
    defaulted = not isinstance(level, str) or not level
    level = DEFAULT_LEVEL if defaulted else str(level)
    limit = BEGINNER_MAX_TO_FIX if level == "beginner" else MAX_TO_FIX
    raw_max = p.get("max_to_fix")
    max_to_fix = raw_max if isinstance(raw_max, int) and not isinstance(raw_max, bool) else limit
    max_to_fix = max(1, min(max_to_fix, limit))  # 新手最多 2、其他最多 3：policy 寫更多也不放寬
    min_sev = p.get("report_min_severity")
    cautions = tuple(c for c in p.get("cautions") or [] if isinstance(c, Mapping) and c.get("text"))
    return Policy(
        level=level,
        max_to_fix=max_to_fix,
        tone=p.get("tone") if isinstance(p.get("tone"), str) else None,
        min_severity=min_sev if min_sev in SEVERITIES else SEVERITIES[0],
        escalate_joints=tuple(p.get("escalate_joints") or ()),
        cautions=cautions,
        defaulted=defaulted,
    )


# ---- 每一下的發現 ---------------------------------------------------------------------


@dataclass(frozen=True)
class Finding:
    """某一下 × 某條規則：flagged（有證據）、ok（有值、沒越過）、unobservable、bad（證據不成立）。"""

    rep: int
    rule_id: str
    # flagged：有證據；ok：數據列有值、沒越過；ok_no_value：rule_checks 說 ok 但數據列沒有頂層值
    # （判得出來，但不能當做得好的證據）；unobservable；no_data；bad：證據不成立（已記 errors）
    status: str
    field: str | None = None
    value: float | None = None
    cond: Cond | None = None
    reason: str | None = None  # unobservable 的原因代碼
    trigger: str | None = None  # flagged 時：primary 或 or:<feature>（合約的 triggered_by）
    primary_value: float | None = None  # 這一下主條件特徵的值（basis.rule.value 寫它）
    ev: dict[str, Any] | None = None  # flagged 時句子引用的 evidence（頂層數字，或 flags）

    @property
    def num(self) -> float:
        """flagged、ok 一定有值。"""
        assert self.value is not None, (self.rep, self.rule_id, self.status)
        return self.value


@dataclass
class _Ctx:
    rs: RuleSet
    errors: list[dict[str, Any]] = field(default_factory=list)

    def error(self, code: str, message: str, rule_id: str | None) -> None:
        self.errors.append({"code": code, "message": message, "rule_id": rule_id})


def _row_scalar(row: Mapping[str, Any], fld: str) -> tuple[bool, Any]:
    """(有沒有這個頂層純量欄位, 值)。巢狀的 metrics、rule_checks 不算（和查核 C5 一致）。"""
    if fld not in row:
        return False, None
    v = row[fld]
    return (not isinstance(v, dict | list)), v


def _evidence(
    ctx: _Ctx,
    row: Mapping[str, Any],
    rule: Rule,
    conds: Sequence[Cond],
    primary_fallback: Any = None,
) -> Finding:
    """在數據列裡找第一個越過門檻的條件。都沒有 → bad，並記 errors。

    primary_fallback：數據列沒有主條件特徵的頂層值時，basis 用的主條件值（rule_checks 的 value）。
    """
    rep = int(row["rep"])
    has_p, pv = _row_scalar(row, rule.feature)
    primary = float(pv) if has_p and _is_num(pv) else None
    if primary is None and _is_num(primary_fallback):
        primary = float(primary_fallback)
    present = []
    for c in conds:
        has, v = _row_scalar(row, c.feature)
        if has and _is_num(v):
            present.append((c, v))
            if c.met(v):
                trigger = "primary" if c == rule.primary else f"or:{c.feature}"
                ev = {"rep": rep, "field": c.feature, "value": _plain(float(v))}
                return Finding(
                    rep, rule.id, "flagged", c.feature, float(v), c, None, trigger, primary, ev
                )
    if present:
        shown = ", ".join(f"{c.feature}={_num_text(v)} (needs {c.show()})" for c, v in present)
        ctx.error(
            "evidence_below_threshold",
            f"rep {rep} {rule.id}: {shown}; not used as evidence",
            rule.id,
        )
    else:
        missing = ", ".join(c.feature for c in conds)
        ctx.error(
            "evidence_field_missing",
            f"rep {rep} {rule.id}: no top-level value for {missing} in the rep row",
            rule.id,
        )
    return Finding(rep, rule.id, "bad")


def _rc_primary_value(rule: Rule, rc: Mapping[str, Any]) -> Any:
    """rule_checks 這筆的 value 是不是主條件的值：看它記的 feature。D2d（PM 12/11）flagged 那筆
    記「觸發的那個條件」，或條件觸發時 value 是或條件的值，不能當主條件值 ⇒ None。"""
    pv = rc.get("value")
    return pv if rc.get("feature", rule.feature) == rule.feature and _is_num(pv) else None


def _rule_check_evidence(
    ctx: _Ctx, row: Mapping[str, Any], rule: Rule, cond: Cond, rc: Mapping[str, Any]
) -> Finding:
    """rule_checks 說 flagged 的那一下：用實際觸發的那個條件當證據。

    - 觸發的特徵是數據列頂層欄位（例 trunk_swing_deg）→ 引用那個數字，而且要真的過門檻。
    - 不是頂層欄位（PM 定 RepRow 頂層可放數字或 null、由 ROY-687 改合約；還沒放的數據列，
      eccentric_sec 之類只在 rule_checks／metrics）
      → 照合約範例（ROY-618 步驟 2b）引用 `{rep, "flags", <rule_id>}`，數字放在 basis.rule。
      條件：規則代號真的在這一下的 flags 裡；主條件觸發的話，rule_checks 的值要真的過門檻。
    """
    rep = int(row["rep"])
    has, _ = _row_scalar(row, cond.feature)
    if has:
        return _evidence(ctx, row, rule, [cond], _rc_primary_value(rule, rc))
    pv = _rc_primary_value(rule, rc)
    if pv is None:  # 或條件觸發：rule_checks 記的是那個條件，主條件值改從數據列頂層拿
        has_p, pv = _row_scalar(row, rule.feature)
        pv = pv if has_p else None
    primary = float(pv) if _is_num(pv) else None
    trigger = "primary" if cond == rule.primary else f"or:{cond.feature}"
    if rule.id not in (row.get("flags") or []):
        ctx.error(
            "evidence_field_missing",
            f"rep {rep} {rule.id}: no top-level value for {cond.feature}, and the rule is not in flags",
            rule.id,
        )
        return Finding(rep, rule.id, "bad")
    if trigger == "primary" and not (primary is not None and rule.primary.met(primary)):
        shown = "null" if primary is None else _num_text(primary)
        ctx.error(
            "evidence_below_threshold",
            f"rep {rep} {rule.id}: rule_checks {rule.feature}={shown} "
            f"(needs {rule.primary.show()}); not used as evidence",
            rule.id,
        )
        return Finding(rep, rule.id, "bad")
    value = primary if trigger == "primary" else None  # 「或」條件的值不在數據列，不寫
    ev = {"rep": rep, "field": "flags", "value": rule.id}
    return Finding(rep, rule.id, "flagged", cond.feature, value, cond, None, trigger, primary, ev)


def _flag_evidence(ctx: _Ctx, row: Mapping[str, Any], rule: Rule) -> Finding:
    """沒有 rule_checks、flags 有這條規則的那一下。

    - 有條件的特徵是數據列頂層欄位 → 照舊引用那個數字（要真的過門檻，_evidence）。
    - 都不是頂層欄位（例 eccentric_sec 只在計次核心裡拿來立旗標，662 的 session 不放頂層）→
      和 rule_checks 路徑一樣引用 `{rep, "flags", <rule_id>}`，數字不寫（沒有就是沒有）。
      只收單一條件的規則：有「或」條件時不知道是哪個觸發，triggered_by 寫不出來，照舊擋下。
    PM 12/11：只有規則在查的項目，清單是 Fix、To fix 卻沒講，兩邊要一致。
    """
    if any(_row_scalar(row, c.feature)[0] for c in rule.conds) or len(rule.conds) > 1:
        return _evidence(ctx, row, rule, rule.conds)
    rep = int(row["rep"])
    ev = {"rep": rep, "field": "flags", "value": rule.id}
    return Finding(
        rep, rule.id, "flagged", rule.feature, None, rule.primary, None, "primary", None, ev
    )


def _visible(row: Mapping[str, Any], joints: Iterable[str]) -> bool:
    seen = row.get("visible_joints")
    if not seen:  # 沒資料就不擋
        return True
    return all(any(v == j or v.endswith("_" + j) for v in seen) for j in joints)


def _from_rule_checks(ctx: _Ctx, row: Mapping[str, Any]) -> list[Finding]:
    rep = int(row["rep"])
    out: list[Finding] = []
    for rc in row["rule_checks"]:
        rid = rc.get("rule_id")
        rule = ctx.rs.rules.get(rid)
        if rule is None:
            ctx.error("unknown_rule", f"rep {rep}: rule_checks names {rid!r}, not in rules", None)
            continue
        status = rc.get("status")
        if status == "unobservable":
            reason = rc.get("reason") if rc.get("reason") in RULE_CHECK_REASONS else "no_data"
            out.append(Finding(rep, rid, "unobservable", reason=reason))
        elif status == "flagged":
            trig = rc.get("triggered_by") or "primary"
            if trig == "primary":
                conds = [rule.primary]
            else:
                cond = rule.cond_for(trig.removeprefix("or:"))
                if cond is None:
                    ctx.error(
                        "unknown_rule",
                        f"rep {rep} {rid}: triggered_by {trig!r} is not a condition of the rule",
                        rid,
                    )
                    continue
                conds = [cond]
            out.append(_rule_check_evidence(ctx, row, rule, conds[0], rc))
        elif status == "ok":
            has, v = _row_scalar(row, rule.feature)
            if has and _is_num(v):
                out.append(Finding(rep, rid, "ok", rule.feature, float(v), rule.primary))
            else:
                out.append(Finding(rep, rid, "ok_no_value"))
    return out


def _from_flags(ctx: _Ctx, row: Mapping[str, Any]) -> list[Finding]:
    """沒有 rule_checks 的數據列（D2d 之前）：旗標只認規則檔裡的代號，數字要真的越過門檻。"""
    rep = int(row["rep"])
    view = row.get("view")
    flags = [f for f in row.get("flags") or [] if f != row.get("reject_reason")]
    out: list[Finding] = []
    for f in flags:
        if f in REJECT_REASONS:
            continue  # 退件原因不是規則，只進概況
        if f not in ctx.rs.rules:
            ctx.error(
                "unknown_rule", f"rep {rep}: flag {f!r} is not a rule in the rules file", None
            )
    for rule in ctx.rs.rules.values():
        if rule.views and view not in rule.views:
            out.append(Finding(rep, rule.id, "unobservable", reason="view_not_supported"))
        elif not _visible(row, rule.joints):
            out.append(Finding(rep, rule.id, "unobservable", reason="joint_out_of_frame"))
        elif rule.id in flags:
            out.append(_flag_evidence(ctx, row, rule))
        else:
            has, v = _row_scalar(row, rule.feature)
            if (
                has
                and _is_num(v)
                and not any(c.met(_row_scalar(row, c.feature)[1]) for c in rule.conds)
            ):
                out.append(Finding(rep, rule.id, "ok", rule.feature, float(v), rule.primary))
            else:
                out.append(Finding(rep, rule.id, "no_data"))
    return out


def _findings(ctx: _Ctx, counted: Sequence[Mapping[str, Any]]) -> dict[str, list[Finding]]:
    by_rule: dict[str, list[Finding]] = {rid: [] for rid in ctx.rs.rules}
    for row in counted:
        found = _from_rule_checks(ctx, row) if row.get("rule_checks") else _from_flags(ctx, row)
        for f in found:
            by_rule[f.rule_id].append(f)
    return by_rule


# ---- 句子 -----------------------------------------------------------------------------


@dataclass
class CoachSentence:
    """一句話的事實與內建訊息。text 一開始是內建訊息；步驟 2 只換 text。"""

    id: str
    section: Section
    type: str
    text: str
    evidence: list[dict[str, Any]]
    rule_id: str | None = None
    joint: str | None = None
    required_view: list[str] | None = None
    check_ids: list[str] = field(default_factory=list)
    basis: dict[str, Any] = field(default_factory=lambda: _basis("none"))
    keyframes: list[str] = field(default_factory=list)
    certainty: str = "firm"
    rank_reason: dict[str, Any] | None = None
    # ---- 給語言模型與檢查用（不進報告）----
    default_text: str = ""
    facts: dict[str, Any] = field(default_factory=dict)
    allowed_numbers: tuple[float, ...] = ()
    reps: list[int] = field(default_factory=list)
    banned: tuple[str, ...] = ()  # 這句不能出現的話（做得好的：規則「要改」的訊息，ROY-759）
    sayable: bool = True  # 要改的候選：引用的檢查都能講（ROY-776）；False＝查核一定擋下

    def __post_init__(self) -> None:
        if not self.default_text:
            self.default_text = self.text

    @property
    def grounded(self) -> bool:
        """有根據：basis 有規則或模型（或次數事實），而且至少一筆 evidence（次數事實也一樣）。"""
        return self.basis["kind"] in ("rule", "model", "both", "count") and bool(self.evidence)

    def to_claim(self, verifier: Mapping[str, Any] | None = None) -> dict[str, Any]:
        out = {
            "id": self.id,
            "text": self.text,
            "type": self.type,
            "evidence": [dict(e) for e in self.evidence],
            "rule_id": self.rule_id,
            "joint": self.joint,
            "required_view": list(self.required_view) if self.required_view is not None else None,
            "section": self.section,
            "check_ids": list(self.check_ids),
            "basis": json.loads(json.dumps(self.basis)),
            "keyframes": list(self.keyframes),
            "certainty": self.certainty,
            "rank_reason": dict(self.rank_reason) if self.rank_reason else None,
            "verifier": dict(verifier or PENDING_VERIFIER),
        }
        assert tuple(out) == SENTENCE_FIELDS
        return out


def _basis(kind: str, rule: dict | None = None, model: dict | None = None) -> dict[str, Any]:
    return {"kind": kind, "rule": rule, "model": model}


def _rule_basis(rule: Rule, value: float | None, triggered_by: str | None) -> dict[str, Any]:
    """合約 RuleBasis：feature、比較、門檻、value 一律寫主條件（和檢查列一樣）；triggered_by 寫誰觸發
    （primary、or:<feature>；做得好的、沒觸發時 null）。「或」條件的實際值放在 evidence。"""
    return {
        "rule_id": rule.id,
        "feature": rule.feature,
        "op": rule.op,
        "threshold": _plain(rule.value),
        "value": _plain(value) if value is not None else None,
        "triggered_by": triggered_by,
        "value_status": rule.value_status,
        "source_url": rule.source_url,
    }


def _plain(x: float) -> float | int:
    return int(x) if float(x).is_integer() else x


def _num_text(x: float) -> str:
    return str(_plain(round(float(x), 2)))


def _humanize(code: str) -> str:
    return code.replace("_", " ")


def _measure(feature: str, lang: str) -> str:
    for suffix, word in _UNIT_WORD[lang].items():
        if feature.endswith(suffix):
            return f"{_humanize(feature.removesuffix(suffix))} ({word})"
    return _humanize(feature)


def _message(rule: Rule, lang: str) -> str:
    """規則檔內建的訊息，去掉句尾標點（組句時再加）。中文報告不退回英文訊息（ROY-759）。"""
    msg = rule.message.get(lang)
    if not msg and lang == "zh":
        name = topic_name(rule.id, lang)
        msg = f"留意「{name}」" if name else f"留意{UNNAMED_TOPIC_ZH}"
    msg = msg or rule.message.get("en") or _humanize(rule.id)
    return msg.rstrip(" .。")


def _lc_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s[:1].isupper() and not s[1:2].isupper() else s


def _reps_text(reps: Sequence[int], lang: str) -> str:
    if lang == "zh":
        return "第 " + "、".join(str(r) for r in reps) + " 下"
    return ("rep " if len(reps) == 1 else "reps ") + ", ".join(str(r) for r in reps)


def _numbers(*groups: Iterable[Any]) -> tuple[float, ...]:
    out: set[float] = set()
    for g in groups:
        for x in g:
            if _is_num(x):
                out.add(float(x))
    return tuple(sorted(out))


# ---- 句子裡的數字（claims 與 coach 的檢查共用）------------------------------------------
#
# 數字寫成文字（sixty、一百七十、六十秒）也要抓到，不然句子檢查能被繞過（審查第 1 輪建議 1）。
# - 阿拉伯數字：負號只在前面不是數字時才算（「4-6 下」是 4 和 6，不是 -6）。
# - 英文數字字 zero–thousand：twenty-five、one hundred and seventy 這種組合算一個數；
#   「four and five」是兩個數（and 只接在 hundred、thousand 後面）。
#   單獨的 one 多半是代名詞（one cue、no one）：接單位（seconds、degrees、reps…）或接在 rep 後面才算。
# - 中文數字只認：含十百千的（六十、一百七十）、「第X」、或後面接秒、度、公斤、分的；
#   所以「下一組」「一下」「兩手一起」不算。沒有十百千的連續數字照位數讀（九〇 是 90）。
#   慣用語不算：十分（很）、十足、千萬（務必）、百分之（後面的數照算）、一度（曾經）、每一分力。
# 數字後面緊接秒（seconds、sec、s、秒）或分鐘（minutes、min、分鐘、分）時記單位；「一分半」是 1.5 分鐘。

NUMBER_RE = re.compile(r"(?:(?<![\d.])-)?\d+(?:\.\d+)?")

_EN_SMALL = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
_EN_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_EN_VALUE: dict[str, int] = {
    **{w: i for i, w in enumerate(_EN_SMALL)},
    **{w: 20 + 10 * i for i, w in enumerate(_EN_TENS)},
    "hundred": 100,
    "thousand": 1000,
}
_EN_WORD = "|".join(sorted(_EN_VALUE, key=len, reverse=True))
# 一串數字字：中間只能是空白、連字號，或 and
_EN_RUN = re.compile(rf"\b(?:{_EN_WORD})(?:(?:\s+and\s+|\s+|-)(?:{_EN_WORD}))*\b", re.IGNORECASE)
# 前一個字是哪一類時，這一類可以接上去（同一個數）
_EN_FOLLOWS = {
    "unit": ("hundred", "thousand"),
    "teen": ("hundred", "thousand"),
    "tens": ("unit", "thousand"),
    "hundred": ("unit", "teen", "tens", "thousand"),
    "thousand": ("unit", "teen", "tens"),
    "zero": (),
}

_ZH_DIGIT = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}  # fmt: skip
_ZH_SCALE = {"十": 10, "百": 100, "千": 1000}
_ZH_CHARS = "".join(_ZH_DIGIT) + "".join(_ZH_SCALE)
_ZH_RUN = re.compile(rf"[{_ZH_CHARS}]+(?:點[{''.join(_ZH_DIGIT)}]+)?")
_ZH_UNIT_AFTER = re.compile(r"\s*(?:秒|度|公斤|分)")
# 慣用語：這幾個字單獨成串、後面接這些字時不是數字（十分鐘、一分半、一分三十秒照算）
_NOT_TIME = rf"(?!鐘|半|\s*[\d{_ZH_CHARS}]+\s*秒)"
_ZH_IDIOM_AFTER = {
    "十": re.compile(rf"分{_NOT_TIME}|足"),
    "千": re.compile(r"萬"),
    "百": re.compile(r"分之"),
    "一": re.compile(rf"度|分{_NOT_TIME}"),
}
# 單獨的 one 什麼時候算數字：後面接單位，或前面是 rep／set
_ONE_UNIT_AFTER = re.compile(
    r"\s*-?\s*(?:(?:seconds?|secs?|minutes?|mins?|degrees?|kg|kilos?|kilograms?|pounds?|lbs?"
    r"|percent|reps?|sets?|times?)\b|%)",
    re.IGNORECASE,
)
_ONE_AFTER_WORD = re.compile(r"\b(?:reps?|sets?)\s+$", re.IGNORECASE)

_UNIT_AFTER = re.compile(
    r"\s*-?\s*(?:(?P<sec>seconds?\b|secs?\b|s\b|秒)|(?P<min>minutes?\b|mins?\b|分鐘|分)(?P<half>半)?)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NumberHit:
    """句子裡的一個數字：原文、值、位置；後面緊接秒或分鐘時 unit 是 sec、min。"""

    text: str
    value: float
    start: int
    end: int  # 有單位時含單位（「90 seconds」整段）
    unit: str | None = None

    @property
    def seconds(self) -> float | None:
        """換算成秒；不是時間就是 None。"""
        if self.unit == "sec":
            return self.value
        if self.unit == "min":
            return self.value * 60
        return None


def _en_kind(word: str) -> str:
    v = _EN_VALUE[word]
    if v == 0:
        return "zero"
    if v >= 1000:
        return "thousand"
    if v >= 100:
        return "hundred"
    return "unit" if v < 10 else "teen" if v < 20 else "tens"


def _en_run(words: Sequence[tuple[str, int, int]]) -> list[tuple[int, int, float]]:
    """一串數字字（已轉小寫、帶位置）→ [(開始, 結束, 值)]：能接上的併成一個數，接不上就另起一個。"""
    out: list[tuple[int, int, float]] = []
    cur: list[Any] | None = None  # [開始, 結束, 已滿千的部分, 未滿千的部分, 上一個字的類別]
    for i, (w, a, b) in enumerate(words):
        if w == "and":  # 只接在 hundred、thousand 後面（one hundred and seventy）
            nxt = words[i + 1][0] if i + 1 < len(words) else ""
            if not (
                cur is not None
                and cur[4] in ("hundred", "thousand")
                and nxt in _EN_VALUE
                and _en_kind(nxt) in ("unit", "teen", "tens")
            ):
                if cur is not None:
                    out.append((cur[0], cur[1], float(cur[2] + cur[3])))
                cur = None
            continue
        kind, v = _en_kind(w), _EN_VALUE[w]
        if cur is None or kind not in _EN_FOLLOWS[cur[4]]:
            if cur is not None:
                out.append((cur[0], cur[1], float(cur[2] + cur[3])))
            cur = [a, b, 0, 0, kind]
        if kind == "hundred":
            cur[3] = (cur[3] or 1) * 100
        elif kind == "thousand":
            cur[2] += (cur[3] or 1) * 1000
            cur[3] = 0
        else:
            cur[3] += v
        cur[1], cur[4] = b, kind
    if cur is not None:
        out.append((cur[0], cur[1], float(cur[2] + cur[3])))
    return out


def _en_numbers(text: str) -> list[tuple[int, int, float]]:
    """英文數字字 → [(開始, 結束, 值)]。"""
    out: list[tuple[int, int, float]] = []
    for run in _EN_RUN.finditer(text):
        words = [
            (m.group(0).lower(), run.start() + m.start(), run.start() + m.end())
            for m in re.finditer(r"[A-Za-z]+", run.group(0))
        ]
        for a, b, v in _en_run(words):
            lone_one = text[a:b].lower() == "one"
            if lone_one and not (
                _ONE_UNIT_AFTER.match(text, b) or _ONE_AFTER_WORD.search(text, 0, a)
            ):
                continue
            out.append((a, b, v))
    return out


def _zh_value(s: str) -> float:
    whole, _, frac = s.partition("點")
    if not any(c in _ZH_SCALE for c in whole):  # 沒有十百千：照位數讀（九〇＝90）
        value = float("".join(str(_ZH_DIGIT[c]) for c in whole) or 0)
    else:
        total = part = 0
        for c in whole:
            if c in _ZH_SCALE:
                total += (part or 1) * _ZH_SCALE[c]
                part = 0
            else:
                part = _ZH_DIGIT[c]
        value = float(total + part)
    if frac:
        value += float("0." + "".join(str(_ZH_DIGIT[c]) for c in frac))
    return value


def _zh_numbers(text: str) -> list[tuple[int, int, float]]:
    """中文數字 → [(開始, 結束, 值)]；只認含十百千、「第X」、或後面接秒、度、公斤、分的。"""
    out = []
    for m in _ZH_RUN.finditer(text):
        whole = m.group(0).partition("點")[0]
        idiom = _ZH_IDIOM_AFTER.get(m.group(0))
        if idiom is not None and idiom.match(text, m.end()):
            continue
        ok = (
            any(c in _ZH_SCALE for c in whole)
            or (m.start() > 0 and text[m.start() - 1] == "第")
            or _ZH_UNIT_AFTER.match(text, m.end()) is not None
        )
        if ok:
            out.append((m.start(), m.end(), _zh_value(m.group(0))))
    return out


def numbers_in(text: str) -> list[NumberHit]:
    """句子裡的數字（阿拉伯數字、英文數字字、中文數字），照出現順序。"""
    spans = [(m.start(), m.end(), float(m.group(0))) for m in NUMBER_RE.finditer(text)]
    spans += _en_numbers(text) + _zh_numbers(text)
    out = []
    for a, b, value in sorted(spans):
        unit, end = None, b
        m = _UNIT_AFTER.match(text, b)
        if m and m.group("sec"):
            unit, end = "sec", m.end()
        elif m and m.group("min"):
            unit, end = "min", m.end()
            value += 0.5 if m.group("half") else 0
        out.append(NumberHit(text[a:b], value, a, end, unit))
    return out


def _numbers_in(text: str) -> list[float]:
    return [h.value for h in numbers_in(text)]


# ---- 決策模型 -------------------------------------------------------------------------


def _judge_rule(jr: Mapping[str, Any], rs: RuleSet) -> str | None:
    """這一題對到哪條規則：rule_id 或 maps_to_rule（40 站從 questions.json 帶）優先；
    沒帶就認「題號＝規則代號」或「q_<規則代號>」。maps_to_rule 是 null＝只有模型的題（對不到也正常）。"""
    rid = jr.get("rule_id") or jr.get("maps_to_rule")
    if rid:
        return rid if rid in rs.rules else None
    if "maps_to_rule" in jr and jr["maps_to_rule"] is None:
        return None
    qid = str(jr.get("question_id") or "")
    if qid in rs.rules:
        return qid
    guess = qid.removeprefix("q_")
    return guess if qid.startswith("q_") and guess in rs.rules else None


def _flatten_judge(judge_results: Any) -> list[Mapping[str, Any]]:
    """judge_results 收兩種形狀：judge_result 的清單，或 40 站（D1f）的 {第幾下: judge_result[]}
    （那一下呼叫失敗是 None）。每筆沒帶 rep 時用鍵補上。"""
    if judge_results is None:
        return []
    if isinstance(judge_results, list | tuple):
        items = list(judge_results)
    elif isinstance(judge_results, Mapping):
        items = []
        for key, results in judge_results.items():
            if results is None:
                continue
            for jr in results if isinstance(results, list | tuple) else [results]:
                rep = int(key) if str(key).isdigit() else None
                if isinstance(jr, Mapping) and "rep" not in jr and rep is not None:
                    jr = {**jr, "rep": rep}
                items.append(jr)
    else:
        raise ClaimsError(
            "judge_results must be a list of judge_result or {rep: [judge_result]}, "
            f"got {type(judge_results).__name__}"
        )
    return [j for j in items if isinstance(j, Mapping) and j.get("question_id")]


def _check_judge_mapping(ctx: _Ctx, judge: Sequence[Mapping[str, Any]]) -> None:
    """對不到規則的題目記 errors（同一題只記一次、照題號排，同一份輸入順序固定），不默默丟掉模型那一欄。"""
    seen: set[str] = set()
    for jr in sorted(judge, key=lambda j: str(j["question_id"])):
        qid = str(jr["question_id"])
        if qid in seen or _judge_rule(jr, ctx.rs) is not None:
            continue
        rid = jr.get("rule_id") or jr.get("maps_to_rule")
        if rid:
            why = f"maps to {rid!r}, which is not a rule in the rules file"
        elif "maps_to_rule" in jr and jr["maps_to_rule"] is None:
            continue  # maps_to_rule 是 null：只有模型的題，不是錯（空字串不算）
        else:
            why = (
                "has no usable maps_to_rule and its id is not a rule id "
                "(add maps_to_rule from questions.json)"
            )
        seen.add(qid)
        ctx.error(
            "judge_unmapped", f"judge question {qid!r} {why}; model answer not attached", None
        )


def _model_basis(jr: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "provider": str(jr.get("provider") or "unknown"),
        "model": str(jr.get("model") or "unknown"),
        "question_id": str(jr["question_id"]),
        "question_text": str(jr.get("question_text") or jr["question_id"]),
        "choice": jr["choice"],
        "probabilities": dict(jr["probabilities"]),
        "confidence": jr.get("confidence"),
        "threshold": MODEL_THRESHOLD,
    }


def _usable(jr: Mapping[str, Any]) -> bool:
    return (
        jr.get("status", "ok") == "ok"
        and bool(jr.get("judgeable"))
        and jr.get("choice") is not None
    )


# ---- 草稿 -----------------------------------------------------------------------------


@dataclass
class CoachDraft:
    """報告四段的事實骨架（欄位以合約 report 為準），加上給語言模型與檢查用的東西。"""

    session_id: str
    user_id: str
    exercise: str
    lang: str
    overview: dict[str, Any]
    overview_sentence: CoachSentence
    to_fix: list[CoachSentence]
    did_well: CoachSentence | None
    next_set: dict[str, Any]
    next_set_sentence: CoachSentence
    cannot_judge: list[dict[str, Any]]
    omitted: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    policy: Policy
    forbidden_codes: frozenset[str]
    has_flags: bool  # 有任何旗標或被退的下（不准泛稱讚）
    omitted_sentences: list[CoachSentence] = field(default_factory=list, repr=False)

    def sentences(self) -> list[CoachSentence]:
        out = [self.overview_sentence, *self.to_fix]
        if self.did_well is not None:
            out.append(self.did_well)
        out.append(self.next_set_sentence)
        return out

    def by_id(self) -> dict[str, CoachSentence]:
        return {s.id: s for s in self.sentences()}

    def grounded_count(self) -> tuple[int, int]:
        """（有根據的候選數, 候選總數）：要改的（含被擠掉的）與做得好的。"""
        cands = [*self.to_fix, *self.omitted_sentences]
        if self.did_well is not None:
            cands.append(self.did_well)
        return sum(1 for c in cands if c.grounded), len(cands)

    def to_dict(self) -> dict[str, Any]:
        """草稿層（候選清單）：腳本與證據用。"""

        def sent(s: CoachSentence) -> dict[str, Any]:
            d = s.to_claim()
            d.pop("verifier")
            d["facts"] = s.facts
            d["allowed_numbers"] = [_plain(x) for x in s.allowed_numbers]
            return d

        n_ok, n_all = self.grounded_count()
        return {
            "session_id": self.session_id,
            "exercise": self.exercise,
            "lang": self.lang,
            "policy": self._policy_out() | {"tone": self.policy.tone},
            "overview": self.overview,
            "overview_sentence": sent(self.overview_sentence),
            "to_fix": [sent(s) for s in self.to_fix],
            "did_well": sent(self.did_well) if self.did_well else None,
            "next_set": self.next_set,
            "next_set_sentence": sent(self.next_set_sentence),
            "cannot_judge": self.cannot_judge,
            "omitted": self.omitted,
            "omitted_candidates": [sent(s) for s in self.omitted_sentences],
            "errors": self.errors,
            "grounded": {"grounded": n_ok, "total": n_all},
        }

    def _policy_out(self) -> dict[str, Any]:
        return {"level": self.policy.level, "max_to_fix": self.policy.max_to_fix}

    def to_report(
        self,
        *,
        removed: Sequence[Mapping[str, Any]] = (),
        extra_errors: Sequence[Mapping[str, Any]] = (),
        meta: Mapping[str, Any] | None = None,
        job_id: str = "local",
    ) -> dict[str, Any]:
        """合約 report。句子用目前的 text（沒叫語言模型時就是內建訊息）。

        trace 由 D1e 補、reps 由 62 站（D6b5）填、system1 由 80 站填；這裡給空值。
        """
        sections = {
            "overview": {
                "sentence_id": self.overview_sentence.id,
                **{k: self.overview[k] for k in ("reps_counted", "reps_rejected", "view")},
                "duration_sec": self.overview["duration_sec"],
                "framing_ok": self.overview["framing_ok"],
            },
            "to_fix": [s.id for s in self.to_fix],
            "did_well": self.did_well.id if self.did_well else None,
            "next_set": {
                "sentence_id": self.next_set_sentence.id,
                "focus_rule_id": self.next_set["focus_rule_id"],
                "rest_sec": self.next_set["rest_sec"],
                "rest_basis": self.next_set["rest_basis"],
            },
        }
        return {
            "summary": self.overview_sentence.text,
            "claims": [s.to_claim() for s in self.sentences()],
            "cannot_judge": [
                {"topic": c["topic"], "reason": c["reason"]} for c in self.cannot_judge
            ],
            "next_set_tip": self.next_set_sentence.text,
            "lang": self.lang,
            "schema_version": SCHEMA_VERSION,
            "session_id": self.session_id,
            "user_id": self.user_id,
            "exercise": self.exercise,
            "trace": {"job_id": job_id, "total_ms": 0, "stages": []},
            "system1": None,
            "removed": [dict(r) for r in removed],
            "omitted": [dict(o) for o in self.omitted],
            "errors": [dict(e) for e in [*self.errors, *extra_errors]],
            "meta": dict(
                meta
                or {
                    "source": "coach",
                    "verified_by": None,
                    "prompt_ref": None,
                    "llm_fallback": True,
                    "model": None,
                }
            ),
            "policy": self._policy_out(),
            "sections": sections,
            "reps": [],
        }


def build_candidates(
    session: Mapping[str, Any],
    rules: Any,
    judge_results: Sequence[Mapping[str, Any]] | Mapping[Any, Any] | None,
    policy: Mapping[str, Any] | None,
    rest_advice: Mapping[str, Any] | None = None,
    lang: str = "en",
    passing: Collection[str] | None = None,
    fixable: Collection[str] | None = None,
) -> CoachDraft:
    if lang not in LANGS:
        raise ClaimsError(f"lang must be one of {LANGS}, got {lang!r}")
    if not isinstance(session, Mapping) or not isinstance(session.get("reps"), list):
        raise ClaimsError("session must be a dict with reps[]")
    rs = normalize_rules(rules)
    pol = normalize_policy(policy)
    ctx = _Ctx(rs)
    if pol.defaulted:
        ctx.error("policy_default", "policy has no level; using beginner defaults", None)
    reps = [r for r in session["reps"] if isinstance(r, Mapping) and "rep" in r]
    counted = [r for r in reps if r.get("counted")]
    rejected = [r for r in reps if not r.get("counted")]
    summary = session.get("summary") or {}
    view = summary.get("dominant_view") or _most_common(r.get("view") for r in reps) or "unknown"
    keyframes = session.get("keyframes") or []

    by_rule = _findings(ctx, counted)
    judge = _flatten_judge(judge_results)
    _check_judge_mapping(ctx, judge)

    # ---- 要改的候選 ----
    cands: list[tuple[tuple, CoachSentence]] = []
    for rid, finds in by_rule.items():
        flagged = [f for f in finds if f.status == "flagged"]
        if not flagged:
            continue
        rule = rs.rules[rid]
        sayable = _sayable(rule, flagged, view, fixable)
        cands.append(
            _fix_candidate(rule, sayable or flagged, pol, judge, rs, keyframes, lang, bool(sayable))
        )
    cands.sort(key=lambda kc: kc[0])
    to_fix: list[CoachSentence] = []
    focusable: list[CoachSentence] = []  # 下一組可以挑的要改候選（ROY-801，見 _focus）
    omitted: list[dict[str, Any]] = []
    omitted_sents: list[CoachSentence] = []
    min_sev = SEVERITIES.index(pol.min_severity)
    for _key, c in cands:
        assert c.rank_reason is not None
        below = SEVERITIES.index(c.rank_reason["severity"]) < min_sev
        if not c.sayable:
            # 不能講的先處理、不看嚴重度、不算名額（ROY-776、ROY-801）：一律放進要改的交給查核擋
            # （擋下的進 removed、cannot_judge，sections.to_fix 只列留下的句子），不會被記成 omitted 的
            # over_quota 或 below_min_severity、在前端變成確定的問題或小提醒
            to_fix.append(c)
            if not below:
                focusable.append(c)
            continue
        if below:
            reason = "below_min_severity"
        elif sum(s.sayable for s in to_fix) >= pol.max_to_fix:
            reason = "over_quota"
        else:
            to_fix.append(c)
            focusable.append(c)
            continue
        omitted.append({"rule_id": c.rule_id, "check_ids": list(c.check_ids), "reason": reason})
        omitted_sents.append(c)

    # ---- 看不到的項目 ----
    cannot = _cannot_judge(rs, by_rule, judge, view, lang)

    # ---- 做得好的 ----
    has_flags = bool(rejected) or any(
        f.status in ("flagged", "bad") for fs in by_rule.values() for f in fs
    )
    good = _did_well(rs, by_rule, counted, pol, view, lang, passing)
    if good is not None:
        good.banned = _fix_cues(rs, good.rule_id)

    # ---- 概況、下一組 ----
    overview = {
        "reps_counted": _int_or(summary.get("reps_counted"), len(counted)),
        "reps_rejected": _int_or(summary.get("reps_rejected"), len(rejected)),
        "rejected": [{"rep": r["rep"], "reason": r.get("reject_reason")} for r in rejected],
        "view": view,
        "duration_sec": float(summary.get("duration_sec") or 0.0),
        "framing_ok": (session.get("framing") or {}).get("ok"),
    }
    overview_s = _overview_sentence(overview, lang)
    focus = _focus(focusable, omitted_sents)
    next_set = _next_set(focus, rest_advice, lang)
    next_s = _next_set_sentence(focus, rs, next_set, lang)

    # ---- 句子 id：概況 s1，要改的、做得好的、下一組依序 ----
    sents = [overview_s, *to_fix, *([good] if good else []), next_s]
    for i, s in enumerate(sents, start=1):
        s.id = f"s{i}"
    for i, s in enumerate(omitted_sents, start=1):
        s.id = f"o{i}"

    forbidden = _forbidden_codes(rs, reps)
    draft = CoachDraft(
        session_id=str(session.get("session_id") or "unknown"),
        user_id=str(session.get("user_id") or "unknown"),
        exercise=str(session.get("exercise") or rs.exercise or "unknown"),
        lang=lang,
        overview=overview,
        overview_sentence=overview_s,
        to_fix=to_fix,
        did_well=good,
        next_set=next_set,
        next_set_sentence=next_s,
        cannot_judge=cannot,
        omitted=omitted,
        errors=ctx.errors,
        policy=pol,
        forbidden_codes=forbidden,
        has_flags=has_flags,
        omitted_sentences=omitted_sents,
    )
    return draft


def _int_or(x: Any, default: int) -> int:
    return int(x) if _is_num(x) else default


def _most_common(items: Iterable[Any]) -> Any:
    c = Counter(x for x in items if x)
    return c.most_common(1)[0][0] if c else None


def _severity(rule: Rule, priority: bool) -> str:
    base = rule.severity if rule.severity in SEVERITIES else None
    base = base or (TEMPO_SEVERITY if rule.is_tempo else DEFAULT_SEVERITY)
    if priority:
        base = SEVERITIES[min(SEVERITIES.index(base) + 1, len(SEVERITIES) - 1)]
    return base


def _cautions_for(rule: Rule, pol: Policy) -> list[str]:
    out = []
    for c in pol.cautions:
        joints = c.get("joints") or ([c["joint"]] if c.get("joint") else [])
        if not joints or set(joints) & set(rule.joints):
            out.append(str(c["text"]))
    return out


def _sayable(
    rule: Rule, flagged: Sequence[Finding], view: str, fixable: Collection[str] | None
) -> list[Finding]:
    """能講的那幾下（ROY-776）：檢查列 outcome＝fix（r<第幾下>:<規則>），而且這一場的主要視角是規則要的
    （查核 C3 照主要視角擋，view_unobservable）。fixable 是 None（算不出檢查列）＝每下都當能講。"""
    if fixable is None:
        return list(flagged)
    if rule.views and view not in rule.views:
        return []
    return [f for f in flagged if f"r{f.rep}:{rule.id}" in fixable]


def _focus(
    to_fix: Sequence[CoachSentence], omitted: Sequence[CoachSentence]
) -> CoachSentence | None:
    """下一組的重點（ROY-776）：要改的裡排最前面、能講的那條。要改的都不能講（查核一定擋下）時，
    改用被擠掉的候選（over_quota、below_min_severity）裡排最前面、能講的那條，不讓一條判斷不了的規則
    把下一組也拿掉；都沒有就照舊用第一條（查核換固定句）。沒有要改的 ⇒ None（維持一樣的動作）。

    `to_fix` 只放可以當重點的要改候選（ROY-801）：不能講、嚴重度又不到 policy 門檻的不算。它放進要改的
    只是為了交給查核擋；能講時它也只記 below_min_severity、下一組是 None，所以不讓它把下一組換成
    被擠掉的建議，也不讓查核把「維持一樣的動作」換成「判斷不了」的固定句。"""
    if not to_fix:
        return None
    return next((c for c in [*to_fix, *omitted] if c.sayable), to_fix[0])


def _fix_candidate(
    rule: Rule,
    flagged: Sequence[Finding],
    pol: Policy,
    judge: Sequence[Mapping[str, Any]],
    rs: RuleSet,
    keyframes: Sequence[Mapping[str, Any]],
    lang: str,
    sayable: bool = True,
) -> tuple[tuple, CoachSentence]:
    flagged = sorted(flagged, key=lambda f: f.rep)
    reps = [f.rep for f in flagged]
    priority = bool(set(rule.joints) & set(pol.escalate_joints))
    severity = _severity(rule, priority)
    cautions = _cautions_for(rule, pol) if priority else []
    evidence = [dict(f.ev or {}) for f in flagged]
    # basis：有主條件觸發的下，就取離門檻最遠的那一下（value 一定過門檻）；
    # 只有「或」條件觸發時，取「或」條件離門檻最遠的那一下，value 寫它的主條件值、triggered_by 寫 or:<特徵>
    # 只靠 flags、沒有數字的下（_flag_evidence）排在有數字的後面，basis.rule.value 照實寫 null
    prim = [f for f in flagged if f.trigger == "primary"]
    if prim:
        worst = max(prim, key=lambda f: abs(f.num - rule.value) if f.value is not None else -1.0)
    else:
        worst = max(
            flagged,
            key=lambda f: abs(f.num - f.cond.value) if f.cond and f.value is not None else 0.0,
        )
    basis_value = worst.value if prim else worst.primary_value
    model = None
    for jr in sorted(judge, key=lambda j: j.get("rep", 0)):
        if jr.get("rep") in reps and _judge_rule(jr, rs) == rule.id and _usable(jr):
            model = _model_basis(jr)
            break
    rule_basis = _rule_basis(rule, basis_value, worst.trigger)
    basis = _basis("both" if model else "rule", rule_basis, model)
    msg = _message(rule, lang)
    if lang == "en":
        text = f"{msg} ({_reps_text(reps, lang)})."
    else:
        text = f"{msg}（{_reps_text(reps, lang)}）。"
    if cautions:
        text += " " + " ".join(cautions)
    conds = {f.cond for f in flagged if f.cond}
    facts: dict[str, Any] = {
        "cue": msg,
        "reps": reps,
        "measures": [
            {
                "measure": _measure(c.feature, lang),
                "limit": c.show(),
                "values": [_plain(f.num) for f in flagged if f.cond == c and f.value is not None],
            }
            for c in sorted(conds, key=lambda c: c.feature)
        ],  # fmt: skip
        "certainty": "suggestion" if rule.value_status == "proposed" else "firm",
        "caution": " ".join(cautions) or None,
    }
    if model:
        facts["model"] = {
            "question": model["question_text"],
            "answer": model["choice"],
            "probability": model["probabilities"].get(str(model["choice"])),
        }
    probs = list(model["probabilities"].values()) if model else []
    allowed = _numbers(
        reps,
        [len(reps)],
        [f.value for f in flagged],
        [c.value for c in rule.conds],
        probs,
        [round(p * 100, 2) for p in probs],
        [basis_value] if basis_value is not None else [],
        _numbers_in(msg),
        *(_numbers_in(c) for c in cautions),
    )
    kf_ids = _keyframes_for(keyframes, reps)
    s = CoachSentence(
        id="",
        section="to_fix",
        type="tempo" if rule.is_tempo else "form",
        text=text,
        evidence=evidence,
        rule_id=rule.id,
        joint=rule.sentence_joint,
        required_view=list(rule.views) or None,
        check_ids=[f"r{r}:{rule.id}" for r in reps],
        basis=basis,
        keyframes=kf_ids,
        certainty=facts["certainty"],
        rank_reason={"severity": severity, "n_reps": len(reps), "priority_joint": priority},
        facts=facts,
        allowed_numbers=allowed,
        reps=reps,
        sayable=sayable,
    )
    # 排序：能講的 → 要優先報的關節 → 嚴重度 → 出現幾下 → 規則檔順序（同一份輸入順序固定）
    # 不能講的排最後（ROY-776）：查核一定擋下，不算名額（見 build_candidates 的名額迴圈）
    key = (not sayable, not priority, -SEVERITIES.index(severity), -len(reps), rs.order(rule.id))
    return key, s


def _keyframes_for(keyframes: Sequence[Mapping[str, Any]], reps: Sequence[int]) -> list[str]:
    mids = [k["id"] for k in keyframes if k.get("rep") in reps and k.get("role") == "mid"]
    return mids or [k["id"] for k in keyframes if k.get("rep") in reps and k.get("id")]


def _did_well(
    rs: RuleSet,
    by_rule: Mapping[str, Sequence[Finding]],
    counted: Sequence[Mapping[str, Any]],
    pol: Policy,
    view: str,
    lang: str,
    passing: Collection[str] | None = None,
) -> CoachSentence | None:
    """只能指到一條全程沒觸發、這個視角看得到、每一下的檢查都通過（passing）的規則；
    沒有就用次數的事實；0 下就沒有。句子不用規則檔的訊息（那是要改的提醒）。"""
    n = len(counted)
    if n == 0:
        return None
    eligible = [
        rs.rules[rid]
        for rid, finds in by_rule.items()
        if len(finds) == n
        and all(f.status == "ok" for f in finds)
        and (not rs.rules[rid].views or view in rs.rules[rid].views)
        and (passing is None or all(f"r{f.rep}:{rid}" in passing for f in finds))
    ]
    if eligible:
        eligible.sort(
            key=lambda r: (not (set(r.joints) & set(pol.escalate_joints)), rs.order(r.id))
        )
        rule = eligible[0]
        finds = sorted(by_rule[rule.id], key=lambda f: f.rep)
        values = [f.num for f in finds]
        worst = min(finds, key=lambda f: abs(f.num - rule.value))  # 最接近門檻的那一下
        name = check_name(rule.id, lang)  # 中性的檢查名稱，不是缺點的名字（審查第 1 輪 P1-1）
        if lang == "en":
            which = f"the {name} check" if name else "this check"
            text = f"All {n} counted reps met this cue: {which} passed."
        elif name:
            text = f"{n} 下都通過「{name}」這項檢查。"
        else:
            text = f"{n} 下都通過這項檢查。"
        return CoachSentence(
            id="",
            section="did_well",
            type="encouragement",
            text=text,
            evidence=[{"rep": f.rep, "field": f.field, "value": _plain(f.num)} for f in finds],
            rule_id=rule.id,
            joint=rule.sentence_joint,
            required_view=list(rule.views) or None,
            check_ids=[f"r{f.rep}:{rule.id}" for f in finds],
            basis=_basis("rule", _rule_basis(rule, worst.num, None)),
            certainty="suggestion" if rule.value_status == "proposed" else "firm",
            facts={
                "check_passed": name,  # 通過的那項檢查（中性名稱，不是要改的訊息；沒有是 null）
                "reps": [f.rep for f in finds],
                "measure": _measure(rule.feature, lang),
                "limit": rule.primary.show(),
                "values": [_plain(v) for v in values],
                "reps_counted": n,
            },
            allowed_numbers=_numbers([f.rep for f in finds], [n], values, [rule.value]),
            reps=[f.rep for f in finds],
        )
    text = (
        f"You finished the set with {n} counted reps."
        if lang == "en"
        else f"這組完成 {n} 下有效次數。"
    )
    # 證據：每個計入的下都沒有退件原因（null 對 null，合約與查核 C5 都認）；和概況句用被退的下對稱
    reps = sorted(int(r["rep"]) for r in counted)
    return CoachSentence(
        id="",
        section="did_well",
        type="count",
        text=text,
        evidence=[{"rep": r, "field": "reject_reason", "value": None} for r in reps],
        basis=_basis("count"),
        facts={"reps_counted": n},
        allowed_numbers=_numbers([n]),
    )


def _cannot_judge(
    rs: RuleSet,
    by_rule: Mapping[str, Sequence[Finding]],
    judge: Sequence[Mapping[str, Any]],
    view: str,
    lang: str,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    tmpl = _CANNOT_JUDGE_TEXT[lang]
    names = _VIEW_NAME[lang]

    def add(topic: str, code: str, rule: Rule | None = None) -> None:
        assert code in CANNOT_JUDGE_CODES
        views = "/".join(names.get(v, v) for v in (rule.views if rule else ()))
        name = topic_name(topic, lang)
        label = name if lang == "en" else (f"「{name}」" if name else UNNAMED_TOPIC_ZH)
        text = tmpl[code].format(topic=label, views=views, view=names.get(view, view))
        text = text[:1].upper() + text[1:]
        out.append({"topic": topic, "reason_code": code, "reason": text})

    for rid, finds in by_rule.items():
        if not finds or any(f.status in JUDGED for f in finds):
            continue  # 至少有一下判得出來（或有證據問題，已記在 errors）
        codes = [f.reason or "no_data" for f in finds]
        add(rid, _most_common(codes) or "no_data", rs.rules[rid])
    # 決策模型標不可判、又沒有對到規則的題目
    by_q: dict[str, list[Mapping[str, Any]]] = {}
    for jr in judge:
        if _judge_rule(jr, rs) is None:
            by_q.setdefault(str(jr["question_id"]), []).append(jr)
    for qid, results in by_q.items():
        if results and not any(_usable(j) for j in results):
            add(qid, "model_cannot_see")
    for item in rs.unobservable:
        add(item, "unobservable_by_design")
    return out


def _overview_sentence(ov: Mapping[str, Any], lang: str) -> CoachSentence:
    n, k = ov["reps_counted"], ov["reps_rejected"]
    phrases = _REJECT_PHRASE[lang]
    reasons = [phrases.get(r["reason"] or "", _humanize(r["reason"] or "")) for r in ov["rejected"]]
    reasons = list(dict.fromkeys(x for x in reasons if x))
    if lang == "en":
        text = f"You completed {n} counted reps."
        if k:
            was = "movement was" if k == 1 else "movements were"
            why = f" ({', '.join(reasons)})" if reasons else ""
            text += f" {k} more {was} not counted{why}."
    else:
        text = f"這組計入 {n} 下。"
        if k:
            why = f"（{'、'.join(reasons)}）" if reasons else ""
            text += f"另有 {k} 下沒算{why}。"
    rej_reps = [r["rep"] for r in ov["rejected"]]
    not_counted = [
        {"rep": r["rep"], "why": phrases.get(r["reason"] or "", _humanize(r["reason"] or ""))}
        for r in ov["rejected"]
    ]
    return CoachSentence(
        id="",
        section="overview",
        type="count",
        text=text,
        evidence=[
            {"rep": r["rep"], "field": "reject_reason", "value": r["reason"]}
            for r in ov["rejected"]
        ],
        basis=_basis("count"),
        facts={
            "reps_counted": n,
            "reps_rejected": k,
            "not_counted": not_counted,
            "view": _VIEW_NAME[lang].get(ov["view"], ov["view"]),
            "duration_sec": ov["duration_sec"],
            "framing_ok": ov["framing_ok"],
        },
        allowed_numbers=_numbers([n, k, n + k, ov["duration_sec"]], rej_reps),
    )


def _next_set(
    focus: CoachSentence | None, rest: Mapping[str, Any] | None, lang: str
) -> dict[str, Any]:
    """休息秒數只從 rest_advice（45 站）來：有就照抄 seconds 並帶依據，沒有就是 null 加原因。"""
    focus_id = focus.rule_id if focus else None
    secs = (rest or {}).get("seconds")
    if _is_num(secs) and secs >= 0:
        reason = (rest or {}).get("reason")
        basis = (rest or {}).get("basis") or {}
        text = reason.get(lang) if isinstance(reason, Mapping) else None  # 只用報告語言的那句
        if not text:
            status = basis.get("value_status") or "proposed"
            level = basis.get("level") or "unknown"
            text = (
                f"Rest advice for level {level} ({status} value)."
                if lang == "en"
                else f"依你的程度（{_LEVEL_ZH.get(level, '未知')}）給的休息建議"
                f"（{_VALUE_STATUS_ZH.get(status, '提案值')}）。"
            )
        return {"focus_rule_id": focus_id, "rest_sec": _plain(secs), "rest_basis": str(text)}
    why = (
        "No rest advice for this set (the rest-advice step gave no seconds)."
        if lang == "en"
        else "這組沒有休息建議（休息建議那一步沒有給秒數）。"
    )
    return {"focus_rule_id": focus_id, "rest_sec": None, "rest_basis": why}


def _next_set_sentence(
    focus: CoachSentence | None, rs: RuleSet, ns: Mapping[str, Any], lang: str
) -> CoachSentence:
    """下一組建議：重點是 _focus 挑的那條（要改的裡排最前面、能講的）；句子裡的數字只能是休息秒數。"""
    rest = ns["rest_sec"]
    tail = ""
    if rest is not None:
        tail = f" Rest {rest} seconds first." if lang == "en" else f"先休息 {rest} 秒。"
    if focus is None:
        head = "Next set: keep the same form." if lang == "en" else "下一組：維持一樣的動作。"
        return CoachSentence(
            id="",
            section="next_set",
            type="encouragement",
            text=head + tail,
            evidence=[],
            facts={"focus_cue": None, "rest_sec": rest},
            allowed_numbers=_numbers([rest] if rest is not None else []),
        )
    cue = _message(rs.rules[focus.rule_id or ""], lang)
    head = f"Next set: {_lc_first(cue)}." if lang == "en" else f"下一組：{cue}。"
    return CoachSentence(
        id="",
        section="next_set",
        type=focus.type,
        text=head + tail,
        evidence=[dict(e) for e in focus.evidence],
        rule_id=focus.rule_id,
        joint=focus.joint,
        required_view=list(focus.required_view) if focus.required_view else None,
        # 引用和重點那句一樣的檢查：查核照引用的檢查擋（cited_checks，ROY-776），不只看規則代號
        check_ids=list(focus.check_ids),
        basis=_basis("rule", dict(focus.basis["rule"])),
        certainty=focus.certainty,
        facts={"focus_cue": cue, "rest_sec": rest},
        # 休息秒數之外，只准規則內建訊息本身帶的數字（內建訊息原樣照抄也要過）；
        # 緊接秒、分鐘的數字一律要等於休息秒數（coach.check_text），規則訊息的數字不能拿來當秒數
        allowed_numbers=_numbers([rest] if rest is not None else [], _numbers_in(cue)),
    )


def _fix_cues(rs: RuleSet, own: str | None) -> tuple[str, ...]:
    """做得好的句子不能出現的話：每條規則「要改」的整句訊息（各語言），加上它自己指到的那條規則
    訊息裡逗號、分號切開的片段（4 個字以上，例「上臂晃動過大」）。"""
    out: set[str] = set()
    for r in rs.rules.values():
        for msg in r.message.values():
            parts = [msg, *(re.split(r"[，,；;。.]", msg) if r.id == own else ())]
            out.update(p.strip(" .。") for p in parts if len(p.strip(" .。")) >= 4)
    return tuple(sorted(out))


def _forbidden_codes(rs: RuleSet, reps: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    """句子不能出現的代號：規則代號、特徵名、旗標、退件原因、rule_checks 原因、unobservable 項。"""
    codes: set[str] = set(REJECT_REASONS) | set(RULE_CHECK_REASONS) | set(rs.unobservable)
    for r in rs.rules.values():
        codes.add(r.id)
        codes.update(c.feature for c in r.conds)
    for row in reps:
        codes.update(str(f) for f in row.get("flags") or [])
        if row.get("reject_reason"):
            codes.add(str(row["reject_reason"]))
    return frozenset(c.lower() for c in codes)


# ---- 指令 -----------------------------------------------------------------------------


def _load(path: str | None) -> Any:
    if path is None:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m groundedcoach.agents.claims", description=__doc__.split("\n")[0]
    )
    ap.add_argument("--session", required=True)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--policy", required=True)
    ap.add_argument("--judge", nargs="*", default=[], help="judge_result 檔（單筆或陣列）")
    ap.add_argument("--rest", help="rest_advice 檔")
    ap.add_argument("--lang", default="en", choices=LANGS)
    ap.add_argument("--report", help="把不叫語言模型的報告寫到這個檔")
    ap.add_argument("--quiet", action="store_true", help="不印候選清單，只印摘要")
    a = ap.parse_args(argv)
    judge: list[Any] = []
    for p in a.judge:
        d = _load(p)
        judge += d if isinstance(d, list) else [d]
    try:
        draft = build_candidates(
            _load(a.session), _load(a.rules), judge, _load(a.policy), _load(a.rest), a.lang
        )
    except (ClaimsError, OSError, json.JSONDecodeError) as e:
        print(f"claims: {e}", file=sys.stderr)
        return 2
    if not a.quiet:
        print(json.dumps(draft.to_dict(), ensure_ascii=False, indent=1))
    n_ok, n_all = draft.grounded_count()
    pct = 100.0 if n_all == 0 else 100.0 * n_ok / n_all
    print(
        f"policy={draft.policy.level} max_to_fix={draft.policy.max_to_fix} "
        f"to_fix={len(draft.to_fix)} omitted={len(draft.omitted)} "
        f"did_well={'yes' if draft.did_well else 'no'} cannot_judge={len(draft.cannot_judge)} "
        f"errors={len(draft.errors)}"
    )
    print(f"grounded candidates: {n_ok}/{n_all} ({pct:.0f}%)")
    if a.report:
        Path(a.report).write_text(
            json.dumps(draft.to_report(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(f"report written: {a.report}")
    return 0 if n_ok == n_all else 1


if __name__ == "__main__":
    sys.exit(main())
