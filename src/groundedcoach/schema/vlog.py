"""Verification Log v1.0 欄位與錯誤類型。"""

from __future__ import annotations

# ---- Verification Log v1.0（brief §4）----
VLOG_FIELDS: tuple[str, ...] = (
    "log_id", "date", "system_version", "mode", "test_case", "input_source", "exercise", "view",
    "prompt_ref", "llm_output_verbatim", "claim", "ground_truth", "verdict", "error_type",
    "severity", "root_cause", "planned_fix", "status_after_fix", "evidence_file",
)  # fmt: skip
ERROR_TYPES = ("hallucination", "logic_error", "prompt_injection", "context_loss", "counting_error")
