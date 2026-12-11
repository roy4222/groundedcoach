"""C8 cross_model：同一下、同一條規則，規則和決策模型一致才講（裁定表見 verifier/arbitration）。

- 適用 form、tempo，帶規則檔裡有的 rule_id、evidence 引用到某幾下的句子。規則不存在 ⇒
  沒意見（交給 C4）；沒有引用哪一下 ⇒ 沒意見（交給 C5）。
- 每一下各查一次，取最嚴重的一下。能講（一致、或模型沒有結果只靠規則）⇒ 沒意見，往下查。
- 模型逾時、沒有結果 ⇒ 只靠規則，不因為模型掛掉就變無法判斷。
- 原因代碼：rule_model_disagree、model_uncertain、model_cannot_see、rule_cannot_see。
"""

from __future__ import annotations

from groundedcoach.verifier.arbitration import combine, cross_check_claim
from groundedcoach.verifier.checks import CheckContext, CheckResult, form_check
from groundedcoach.verifier.settings import load_xcheck_settings

ID = "cross_model"
APPLIES_TO = ("form", "tempo")

# 載入時讀一次門檻：設錯（例 GC_XCHECK_HIGH < GC_XCHECK_LOW）啟動就報錯。
load_xcheck_settings()


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    fc = form_check(ctx.rules, claim.get("rule_id"))
    if fc is None:
        return None
    worst = combine(cross_check_claim(claim, fc, ctx.session, ctx.rules, ctx.judge_results))
    if worst is None or worst.can_say:
        return None
    return worst.verdict, worst.detail, worst.reason_code or f"{ID}_{worst.verdict}"
