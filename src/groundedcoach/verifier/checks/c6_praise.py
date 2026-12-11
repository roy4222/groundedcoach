"""C6 praise（F6）：鼓勵句用了「完美」這類字，但這一場有被退的下或有旗標 ⇒ contradicted。"""

from __future__ import annotations

from groundedcoach.verifier.checks import CheckContext, CheckResult

ID = "praise"
APPLIES_TO = ("encouragement",)

PRAISE_WORDS = ["perfect", "excellent", "flawless", "完美", "非常標準"]


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    text = str(claim.get("text") or "")
    word = next((w for w in PRAISE_WORDS if w.lower() in text.lower()), None)
    if word is None:
        return None
    session = ctx.session
    rejected = session["summary"].get("reps_rejected") or 0
    flagged = [r["rep"] for r in session.get("reps", []) if r.get("flags")]
    if rejected > 0 or flagged:
        return (
            "contradicted",
            f"praise {word!r} but reps_rejected={rejected}, flagged reps {flagged}",
        )
    return None
