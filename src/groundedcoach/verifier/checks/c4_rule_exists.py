"""C4 rule_exists（F7：自編標準）：form／safety 句的 rule_id 要在規則檔裡。

rule_id 是退件原因（12/10：語言模型把 low_confidence 當成規則代號）⇒ 一樣 unsupported，
原因代碼 reject_reason_as_rule，和「自編規則」分得開。
"""

from __future__ import annotations

from groundedcoach.verifier.checks import CheckContext, CheckResult, form_check

ID = "rule_exists"
APPLIES_TO = ("form", "safety")

# 計次的退件原因（counting/state_machine.py）加 D2d 的 outside_set。它們會出現在 flags 最前面，但不是規則。
REJECT_REASONS = (
    "paused",
    "partial_range",
    "low_confidence",
    "too_fast",
    "too_slow",
    "outside_set",
)


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    rule_id = claim.get("rule_id")
    if rule_id is None or form_check(ctx.rules, rule_id) is not None:
        return None
    if rule_id in REJECT_REASONS:
        return (
            "unsupported",
            f"rule_id {rule_id!r} is a reject reason, not a rule in {ctx.rules.exercise}",
            "reject_reason_as_rule",
        )
    return "unsupported", f"rule_id {rule_id!r} not in {ctx.rules.exercise}"
