"""C5 evidence：每筆 evidence 的值要和數據列對得上；form／count／tempo 句不能沒有 evidence。

欄位要是期中 18 欄之一，或是那一下的數據列實際帶的欄位。

count 句的整數已在 C1 對過 summary（ctx.count_grounded），算有根據。
"""

from __future__ import annotations

from groundedcoach.schema import REP_ROW_FIELDS

ID = "evidence"
APPLIES_TO = None

ANGLE_FIELDS = ("min_elbow", "max_elbow", "trunk_swing_deg", "body_line_deg", "min_knee")
NEEDS_EVIDENCE = ("form", "count", "tempo")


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


def _check_evidence(claim: dict, ctx):
    rows = {r["rep"]: r for r in ctx.session.get("reps", [])}
    for ev in claim.get("evidence") or []:
        if not isinstance(ev, dict) or not {"rep", "field", "value"} <= set(ev):
            return "contradicted", f"malformed evidence {ev!r}"
        rep, fld, said = ev["rep"], ev["field"], ev["value"]
        # 期中 18 欄以外，數據列實際帶的欄位也認（例：實際觸發旗標的 shoulder_shift_norm）
        if fld not in REP_ROW_FIELDS and fld not in rows.get(rep, {}):
            return "contradicted", f"unknown field {fld!r}"
        if rep not in rows:
            return "contradicted", f"rep {rep} not in table"
        real = rows[rep][fld]
        if not _close(said, real, fld, ctx.tol_deg, ctx.tol_rel):
            return "contradicted", f"rep {rep} {fld}: claimed {said!r}, table {real!r}"
    return None


def run(claim: dict, ctx):
    r = _check_evidence(claim, ctx)
    if r:
        return r
    ctype = claim.get("type")
    if not claim.get("evidence") and ctype in NEEDS_EVIDENCE and not ctx.count_grounded:
        return "unsupported", f"{ctype} claim has no evidence"
    return None
