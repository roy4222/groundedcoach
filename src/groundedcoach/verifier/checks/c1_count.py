"""C1 count：count 句裡第一個整數要等於 summary.reps_counted。

對得上就在 ctx 記 count_grounded，C5 不再要求這句帶 evidence。
"""

from __future__ import annotations

import re

from groundedcoach.verifier.checks import CheckContext, CheckResult

ID = "count"
APPLIES_TO = ("count",)

_INT_RE = re.compile(r"-?\d+")


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    m = _INT_RE.search(str(claim.get("text") or ""))
    if m is None:
        return None
    said, real = int(m.group()), ctx.session["summary"]["reps_counted"]
    if said == real:
        ctx.count_grounded = True
        return "supported", f"count {said} == reps_counted"
    return "contradicted", f"claimed {said}, reps_counted {real}"
