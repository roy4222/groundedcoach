"""規則 × 決策模型的交叉查核（C8，ROY-683 D6b4）：同一下、同一條規則，兩邊一致才講。

裁定表在 arbitration_table.json；文件 docs/verifier/arbitration.md 的表由它產生：

  python -m groundedcoach.verifier.arbitration --markdown   印出產生的表
  python -m groundedcoach.verifier.arbitration --write      把表寫回文件的標記之間
  python -m groundedcoach.verifier.arbitration --check      文件和表不一致 ⇒ 結束碼 1

judge_results（CheckContext.judge_results）接受兩種形狀：
- 合約 judge_result 的清單（rep、question_id、choice、probabilities、judgeable、status…）；
- {"results": [...], "questions": [...]}：questions 是題目清單（D4 的 questions.json 或
  gc://standards/questions/{exercise} 的內容，取 question_id／id 與 maps_to_rule）。
沒給 questions 時讀 <GC_EXERCISES_DIR>/<exercise>/questions.json；題目檔沒列的題號，
和規則 id 同名就當成對到那條規則。其他形狀當成沒有模型結果。

只用被選項目的機率（probabilities[choice]），不用 confidence 欄。這是「模型回傳的選項機率」，
不是校準過的機率；門檻是提案值（settings.py）。
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from groundedcoach.config import REPO_ROOT, load_settings
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.schema import Verdict
from groundedcoach.verifier.settings import XCheckSettings, load_xcheck_settings

TABLE_PATH = Path(__file__).with_name("arbitration_table.json")
DOC_PATH = REPO_ROOT / "docs" / "verifier" / "arbitration.md"
MARK_BEGIN = "<!-- arbitration:begin -->"
MARK_END = "<!-- arbitration:end -->"
EPS = 1e-9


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


def judge_rows(judge_results: Any) -> list[dict]:
    """judge_results → judge_result 清單（不認得的形狀回空清單＝沒有模型結果）。"""
    items = judge_results.get("results") if isinstance(judge_results, dict) else judge_results
    if not isinstance(items, list | tuple):
        return []
    return [r for r in items if isinstance(r, dict)]


def find_result(judge_results: Any, rep: Any, question_id: str) -> dict | None:
    return next(
        (
            r
            for r in judge_rows(judge_results)
            if r.get("rep") == rep and r.get("question_id") == question_id
        ),
        None,
    )


def _question_entries(doc: Any) -> list[dict]:
    items = doc.get("questions") if isinstance(doc, dict) else doc
    return [q for q in items if isinstance(q, dict)] if isinstance(items, list) else []


@functools.lru_cache(maxsize=32)
def _questions_file(path: str, mtime_ns: int) -> tuple[tuple[str, str | None], ...]:
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise GCError(f"invalid questions file {path}: {e}") from e
    return tuple(_pairs(_question_entries(doc)))


def _pairs(entries: list[dict]) -> list[tuple[str, str | None]]:
    out = []
    for q in entries:
        qid = q.get("question_id", q.get("id"))
        if isinstance(qid, str):
            rule = q.get("maps_to_rule")
            out.append((qid, rule if isinstance(rule, str) else None))
    return out


def question_map(judge_results: Any, exercise: str) -> dict[str, str | None]:
    """題號 → 對到的規則 id（None＝不是規則題，例拍攝提醒、可見性）。"""
    if isinstance(judge_results, dict) and "questions" in judge_results:
        return dict(_pairs(_question_entries(judge_results["questions"])))
    path = load_settings().exercises_dir / exercise / "questions.json"
    if not path.is_file():
        return {}
    return dict(_questions_file(str(path), path.stat().st_mtime_ns))


def _maps_to(qid: Any, rule_id: str, qmap: dict[str, str | None]) -> bool:
    if not isinstance(qid, str):
        return False
    return qmap[qid] == rule_id if qid in qmap else qid == rule_id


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
    probability: float | None = None  # 被選項目的機率（模型回傳的選項機率）
    threshold: float | None = None  # 被選的那一邊要達到的機率
    probabilities: dict | None = None
    note: str = ""
    extra: dict = field(default_factory=dict)  # provider、model、used_frames（有就帶）

    def describe(self) -> str:
        if self.probability is None:
            return f"model {self.state} ({self.note})"
        return (
            f"model {self.state}: {self.question_id} chose {self.choice!r}, "
            f"model-returned option probability {self.probability:.2f} "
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


def _stance(choice: Any) -> str | None:
    if choice is None:
        return None
    return load_table()["choice_stance"]["map"].get(str(choice).lower())


def _visibility_failed(r: dict) -> bool:
    if r.get("status", "ok") != "ok":
        return False  # 可見性題本身沒結果 ⇒ 不知道，不拿來擋
    return r.get("judgeable") is False or _stance(r.get("choice")) in ("no", "cannot_see")


def model_side(
    rep: Any,
    rule_id: str,
    judge_results: Any,
    qmap: dict[str, str | None],
    settings: XCheckSettings,
) -> ModelSide:
    rows = [r for r in judge_rows(judge_results) if r.get("rep") == rep]
    r = next((r for r in rows if _maps_to(r.get("question_id"), rule_id, qmap)), None)
    if r is None:  # 模型沒問這條規則（例 下放太快）⇒ 可見性怎樣都不關它的事
        return ModelSide("no_result", note=f"no model result for rep {rep} rule {rule_id}")
    qid, choice = r.get("question_id"), r.get("choice")
    extra = {k: r[k] for k in ("provider", "model", "used_frames") if k in r}
    raw = r.get("probabilities")
    probs: dict = raw if isinstance(raw, dict) else {}

    def side(state: str, note: str = "", **kw: Any) -> ModelSide:
        return ModelSide(state, question_id=qid, choice=choice, note=note, extra=extra, **kw)

    vis_ids = load_table()["visibility_questions"]["ids"]
    vis = next((v for v in rows if v.get("question_id") in vis_ids and _visibility_failed(v)), None)
    if vis is not None:
        return side(
            "cannot_see", f"visibility question {vis.get('question_id')} failed on rep {rep}"
        )
    if r.get("status", "ok") != "ok":
        return side("no_result", f"{qid} status {r.get('status')}")
    if r.get("judgeable") is False:
        return side("cannot_see", f"{qid} not judgeable on rep {rep}")
    stance = _stance(choice)
    if stance is None:
        return side("no_result", f"{qid} choice {choice!r} not in choice_stance")
    if stance == "cannot_see":
        return side("cannot_see", f"{qid} chose {choice!r}")
    p = _prob(probs.get(str(choice)))
    if p is None:
        return side("no_result", f"{qid} has no probability for {choice!r}")
    need = settings.high if stance == "yes" else settings.threshold_no
    if p + EPS >= need:
        return side(stance, probability=p, threshold=need, probabilities=dict(probs))
    return side("uncertain", probability=p, threshold=need, probabilities=dict(probs))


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

    @property
    def detail(self) -> str:
        head = f"rep {self.rep}: {self.status}"
        if self.reason_code:
            head += f" ({self.reason_code})"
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
                "probability": m.probability,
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
    qmap = question_map(judge_results, rules.exercise)
    ms = model_side(rep, fc["id"], judge_results, qmap, settings)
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
    lines += ["", "| 選項代號 | 當成 |", "| --- | --- |"]
    lines += [f"| `{k}` | {mz[v]}（`{v}`） |" for k, v in t["choice_stance"]["map"].items()]
    lines += ["", "可見性題：" + "、".join(f"`{q}`" for q in t["visibility_questions"]["ids"])]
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
