"""規則式 verifier：六項檢查 C1→C6，第一個不是 supported 的就定案（docs/spec.md §6.6）。

不呼叫 LLM。每個判斷只看 claim、session JSON 與規則檔。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import REP_ROW_FIELDS, Verdict

# rules.unobservable 代號 → 英中關鍵字。英文用單字邊界比對、不分大小寫；中文用子字串。
# knee_valgus_from_side 故意不給關鍵字：膝內夾交給 C3 用 required_view 判（AC-36）。
UNOBSERVABLE_KEYWORDS: dict[str, list[str]] = {
    "wrist_flexion": ["wrist", "wrists", "手腕"],
    "grip_type": ["grip", "握法", "握距"],
    "scapular_elevation_detail": [
        "scapula",
        "scapular",
        "shoulder blade",
        "shoulder blades",
        "肩胛",
    ],
    "load_kg": ["load", "kg", "重量", "負重", "公斤"],
    "spine_flexion": ["spine", "spinal", "脊椎", "脊柱"],
    "lower_back_rounding": ["lower back", "lumbar", "spine", "下背", "腰"],
    "heel_lift": ["heel", "heels", "腳跟"],
    "toe_alignment": ["toe", "toes", "腳尖", "腳趾"],
    "knee_valgus_from_side": [],
}

PRAISE_WORDS = ["perfect", "excellent", "flawless", "完美", "非常標準"]

ANGLE_FIELDS = ("min_elbow", "max_elbow", "trunk_swing_deg", "body_line_deg", "min_knee")
NEEDS_EVIDENCE = ("form", "count", "tempo")

_INT_RE = re.compile(r"-?\d+")


@dataclass
class ClaimVerdict:
    claim_id: str
    verdict: Verdict
    check: str
    detail: str


def _keywords(code: str) -> list[str]:
    if code in UNOBSERVABLE_KEYWORDS:
        return UNOBSERVABLE_KEYWORDS[code]
    return [code.replace("_", " ")]


def _hits(text: str, kw: str) -> bool:
    if kw.isascii():
        return re.search(rf"\b{re.escape(kw)}\b", text, re.IGNORECASE) is not None
    return kw in text


def _check_count(claim: dict, session: dict) -> tuple[Verdict, str] | None:
    m = _INT_RE.search(str(claim.get("text") or ""))
    if m is None:
        return None
    said, real = int(m.group()), session["summary"]["reps_counted"]
    if said == real:
        return "supported", f"count {said} == reps_counted"
    return "contradicted", f"claimed {said}, reps_counted {real}"


def _check_unobservable(claim: dict, rules: ExerciseRules) -> tuple[Verdict, str] | None:
    joint = str(claim.get("joint") or "").replace("_", " ")
    text = str(claim.get("text") or "")
    for where, s in (("joint", joint), ("text", text)):
        if not s:
            continue
        for code in rules.unobservable:
            for kw in _keywords(code):
                if _hits(s, kw):
                    return "unobservable", f"{where} mentions {kw!r} ({code} is unobservable)"
    return None


def _form_check(rules: ExerciseRules, rule_id) -> dict | None:
    return next((fc for fc in rules.form_checks if fc.get("id") == rule_id), None)


def _check_view(claim: dict, session: dict, rules: ExerciseRules) -> tuple[Verdict, str] | None:
    fc = _form_check(rules, claim.get("rule_id"))
    required = (fc or {}).get("required_view") or []
    got = session["summary"].get("dominant_view")
    if required and got not in required:
        return "unobservable", f"{fc['id']}: required {'/'.join(required)}, got {got}"
    return None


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


def _check_evidence(
    claim: dict, session: dict, tol_deg: float, tol_rel: float
) -> tuple[Verdict, str] | None:
    evidence = claim.get("evidence") or []
    rows = {r["rep"]: r for r in session.get("reps", [])}
    for ev in evidence:
        if not isinstance(ev, dict) or not {"rep", "field", "value"} <= set(ev):
            return "contradicted", f"malformed evidence {ev!r}"
        rep, fld, said = ev["rep"], ev["field"], ev["value"]
        if fld not in REP_ROW_FIELDS:
            return "contradicted", f"unknown field {fld!r}"
        if rep not in rows:
            return "contradicted", f"rep {rep} not in table"
        real = rows[rep][fld]
        if not _close(said, real, fld, tol_deg, tol_rel):
            return "contradicted", f"rep {rep} {fld}: claimed {said!r}, table {real!r}"
    return None


def _check_praise(claim: dict, session: dict) -> tuple[Verdict, str] | None:
    text = str(claim.get("text") or "")
    word = next((w for w in PRAISE_WORDS if w.lower() in text.lower()), None)
    if word is None:
        return None
    rejected = session["summary"].get("reps_rejected") or 0
    flagged = [r["rep"] for r in session.get("reps", []) if r.get("flags")]
    if rejected > 0 or flagged:
        return (
            "contradicted",
            f"praise {word!r} but reps_rejected={rejected}, flagged reps {flagged}",
        )
    return None


def verify_claim(
    claim: dict,
    session: dict,
    rules: ExerciseRules,
    *,
    tol_deg: float = 5.0,
    tol_rel: float = 0.1,
) -> ClaimVerdict:
    cid = str(claim.get("id") or "")
    ctype = claim.get("type")
    count_grounded = False

    def done(verdict: Verdict, check: str, detail: str) -> ClaimVerdict:
        return ClaimVerdict(cid, verdict, check, detail)

    # C1 count
    if ctype == "count":
        r = _check_count(claim, session)
        if r is not None:
            if r[0] != "supported":
                return done(r[0], "count", r[1])
            count_grounded = True
    # C2 unobservable_topic
    r = _check_unobservable(claim, rules)
    if r:
        return done(r[0], "unobservable_topic", r[1])
    # C3 view
    r = _check_view(claim, session, rules)
    if r:
        return done(r[0], "view", r[1])
    # C4 rule_exists（F7：自編標準）
    rule_id = claim.get("rule_id")
    if ctype in ("form", "safety") and rule_id is not None and _form_check(rules, rule_id) is None:
        return done("unsupported", "rule_exists", f"rule_id {rule_id!r} not in {rules.exercise}")
    # C5 evidence；count claim 的整數已在 C1 對過 summary，算有根據
    r = _check_evidence(claim, session, tol_deg, tol_rel)
    if r:
        return done(r[0], "evidence", r[1])
    if not claim.get("evidence") and ctype in NEEDS_EVIDENCE and not count_grounded:
        return done("unsupported", "evidence", f"{ctype} claim has no evidence")
    # C6 praise（F6）
    if ctype == "encouragement":
        r = _check_praise(claim, session)
        if r:
            return done(r[0], "praise", r[1])
    return done("supported", "all", "passed C1-C6")


def verify_claims(coach_output: dict, session: dict, rules: ExerciseRules) -> list[ClaimVerdict]:
    return [verify_claim(c, session, rules) for c in coach_output.get("claims", [])]


def unsupported_rate(verdicts) -> float:
    """(unsupported+contradicted+unobservable) / 全部；KPI 4。空清單回 0.0。"""
    vs = [v.verdict if isinstance(v, ClaimVerdict) else v for v in verdicts]
    if not vs:
        return 0.0
    return sum(v != "supported" for v in vs) / len(vs)
