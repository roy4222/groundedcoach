"""C8 cross_model：同一下、同一條規則，規則和決策模型一致才講（裁定表見 verifier/arbitration）。

- 適用 form、tempo，帶規則檔裡有的 rule_id、evidence 引用到某幾下的句子。規則不存在 ⇒
  沒意見（交給 C4）；沒有引用哪一下 ⇒ 沒意見（交給 C5）。
- 每一下各查一次，取最嚴重的一下。能講（一致、或模型沒有結果只靠規則）⇒ 再看句子的方向。
- 句子的方向：要改的那段（to_fix／fix）講的是「有這個問題」，做得好的那段（did_well／good）
  講的是「沒有」；和能說的那一下的說法相反 ⇒ contradicted（claim_against_sources）。
  section 的分法和 C7 同一份（c7_threshold.FIX_SECTIONS、GOOD_SECTIONS）。沒有 section ⇒ 不看方向。
  沒有模型結果、只靠規則時：這一下引用了規則的特徵 ⇒ 方向交給 C7（D6b1 的 12/10 案例：
  引用沒過門檻的值放在做得好算成立）；這一下沒引用 ⇒ C8 照規則的方向擋（按下算）。
- 模型逾時、沒有結果 ⇒ 只靠規則，不因為模型掛掉就變無法判斷。
- 原因代碼：claim_against_sources、rule_model_disagree、model_uncertain、model_cannot_see、
  rule_cannot_see。
"""

from __future__ import annotations

from groundedcoach.verifier.arbitration import (
    against_claim,
    combine,
    cross_check_claim,
    reps_citing_rule_features,
)
from groundedcoach.verifier.checks import CheckContext, CheckResult, form_check
from groundedcoach.verifier.checks.c7_threshold import FIX_SECTIONS, GOOD_SECTIONS
from groundedcoach.verifier.settings import load_xcheck_settings

ID = "cross_model"
APPLIES_TO = ("form", "tempo")

# 載入時讀一次門檻：設錯（例 GC_XCHECK_HIGH < GC_XCHECK_LOW）啟動就報錯。
load_xcheck_settings()


def _direction(section: object) -> str | None:
    if section in FIX_SECTIONS:
        return "fix"
    if section in GOOD_SECTIONS:
        return "good"
    return None


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    fc = form_check(ctx.rules, claim.get("rule_id"))
    if fc is None:
        return None
    section = claim.get("section")
    checks = cross_check_claim(claim, fc, ctx.session, ctx.rules, ctx.judge_results)
    c7_reps = reps_citing_rule_features(claim, fc)
    worst = combine(against_claim(checks, _direction(section), str(section), c7_reps))
    if worst is None or worst.can_say:
        return None
    return worst.verdict, worst.detail, worst.reason_code or f"{ID}_{worst.verdict}"
