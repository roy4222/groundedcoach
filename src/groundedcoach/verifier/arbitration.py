"""規則 × 決策模型的交叉查核（C8，ROY-683 D6b4）：同一下、同一條規則，兩邊一致才講。

裁定表在 arbitration_table.json；文件 docs/verifier/arbitration.md 的表由它產生：

  python -m groundedcoach.verifier.arbitration --markdown   印出產生的表
  python -m groundedcoach.verifier.arbitration --write      把表寫回文件的標記之間
  python -m groundedcoach.verifier.arbitration --check      文件和表不一致 ⇒ 結束碼 1

judge_results（CheckContext.judge_results）接受兩種形狀：
- judge_result 的清單：D3a judge_ask_rep 回的（rep、question_id、kind、choice、probabilities、
  judgeable、reason…），或 C1 合約的範例（多 status、type，沒有 kind、reason）；
- {"results": [...], "questions": [...]}：questions 是題目清單（D4 的 questions.json 或
  gc://standards/questions/{exercise} 的內容，取 question_id／id、type、maps_to_rule）。
沒給 questions 時用 D4 的 load_standards 讀 <GC_EXERCISES_DIR>/<exercise>/ 的題庫；題庫沒列的
題號，和規則 id 同名就當成對到那條規則。其他形狀當成沒有模型結果。
可見性題的認法和 D3a 的 is_visibility 一樣（是非題、不對到規則），或結果自己寫 kind=visibility。

模型有沒有、沒把握照 model_verdict（和報告列上的 model.verdict、C1 合約同一條）：是非題看
probabilities["true"]；單選題看裁定表當成「有」「沒有」的選項機率加總（例彎舉 none＋slight 算沒有）。
不用 confidence 欄。這是「模型回傳的選項機率」，不是校準過的機率；門檻是提案值（settings.py）。
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast, get_args

from groundedcoach.config import REPO_ROOT, load_settings
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.judge.models import is_visibility
from groundedcoach.schema import Verdict
from groundedcoach.standards.loader import QUESTIONS_FILE, RULES_FILE, load_standards
from groundedcoach.verifier.judge_results import judge_rows
from groundedcoach.verifier.settings import XCheckSettings, load_xcheck_settings

TABLE_PATH = Path(__file__).with_name("arbitration_table.json")
DOC_PATH = REPO_ROOT / "docs" / "verifier" / "arbitration.md"
MARK_BEGIN = "<!-- arbitration:begin -->"
MARK_END = "<!-- arbitration:end -->"


# ---- 裁定表 ---------------------------------------------------------------------------


def _validate_table(t: dict) -> dict:
    rule_ids = [s["id"] for s in t["rule_states"]]
    model_ids = [s["id"] for s in t["model_states"]]
    seen = [(r["rule"], r["model"]) for r in t["rows"]]
    want = [(r, m) for r in rule_ids for m in model_ids]
    if sorted(seen) != sorted(want):
        raise GCError(f"{TABLE_PATH.name}: rows must cover every rule × model pair exactly once")
    codes = t["reason_codes"]
    for r in t["rows"]:
        code = r["reason_code"]
        if r["can_say"] != (code is None) or (code is not None and code not in codes):
            raise GCError(f"{TABLE_PATH.name}: bad reason_code in row {r['rule']}×{r['model']}")
    if sorted(t["combine_order"]) != sorted(codes):
        raise GCError(f"{TABLE_PATH.name}: combine_order must list every reason code once")
    cd = t["claim_direction"]
    if cd["verdict"] not in get_args(Verdict):
        raise GCError(
            f"{TABLE_PATH.name}: claim_direction verdict must be one of {get_args(Verdict)}"
        )
    if cd["reason_code"] not in codes or not set(cd["applies_to_status"]) <= {
        r["status"] for r in t["rows"] if r["can_say"]
    }:
        raise GCError(f"{TABLE_PATH.name}: claim_direction must use a reason code and can-say rows")
    ur = t["unjudgeable_reasons"]
    by_q = [
        state
        for ex, qs in t["choice_stance"]["by_question"].items()
        if not ex.startswith("$")
        for opts in qs.values()
        for state in opts.values()
    ]
    for name, states in (
        ("choice_stance", [*t["choice_stance"]["map"].values(), *by_q]),
        ("unjudgeable_reasons", [*ur["map"].values(), ur["default"]]),
    ):
        if not set(states) <= set(model_ids):
            raise GCError(f"{TABLE_PATH.name}: {name} must map to model states")
    return t


@functools.cache
def load_table() -> dict:
    return _validate_table(json.loads(TABLE_PATH.read_text(encoding="utf-8")))


def row_for(rule_state: str, model_state: str) -> dict:
    return next(
        r for r in load_table()["rows"] if r["rule"] == rule_state and r["model"] == model_state
    )


def reason_codes() -> dict[str, str]:
    """C8 會給的原因代碼 → 白話（中文）。"""
    return {k: v["zh"] for k, v in load_table()["reason_codes"].items()}


# ---- 讀 judge_results 與題目 ----------------------------------------------------------


@dataclass(frozen=True)
class QuestionBank:
    maps: dict[str, str | None]  # 題號 → 對到的規則 id（None＝不對到規則，例拍攝提醒、可見性）
    visibility: frozenset[str]  # 可見性題的題號
    stance: dict[str, dict[str, str]] = field(default_factory=dict)  # 題號 → 選項 → 有／沒有…


EMPTY_BANK = QuestionBank({}, frozenset())


def _stance_overrides(exercise: str) -> dict[str, dict[str, str]]:
    """裁定表 choice_stance.by_question 裡這個動作的各題選項對照。"""
    by_q = load_table()["choice_stance"]["by_question"]
    qs = by_q.get(exercise) if not exercise.startswith("$") else None
    return {qid: dict(opts) for qid, opts in qs.items()} if isinstance(qs, dict) else {}


def _question_entries(doc: Any) -> list[dict]:
    items = doc.get("questions") if isinstance(doc, dict) else doc
    return [q for q in items if isinstance(q, dict)] if isinstance(items, list) else []


def _bank_from_entries(entries: list[dict], exercise: str) -> QuestionBank:
    maps: dict[str, str | None] = {}
    vis: set[str] = set()
    for q in entries:
        qid = q.get("question_id", q.get("id"))
        if not isinstance(qid, str):
            continue
        rule = q.get("maps_to_rule")
        maps[qid] = rule if isinstance(rule, str) else None
        if q.get("type") == "noul" and maps[qid] is None:  # 同 judge.models.is_visibility
            vis.add(qid)
    return QuestionBank(maps, frozenset(vis), _stance_overrides(exercise))


@functools.lru_cache(maxsize=32)
def _bank_from_standards(exercise: str, exercises_dir: str, mtimes: tuple) -> QuestionBank:
    std = load_standards(exercise, Path(exercises_dir))  # 不合格丟 GCError（同 Form Judge）
    return QuestionBank(
        {q.question_id: q.maps_to_rule for q in std.questions},
        frozenset(q.question_id for q in std.questions if is_visibility(q)),
        _stance_overrides(exercise),
    )


def question_bank(judge_results: Any, exercise: str) -> QuestionBank:
    """題號 → 對到的規則，以及哪些是可見性題。沒有題庫回空的。"""
    if isinstance(judge_results, dict) and "questions" in judge_results:
        return _bank_from_entries(_question_entries(judge_results["questions"]), exercise)
    d = load_settings().exercises_dir
    qpath, rpath = d / exercise / QUESTIONS_FILE, d / exercise / RULES_FILE
    if not (qpath.is_file() and rpath.is_file()):
        return EMPTY_BANK
    mtimes = (qpath.stat().st_mtime_ns, rpath.stat().st_mtime_ns)
    return _bank_from_standards(exercise, str(d), mtimes)


def _maps_to(qid: Any, rule_id: str, bank: QuestionBank) -> bool:
    if not isinstance(qid, str):
        return False
    return bank.maps[qid] == rule_id if qid in bank.maps else qid == rule_id


def _is_visibility(r: dict, bank: QuestionBank) -> bool:
    return r.get("kind") == "visibility" or r.get("question_id") in bank.visibility


# ---- 兩邊各自怎麼說 -------------------------------------------------------------------


@dataclass(frozen=True)
class RuleSide:
    state: str  # flagged／not_flagged／not_applicable
    rule_id: str
    feature: str | None
    op: str | None
    threshold: Any
    values: dict[str, Any]  # 這一下表上的值（主要條件與「或」條件的特徵）
    note: str

    def describe(self) -> str:
        vals = ", ".join(f"{k}={v!r}" for k, v in self.values.items()) or "no values"
        return f"rule {self.rule_id} {self.state} ({vals}{'; ' + self.note if self.note else ''})"


@dataclass(frozen=True)
class ModelSide:
    state: str  # yes／no／uncertain／cannot_see／no_result
    question_id: str | None = None
    choice: Any = None
    probability: float | None = (
        None  # 比門檻的那一邊（有／沒有）的選項機率加總（模型回傳的選項機率）
    )
    threshold: float | None = None  # 那一邊要達到的機率
    probabilities: dict | None = None
    note: str = ""
    extra: dict = field(default_factory=dict)  # provider、model、used_frames（有就帶）
    p_yes: float | None = None  # 「有這個問題」的機率（合約的 model.probability）
    side: str | None = None  # probability 是哪一邊的加總：yes／no

    def describe(self) -> str:
        if self.probability is None:
            return f"model {self.state} ({self.note})"
        chosen = _prob((self.probabilities or {}).get(str(self.choice)))
        picked = f" ({chosen:.2f})" if chosen is not None else ""
        yes = f"P(yes) {self.p_yes:.2f}, " if self.p_yes is not None else ""
        return (
            f"model {self.state}: {self.question_id} chose {self.choice!r}{picked}, {yes}"
            f"model-returned option probability for {self.side} {self.probability:.2f} "
            f"(threshold {self.threshold:.2f}){'; ' + self.note if self.note else ''}"
        )


def _condition_features(fc: dict) -> list[str]:
    """規則的主要條件與「或」條件用到的特徵。"""
    alts = [a.get("feature") for a in fc.get("or") or [] if isinstance(a, dict)]
    return [f for f in (fc.get("feature"), *alts) if isinstance(f, str)]


def rule_side(row: dict | None, fc: dict) -> RuleSide:
    rid = fc["id"]
    base = {"rule_id": rid, "feature": fc.get("feature"), "op": fc.get("op")}
    if row is None:
        return RuleSide(
            "not_applicable", threshold=fc.get("value"), values={}, note="rep not in table", **base
        )
    checks = row.get("rule_checks")
    rc = (
        next(
            (c for c in checks if isinstance(c, dict) and c.get("rule_id") == rid),
            None,
        )
        if isinstance(checks, list)
        else None
    )
    if rc is not None:
        status = str(rc.get("status"))
        state = {"flagged": "flagged", "ok": "not_flagged"}.get(status, "not_applicable")
        note = f"rule_checks {rc.get('status')}" + (f" {rc['reason']}" if rc.get("reason") else "")
        return RuleSide(
            state,
            rid,
            rc.get("feature", fc.get("feature")),
            rc.get("op", fc.get("op")),
            rc.get("threshold", fc.get("value")),
            {str(rc.get("feature")): rc.get("value")},
            note,
        )
    values = {f: row.get(f) for f in _condition_features(fc) if f in row}
    required = fc.get("required_view") or []
    if required and row.get("view") not in required:
        note = f"rep view {row.get('view')} not in {'/'.join(required)}"
        return RuleSide(
            "not_applicable", threshold=fc.get("value"), values=values, note=note, **base
        )
    flagged = rid in (row.get("flags") or [])
    return RuleSide(
        "flagged" if flagged else "not_flagged",
        threshold=fc.get("value"),
        values=values,
        note="flags",
        **base,
    )


def _prob(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, int | float) or not 0.0 <= x <= 1.0:
        return None
    return float(x)


def _stance(choice: Any, overrides: dict[str, str] | None = None) -> str | None:
    """選項代號 → 有／沒有／沒把握／看不到；先查這一題的對照（by_question），再查共用的 map。"""
    if choice is None:
        return None
    key = str(choice).lower()
    if overrides and key in overrides:
        return overrides[key]
    return load_table()["choice_stance"]["map"].get(key)


def stance_for(bank: QuestionBank | None, question_id: str, choice: Any) -> str | None:
    return _stance(choice, bank.stance.get(question_id) if bank is not None else None)


def side_probability(
    probs: dict, side: str, question_id: str, bank: QuestionBank | None
) -> float | None:
    """裁定表當成 side（yes／no）的選項，機率加起來；cannot_tell、剛好在門檻上的選項兩邊都不算。

    只有一個選項時照抄模型的原值：合約用 === 比 probabilities.large（真模型的位數很長）。
    多個選項才四捨五入，避免浮點加總多出 1e-17 這種尾巴、超過 1。沒有這一邊的選項回 None。
    """
    ps = [_prob(p) for k, p in probs.items() if stance_for(bank, question_id, k) == side]
    if not ps or None in ps:
        return None
    vals = [p for p in ps if p is not None]
    return vals[0] if len(vals) == 1 else round(sum(vals), 6)


def model_verdict(
    probs: dict | None,
    settings: XCheckSettings,
    question_id: str,
    bank: QuestionBank | None = None,
) -> tuple[float | None, float | None, str | None]:
    """回（「有」的機率、「沒有」的機率、yes／no／uncertain）。C8 和報告列上的 model.verdict 都用這個，
    規則照 C1 合約（report.ts CheckRow.model，618 步驟 2b）：

    - 是非題（probabilities 有 "true"）：「有」＝"true" 的機率；≥ 高門檻 yes、≤ 低門檻 no、中間 uncertain。
    - 單選題：「有」「沒有」各是裁定表 choice_stance 當成那一邊的選項加總（彎舉只有 large 算有，
      none、slight 算沒有）。「有」≥ 高門檻 yes；「沒有」≥ 1 − 低門檻、而且「有」≤ 低門檻 no；
      其他 uncertain（例：cannot_tell 很高時「有」很低，但「沒有」也不到門檻，不能說沒有）。
    - 讀不出來的（沒有機率、沒有「有」的選項，例等級題）：verdict 是 None。
    """
    if not probs:
        return None, None, None
    if "true" in probs:
        p = _prob(probs["true"])
        if p is None:
            return None, None, None
        p_false = _prob(probs.get("false"))
        verdict = "yes" if p >= settings.high else "no" if p <= settings.low else "uncertain"
        return p, p_false, verdict
    p_yes = side_probability(probs, "yes", question_id, bank)
    if p_yes is None:
        return None, None, None
    p_no = side_probability(probs, "no", question_id, bank)
    if p_yes >= settings.high:
        return p_yes, p_no, "yes"
    if p_no is not None and p_no >= settings.threshold_no and p_yes <= settings.low:
        return p_yes, p_no, "no"
    return p_yes, p_no, "uncertain"


def _unjudgeable_state(r: dict) -> str:
    """judgeable 是 false 時，照 reason 當成 cannot_see 或 no_result。"""
    ur = load_table()["unjudgeable_reasons"]
    return ur["map"].get(str(r.get("reason")), ur["default"])


def _unavailable(r: dict) -> str | None:
    """模型這題沒給結果的原因（逾時、出錯、沒問）；有結果回 None。"""
    if r.get("status", "ok") != "ok":  # C1 合約範例的欄位；D3a 沒有這欄
        return f"status {r.get('status')}"
    if r.get("judgeable") is False and _unjudgeable_state(r) == "no_result":
        return f"reason {r.get('reason')}"
    return None


def _visibility_failed(r: dict) -> bool:
    if "kind" in r:  # Form Judge 已照 GC_JUDGE_VISIBLE_MIN 把判斷題標成 not_visible，不再自己判
        return False
    if _unavailable(r) is not None:
        return False  # 可見性題本身沒結果 ⇒ 不知道，不拿來擋
    return r.get("judgeable") is False or _stance(r.get("choice")) in ("no", "cannot_see")


def _read_one(r: dict, rep: Any, settings: XCheckSettings, bank: QuestionBank) -> ModelSide:
    """對到這條規則的一題 → 模型這一邊的說法。"""
    qid, choice = r.get("question_id"), r.get("choice")
    extra = {k: r[k] for k in ("provider", "model", "used_frames") if k in r}
    raw = r.get("probabilities")
    probs: dict = raw if isinstance(raw, dict) else {}

    def side(state: str, note: str = "", **kw: Any) -> ModelSide:
        return ModelSide(state, question_id=qid, choice=choice, note=note, extra=extra, **kw)

    why = _unavailable(r)
    if why is not None:
        return side("no_result", f"{qid} {why}")
    if r.get("judgeable") is False:
        reason = f" ({r['reason']})" if r.get("reason") else ""
        return side("cannot_see", f"{qid} not judgeable on rep {rep}{reason}")
    stance = stance_for(bank, str(qid), choice)
    if stance is None:
        return side("no_result", f"{qid} choice {choice!r} not in choice_stance")
    if stance in ("cannot_see", "uncertain", "no_result"):  # 選項本身就是看不出來／剛好在門檻上
        return side(stance, f"{qid} chose {choice!r}", probabilities=dict(probs))
    if _prob(probs.get(str(choice))) is None:
        return side("no_result", f"{qid} has no probability for {choice!r}")
    # 和報告列上的 model.verdict 同一條（ROY-759）：不只看被選項目，「沒有」是 none＋slight 這種加總
    p_yes, p_no, verdict = model_verdict(probs, settings, str(qid), bank)
    if verdict is None:
        return side("no_result", f"{qid} probabilities have no option counted as yes")
    side_of = verdict if verdict in ("yes", "no") else stance
    return side(
        verdict,
        probability=p_yes if side_of == "yes" else p_no,
        threshold=settings.high if side_of == "yes" else settings.threshold_no,
        probabilities=dict(probs),
        p_yes=p_yes,
        side=side_of,
    )


def model_side(
    rep: Any,
    rule_id: str,
    judge_results: Any,
    bank: QuestionBank,
    settings: XCheckSettings,
) -> ModelSide:
    rows = [r for r in judge_rows(judge_results) if r.get("rep") == rep]
    mapped = [
        r
        for r in rows
        if not _is_visibility(r, bank) and _maps_to(r.get("question_id"), rule_id, bank)
    ]
    if not mapped:  # 模型沒問這條規則（例 下放太快）⇒ 可見性怎樣都不關它的事
        return ModelSide("no_result", note=f"no model result for rep {rep} rule {rule_id}")
    vis = next((v for v in rows if _is_visibility(v, bank) and _visibility_failed(v)), None)
    if vis is not None:
        first = mapped[0]
        return ModelSide(
            "cannot_see",
            question_id=first.get("question_id"),
            choice=first.get("choice"),
            note=f"visibility question {vis.get('question_id')} failed on rep {rep}",
            extra={k: first[k] for k in ("provider", "model", "used_frames") if k in first},
        )
    # 一條規則對到好幾題（例 是非題＋等級題）：取第一個讀得出說法的
    reads = [_read_one(r, rep, settings, bank) for r in mapped]
    return next((m for m in reads if m.state != "no_result"), reads[0])


# ---- 裁定 -----------------------------------------------------------------------------


@dataclass(frozen=True)
class CrossCheck:
    rep: Any
    rule: RuleSide
    model: ModelSide
    status: str  # agree／disagree／rule_only／model_only／not_visible／no_model_result
    verdict: Verdict
    reason_code: str | None
    can_say: bool
    basis_kind: str  # both／rule／none
    settings: XCheckSettings
    against: str = ""  # 句子講反方向時的說明（claim_direction）

    @property
    def detail(self) -> str:
        head = f"rep {self.rep}: {self.status}"
        if self.reason_code:
            head += f" ({self.reason_code})"
        if self.against:
            head += f"; {self.against}"
        return f"{head}; {self.rule.describe()}; {self.model.describe()}"

    def basis(self) -> dict:
        """這一下的根據（給報告每句的 basis、D6b5 的檢查清單）。kind 是 both／rule／none。"""
        rule = {
            "rule_id": self.rule.rule_id,
            "feature": self.rule.feature,
            "op": self.rule.op,
            "threshold": self.rule.threshold,
            "value": next(iter(self.rule.values.values()), None),
            "values": dict(self.rule.values),
            "flagged": self.rule.state == "flagged",
        }
        m = self.model
        model = (
            None
            if m.state == "no_result"
            else {
                "question_id": m.question_id,
                "choice": m.choice,
                "probabilities": m.probabilities,
                "chosen_probability": _prob((m.probabilities or {}).get(str(m.choice))),  # 被選項目
                "side": m.side,  # 比門檻的是哪一邊（yes／no）
                "side_probability": m.probability,  # 那一邊的選項機率加總
                "p_yes": m.p_yes,  # 「有」的機率＝合約的 model.probability
                "threshold": m.threshold,
                "threshold_yes": self.settings.high,
                "threshold_no": self.settings.low,
                "judgeable": m.state != "cannot_see",
                **m.extra,
            }
        )
        out = {"kind": self.basis_kind, "rep": self.rep, "rule": rule, "model": model}
        if model is None:
            out["note"] = f"no model result, rule only ({m.note})"
        return out


def cross_check(
    rep: Any,
    fc: dict,
    session: dict,
    rules: ExerciseRules,
    judge_results: Any,
    settings: XCheckSettings | None = None,
) -> CrossCheck:
    settings = settings or load_xcheck_settings()
    rows = {r.get("rep"): r for r in session.get("reps", []) if isinstance(r, dict)}
    rs = rule_side(rows.get(rep), fc)
    # 沒有模型結果就不讀題庫（經 MCP、期中路徑）：題庫壞了也不該擋只靠規則的句子
    bank = question_bank(judge_results, rules.exercise) if judge_rows(judge_results) else EMPTY_BANK
    ms = model_side(rep, fc["id"], judge_results, bank, settings)
    row = row_for(rs.state, ms.state)
    return CrossCheck(
        rep=rep,
        rule=rs,
        model=ms,
        status=row["status"],
        verdict=cast(Verdict, row["verdict"]),
        reason_code=row["reason_code"],
        can_say=row["can_say"],
        basis_kind=row["basis"],
        settings=settings,
    )


def claim_reps(claim: dict) -> list:
    """句子 evidence 引用到的下（依序、不重複）。"""
    reps: list = []
    for ev in claim.get("evidence") or []:
        rep = ev.get("rep") if isinstance(ev, dict) else None
        if isinstance(rep, int) and not isinstance(rep, bool) and rep not in reps:
            reps.append(rep)
    return reps


def cross_check_claim(
    claim: dict,
    fc: dict,
    session: dict,
    rules: ExerciseRules,
    judge_results: Any,
    settings: XCheckSettings | None = None,
) -> list[CrossCheck]:
    settings = settings or load_xcheck_settings()
    return [
        cross_check(rep, fc, session, rules, judge_results, settings) for rep in claim_reps(claim)
    ]


def reps_citing_rule_features(claim: dict, fc: dict) -> frozenset:
    """evidence 引用了這條規則特徵（主要條件或「或」條件）的那幾下；C7 只判這幾下的方向。"""
    feats = set(_condition_features(fc))
    return frozenset(
        ev.get("rep")
        for ev in claim.get("evidence") or []
        if isinstance(ev, dict) and ev.get("field") in feats and isinstance(ev.get("rep"), int)
    )


def against_claim(
    checks: Sequence[CrossCheck],
    direction: str | None,
    section: str | None = None,
    c7_reps: frozenset = frozenset(),
) -> list[CrossCheck]:
    """句子講的方向（fix＝有這個問題、good＝沒有）和能說的那幾下的說法相反 ⇒ 改成擋下。

    能說的列只有兩種，說法都看規則有沒有旗標：
    - 兩邊一致（agree）：一律看方向。
    - 沒有模型結果、只靠規則（no_model_result）：這一下 evidence 引用了規則的特徵（c7_reps）⇒
      方向交給 C7，C8 不另外判；這一下沒引用（例 view、metrics.*、對不到規則的 judge.*）⇒
      照規則的方向擋。按下算：C7 只看有引用特徵的那幾下。
    direction 是 None（沒有 section，期中格式）⇒ 不看方向。
    """
    cd = load_table()["claim_direction"]
    out = []
    for c in checks:
        says_problem = c.rule.state == "flagged"
        if (
            direction in ("fix", "good")
            and c.can_say
            and c.status in cd["applies_to_status"]
            and not (c.rep in c7_reps and c.status == "no_model_result")
            and says_problem != (direction == "fix")
        ):
            sources = "the problem is there" if says_problem else "there is no problem"
            note = f"claim in section {section or direction} but the sources say {sources}"
            c = replace(
                c,
                verdict=cast(Verdict, cd["verdict"]),
                reason_code=cd["reason_code"],
                can_say=False,
                basis_kind="none",
                against=note,
            )
        out.append(c)
    return out


def combine(checks: Sequence[CrossCheck]) -> CrossCheck | None:
    """多下時取最嚴重的一下（combine_order）；全部能講就回第一下。沒有下回 None。"""
    order = load_table()["combine_order"]
    blocked = [c for c in checks if not c.can_say]
    if blocked:
        return min(blocked, key=lambda c: order.index(c.reason_code))
    return checks[0] if checks else None


# ---- 文件 -----------------------------------------------------------------------------


def render_markdown(table: dict | None = None) -> str:
    t = table or load_table()
    rz = {s["id"]: s["zh"] for s in t["rule_states"]}
    mz = {s["id"]: s["zh"] for s in t["model_states"]}
    lines = [
        "| 規則 | 模型 | 狀態 | 裁定 | 原因代碼 | 能不能說 | 根據 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in t["rows"]:
        verdict = r["verdict"] + ("（不擋，往下查）" if r["can_say"] else "")
        lines.append(
            f"| {rz[r['rule']]}（`{r['rule']}`） | {mz[r['model']]}（`{r['model']}`） "
            f"| `{r['status']}` | `{verdict}` | {('`' + r['reason_code'] + '`') if r['reason_code'] else '—'} "
            f"| {'能' if r['can_say'] else '不能'} | `{r['basis']}` |"
        )
    lines += ["", "| 狀態 | 怎麼判 |", "| --- | --- |"]
    lines += [f"| 規則{s['zh']}（`{s['id']}`） | {s['how']} |" for s in t["rule_states"]]
    lines += [f"| 模型{s['zh']}（`{s['id']}`） | {s['how']} |" for s in t["model_states"]]
    lines += ["", "| 原因代碼 | 說明 |", "| --- | --- |"]
    lines += [f"| `{k}` | {v['zh']} |" for k, v in t["reason_codes"].items()]
    cd = t["claim_direction"]
    lines += [
        "",
        f"句子的方向（只看能說的 {'、'.join(f'`{x}`' for x in cd['applies_to_status'])}）："
        f"{cd['how']}裁定 `{cd['verdict']}`，原因代碼 `{cd['reason_code']}`。",
    ]
    lines += ["", "| 選項代號 | 當成 |", "| --- | --- |"]
    lines += [f"| `{k}` | {mz[v]}（`{v}`） |" for k, v in t["choice_stance"]["map"].items()]
    lines += ["", "| 動作 | 題號 | 選項代號 | 當成 |", "| --- | --- | --- | --- |"]
    for ex, qs in t["choice_stance"]["by_question"].items():
        if ex.startswith("$"):
            continue
        for qid, opts in qs.items():
            lines += [f"| `{ex}` | `{qid}` | `{k}` | {mz[v]}（`{v}`） |" for k, v in opts.items()]
    ur = t["unjudgeable_reasons"]
    lines += ["", "| 不可判的原因（judgeable 是 false 時的 reason） | 當成 |", "| --- | --- |"]
    lines += [f"| `{k}` | {mz[v]}（`{v}`） |" for k, v in ur["map"].items()]
    lines += [f"| 沒有 reason 或其他代碼 | {mz[ur['default']]}（`{ur['default']}`） |"]
    lines += ["", "可見性題：" + t["visibility_questions"]["how"]]
    lines += ["", "多下時取最嚴重的一下：" + " ＞ ".join(f"`{c}`" for c in t["combine_order"])]
    th = t["thresholds"]
    lines += [
        "",
        f"門檻（{th['high']['value_status']}，未校正）：`{th['high']['env']}` 預設 "
        f"{th['high']['default']}、`{th['low']['env']}` 預設 {th['low']['default']}。",
    ]
    return "\n".join(lines) + "\n"


def doc_block(text: str) -> str | None:
    if MARK_BEGIN not in text or MARK_END not in text:
        return None
    return text.split(MARK_BEGIN, 1)[1].split(MARK_END, 1)[0].strip("\n") + "\n"


def write_doc(path: Path = DOC_PATH) -> None:
    text = path.read_text(encoding="utf-8")
    if doc_block(text) is None:
        raise GCError(f"{path}: markers {MARK_BEGIN} / {MARK_END} not found")
    head, rest = text.split(MARK_BEGIN, 1)
    tail = rest.split(MARK_END, 1)[1]
    path.write_text(f"{head}{MARK_BEGIN}\n{render_markdown()}{MARK_END}{tail}", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m groundedcoach.verifier.arbitration")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--markdown", action="store_true", help="印出由裁定表產生的 Markdown")
    g.add_argument("--write", action="store_true", help=f"寫回 {DOC_PATH.relative_to(REPO_ROOT)}")
    g.add_argument("--check", action="store_true", help="文件和裁定表不一致 ⇒ 結束碼 1")
    args = p.parse_args(argv)
    try:
        if args.markdown:
            sys.stdout.write(render_markdown())
        elif args.write:
            write_doc()
        elif doc_block(DOC_PATH.read_text(encoding="utf-8")) != render_markdown():
            print(f"{DOC_PATH.name}: table differs from {TABLE_PATH.name}; run --write")
            return 1
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
