"""System 2 coach 輸出：說法（claim）、證據、查核結果；期末報告四段的欄位清單。"""

from __future__ import annotations

from typing import Literal

Verdict = Literal["supported", "contradicted", "unsupported", "unobservable"]


# ---- System 2 coach 輸出（brief §5）----
ClaimType = Literal["form", "count", "tempo", "safety", "encouragement"]
COACH_OUTPUT_FIELDS = ("summary", "claims", "cannot_judge", "next_set_tip", "lang")
CLAIM_FIELDS = ("id", "text", "type", "evidence", "rule_id", "joint", "required_view")
EVIDENCE_FIELDS = ("rep", "field", "value")


# ---- 期末報告四段（D6a，欄位以合約 C1 步驟 2 contracts/src/report.ts 為準；只增不改）----
Section = Literal["overview", "to_fix", "did_well", "next_set"]
SECTIONS: tuple[Section, ...] = ("overview", "to_fix", "did_well", "next_set")
# 每句：期中 7 鍵＋期末新鍵（順序照合約）
SENTENCE_FIELDS = (
    *CLAIM_FIELDS,
    "section", "check_ids", "basis", "keyframes", "certainty", "rank_reason", "verifier",
)  # fmt: skip
Certainty = Literal["firm", "suggestion"]
BASIS_KINDS = ("rule", "model", "both", "count", "none")
SEVERITIES = ("low", "medium", "high")  # 小到大
# 報告：期中 5 鍵＋期末新鍵（順序照合約）
REPORT_FIELDS = (
    *COACH_OUTPUT_FIELDS,
    "schema_version", "session_id", "user_id", "exercise", "trace", "system1", "removed",
    "omitted", "errors", "meta", "policy", "sections", "reps",
)  # fmt: skip
# 看不到的項目（cannot_judge）的原因代碼
CANNOT_JUDGE_CODES = (
    "view_not_supported",  # 規則要求的視角不含這一場的視角
    "joint_out_of_frame",  # 規則要的關節出鏡
    "low_confidence",  # 關節看不清楚（D2d 的 rule_checks）
    "no_data",  # 數據列沒有這條規則要的值
    "model_cannot_see",  # 決策模型標不可判
    "unobservable_by_design",  # 規則檔的 unobservable 清單（骨架量不到）
)
# 被擠掉的候選（omitted）的原因
OMIT_REASONS = ("over_quota", "below_min_severity")
# 草稿與報告 errors[].code
ERROR_CODES = (
    "unknown_rule",  # 旗標或 rule_checks 指到規則檔裡沒有的規則
    "evidence_field_missing",  # 證據要的欄位不在數據列（頂層純量欄）
    "evidence_below_threshold",  # 數據列的值沒有越過門檻
    "policy_default",  # policy 缺 level，用新手預設
    "judge_unmapped",  # 決策模型的題目對不到規則（沒帶 maps_to_rule、題號也不是規則代號）
    "text_rejected",  # 語言模型寫的句子沒過檢查，退回內建訊息（步驟 2）
    "text_missing",  # 語言模型漏寫某句，用內建訊息（步驟 2）
    "llm_failed",  # 語言模型呼叫失敗或逾時，全部用內建訊息（步驟 2）
)
