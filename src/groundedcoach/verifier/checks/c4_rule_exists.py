"""C4 rule_exists（F7：自編標準）：form／safety 句的 rule_id 要在規則檔裡。"""

from __future__ import annotations

from groundedcoach.verifier.checks import form_check

ID = "rule_exists"
APPLIES_TO = ("form", "safety")


def run(claim: dict, ctx):
    rule_id = claim.get("rule_id")
    if rule_id is None or form_check(ctx.rules, rule_id) is not None:
        return None
    return "unsupported", f"rule_id {rule_id!r} not in {ctx.rules.exercise}"
