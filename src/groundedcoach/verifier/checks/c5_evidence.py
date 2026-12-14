"""C5 evidence：每筆 evidence 的值要和數據列對得上；form／count／tempo 句不能沒有 evidence。

欄位要是期中 18 欄之一，或是那一下的數據列實際帶的純量欄位；期中欄也要那一下的數據列真的有
（ROY-797）。evidence 本身要是清單，None＝沒有證據。另外認兩種（ROY-683 D6b4）：
- `metrics.<鍵>`：對那一下數據列的 metrics[鍵]（C1 合約的 RepRow.metrics）。
- `judge.<題號>`：對決策模型那一下那一題的結果（ctx.judge_results）。值是字串 ⇒ 對 choice；
  數字 ⇒ 對被選項目的機率。`judge.<題號>.<選項>` ⇒ 對那個選項的機率。機率容許 ±0.02。

count 句的整數已在 C1 對過 summary（ctx.count_grounded），算有根據。
"""

from __future__ import annotations

from typing import TypeGuard

from groundedcoach.schema import REP_ROW_FIELDS
from groundedcoach.verifier.checks import CheckContext, CheckResult
from groundedcoach.verifier.judge_results import find_result

ID = "evidence"
APPLIES_TO = None

ANGLE_FIELDS = ("min_elbow", "max_elbow", "trunk_swing_deg", "body_line_deg", "min_knee")
NEEDS_EVIDENCE = ("form", "count", "tempo")
# 期中 18 欄。REP_ROW_FIELDS 之後加的欄（metrics 等）是 dict／list，不能整欄當證據
MIDTERM_FIELDS = REP_ROW_FIELDS[:18]
SCALAR_TYPES = (int, float, str, bool, type(None))
PROB_TOL = 0.02  # 決策模型的機率只到小數兩位（C1 合約）


def _close(said, real, field_name: str, tol_deg: float, tol_rel: float) -> bool:
    """said 是語言模型寫的，什麼型別都可能：型別對不上回 False，不丟例外（ROY-791）。"""
    if real is None or said is None:
        return said is real
    if isinstance(real, bool) or isinstance(said, bool):
        return said is real
    if isinstance(real, list):
        if isinstance(said, str):
            return said in real
        try:  # 清單混了不能比大小的型別（例 [1, "a"]）⇒ sorted 丟 TypeError
            return isinstance(said, list) and sorted(said) == sorted(real)
        except TypeError:
            return False
    if isinstance(real, str) or isinstance(said, str):
        return said == real
    if not (_is_num(said) and _is_num(real)):  # 清單、物件不拿去比
        return False
    tol = tol_deg if field_name in ANGLE_FIELDS else tol_rel * abs(real)
    return _near(said, real, tol)


def _near(said: float, real: float, tol: float) -> bool:
    try:
        return abs(float(said) - float(real)) <= tol
    except OverflowError:  # 超大整數轉不成 float
        return False


def _is_scalar_extra_field(rows: dict, rep: object, fld: object) -> bool:
    # field 不是字串、rep 不能當 dict 的鍵（list、dict）⇒ 不認，不去查表（r2 必修 1）
    if not isinstance(fld, str) or isinstance(rep, list | dict):
        return False
    row = rows.get(rep)
    return row is not None and fld in row and isinstance(row[fld], SCALAR_TYPES)


def _is_num(x: object) -> TypeGuard[int | float]:
    return isinstance(x, int | float) and not isinstance(x, bool)


def _check_special(rows: dict, rep, fld: str, said, ctx: CheckContext) -> CheckResult | None:
    """metrics.<鍵> 對數據列的 metrics；judge.<題號>[.<選項>] 對決策模型的結果。"""
    if isinstance(rep, list | dict):
        return "contradicted", f"unknown field {fld!r}"
    if not isinstance(said, SCALAR_TYPES):  # 清單、物件不拿去比（float() 會丟 TypeError）
        return (
            "contradicted",
            f"rep {rep} {fld}: value must be a number, string or null, got {type(said).__name__}",
        )
    kind, _, rest = fld.partition(".")
    if kind == "metrics":
        if rep not in rows:
            return "contradicted", f"rep {rep} not in table"
        metrics = rows[rep].get("metrics")
        if not isinstance(metrics, dict) or rest not in metrics:
            return "contradicted", f"unknown field {fld!r}"
        real = metrics[rest]
        if not (real is None or _is_num(real)):
            return "contradicted", f"unknown field {fld!r}"
        ok = _close(said, real, rest, ctx.tol_deg, ctx.tol_rel)
    else:
        qid, _, option = rest.partition(".")
        res = find_result(ctx.judge_results, rep, qid)
        if res is None:
            return "contradicted", f"no judge result for rep {rep} question {qid!r}"
        raw = res.get("probabilities")
        probs: dict = raw if isinstance(raw, dict) else {}
        if option and option not in probs:
            return "contradicted", f"unknown field {fld!r}"
        if isinstance(said, str) and not option:
            real = res.get("choice")
            ok = said == real
        else:
            real = probs.get(option or str(res.get("choice")))
            ok = _is_num(said) and _is_num(real) and _near(said, real, PROB_TOL)
    if not ok:
        return "contradicted", f"rep {rep} {fld}: claimed {said!r}, table {real!r}"
    return None


def _check_evidence(claim: dict, ctx: CheckContext) -> CheckResult | None:
    rows = {r["rep"]: r for r in ctx.session.get("reps", [])}
    evidence = claim.get("evidence")
    if evidence is None:
        return None
    # 數字、bool、字串、物件都不是清單（ROY-797）：格式錯，和經 MCP 的 _objects 擋的一樣
    if not isinstance(evidence, list):
        return "contradicted", f"malformed evidence {evidence!r}"
    for ev in evidence:
        if not isinstance(ev, dict) or not {"rep", "field", "value"} <= set(ev):
            return "contradicted", f"malformed evidence {ev!r}"
        rep, fld, said = ev["rep"], ev["field"], ev["value"]
        if isinstance(fld, str) and fld.startswith(("metrics.", "judge.")):
            r = _check_special(rows, rep, fld, said, ctx)
            if r:
                return r
            continue
        # 期中 18 欄以外，數據列實際帶的純量欄位也認（例：實際觸發旗標的 shoulder_shift_norm）。
        # dict、list 這類值（metrics、rule_checks、時間序列）不認，免得不可信的 evidence 弄壞查核。
        if fld not in MIDTERM_FIELDS and not _is_scalar_extra_field(rows, rep, fld):
            return "contradicted", f"unknown field {fld!r}"
        if isinstance(rep, list | dict) or rep not in rows:  # list、dict 不能當表的鍵
            return "contradicted", f"rep {rep} not in table"
        # 期中欄不一定每個後端都寫（12/13 真後端第 1 下就少 10 欄）：那一下沒有這欄就對不上（ROY-797）
        if fld not in rows[rep]:
            return "contradicted", f"unknown field {fld!r} in rep {rep}"
        real = rows[rep][fld]
        if not _close(said, real, fld, ctx.tol_deg, ctx.tol_rel):
            return "contradicted", f"rep {rep} {fld}: claimed {said!r}, table {real!r}"
    return None


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    r = _check_evidence(claim, ctx)
    if r:
        return r
    ctype = claim.get("type")
    if not claim.get("evidence") and ctype in NEEDS_EVIDENCE and not ctx.count_grounded:
        return "unsupported", f"{ctype} claim has no evidence"
    return None
