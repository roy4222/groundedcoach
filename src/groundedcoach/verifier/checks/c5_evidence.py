"""C5 evidence：每筆 evidence 的值要和數據列對得上；form／count／tempo 句不能沒有 evidence。

欄位要是期中 18 欄之一，或是那一下的數據列實際帶的純量欄位。

count 句的整數已在 C1 對過 summary（ctx.count_grounded），算有根據。
"""

from __future__ import annotations

from groundedcoach.schema import REP_ROW_FIELDS
from groundedcoach.verifier.checks import CheckContext, CheckResult

ID = "evidence"
APPLIES_TO = None

ANGLE_FIELDS = ("min_elbow", "max_elbow", "trunk_swing_deg", "body_line_deg", "min_knee")
NEEDS_EVIDENCE = ("form", "count", "tempo")
# 期中 18 欄。REP_ROW_FIELDS 之後加的欄（metrics 等）是 dict／list，不能整欄當證據
MIDTERM_FIELDS = REP_ROW_FIELDS[:18]
SCALAR_TYPES = (int, float, str, bool, type(None))


def _close(said, real, field_name: str, tol_deg: float, tol_rel: float) -> bool:
    if real is None or said is None:
        return said is real
    if isinstance(real, bool) or isinstance(said, bool):
        return said is real
    if isinstance(real, list):
        return said in real if isinstance(said, str) else sorted(said) == sorted(real)
    if isinstance(real, str) or isinstance(said, str):
        return said == real
    tol = tol_deg if field_name in ANGLE_FIELDS else tol_rel * abs(real)
    return abs(float(said) - float(real)) <= tol


def _is_scalar_extra_field(rows: dict, rep: object, fld: object) -> bool:
    # field 不是字串、rep 不能當 dict 的鍵（list、dict）⇒ 不認，不去查表（r2 必修 1）
    if not isinstance(fld, str) or isinstance(rep, list | dict):
        return False
    row = rows.get(rep)
    return row is not None and fld in row and isinstance(row[fld], SCALAR_TYPES)


def _check_evidence(claim: dict, ctx: CheckContext) -> CheckResult | None:
    rows = {r["rep"]: r for r in ctx.session.get("reps", [])}
    for ev in claim.get("evidence") or []:
        if not isinstance(ev, dict) or not {"rep", "field", "value"} <= set(ev):
            return "contradicted", f"malformed evidence {ev!r}"
        rep, fld, said = ev["rep"], ev["field"], ev["value"]
        # 期中 18 欄以外，數據列實際帶的純量欄位也認（例：實際觸發旗標的 shoulder_shift_norm）。
        # dict、list 這類值（metrics、rule_checks、時間序列）不認，免得不可信的 evidence 弄壞查核。
        if fld not in MIDTERM_FIELDS and not _is_scalar_extra_field(rows, rep, fld):
            return "contradicted", f"unknown field {fld!r}"
        if rep not in rows:
            return "contradicted", f"rep {rep} not in table"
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
