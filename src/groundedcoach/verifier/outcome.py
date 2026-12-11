"""四值裁定 → 給使用者看的外層狀態（verified／needs_action）與原因代碼。

supported 是 verified；其他三個是 needs_action，帶原因代碼。原因代碼預設是「查核項名_裁定」，
查核項可以給更細的代碼（例：reject_reason_as_rule）。needs_action 之後是改寫成功（rewritten）
還是寫「無法判斷」（undecidable），由 D6b3 決定，不在這裡。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from groundedcoach.errors import GCError
from groundedcoach.verifier.arbitration import reason_codes as cross_model_reason_codes
from groundedcoach.verifier.rules_verifier import ClaimVerdict

Status = Literal["verified", "needs_action"]

STATUS_OF_VERDICT: dict[str, Status] = {
    "supported": "verified",
    "contradicted": "needs_action",
    "unsupported": "needs_action",
    "unobservable": "needs_action",
}

# 已知的原因代碼 → 白話說明。新增查核項時，把它會給的代碼加在這裡。
REASON_CODES: dict[str, str] = {
    "count_contradicted": "次數和 summary 的 reps_counted 不同",
    "unobservable_topic_unobservable": "講到規則檔列為看不到的項目",
    "view_unobservable": "規則要求的視角不含這一場的視角",
    "rule_exists_unsupported": "rule_id 不在規則檔裡",
    "evidence_contradicted": "evidence 的值和數據列對不上，或欄位、下數不存在",
    "evidence_unsupported": "需要 evidence 的句子沒有 evidence",
    "praise_contradicted": "有被退的下或有旗標，卻用了完美這類稱讚",
    "reject_reason_as_rule": "把退件原因（如 low_confidence）當成規則代號",
    "evidence_below_threshold": "證據的數字沒有過那條規則的門檻",
    "evidence_crosses_threshold": "放在做得好的那一段，證據的數字卻過了門檻",
    **cross_model_reason_codes(),  # C8（ROY-683）：正本在 verifier/arbitration_table.json
}


@dataclass(frozen=True)
class ClaimStatus:
    status: Status
    reason_code: str | None  # verified 時是 None


def reason_code(v: ClaimVerdict) -> str:
    return v.reason_code or f"{v.check}_{v.verdict}"


def to_status(v: ClaimVerdict) -> ClaimStatus:
    if v.verdict not in STATUS_OF_VERDICT:
        raise GCError(f"unknown verdict {v.verdict!r}")
    status = STATUS_OF_VERDICT[v.verdict]
    return ClaimStatus(status, None if status == "verified" else reason_code(v))
