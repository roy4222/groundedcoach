"""C3 view：句子指到的規則要求的視角不含這一場的主要視角 ⇒ unobservable。"""

from __future__ import annotations

from groundedcoach.verifier.checks import form_check

ID = "view"
APPLIES_TO = None


def run(claim: dict, ctx):
    fc = form_check(ctx.rules, claim.get("rule_id"))
    required = (fc or {}).get("required_view") or []
    got = ctx.session["summary"].get("dominant_view")
    if required and got not in required:
        return "unobservable", f"{fc['id']}: required {'/'.join(required)}, got {got}"
    return None
