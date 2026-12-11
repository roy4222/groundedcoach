"""LLM 呼叫紀錄欄位（runs/llm_calls.jsonl 一次呼叫一列）。"""

from __future__ import annotations

# ---- LLM 呼叫紀錄（每次呼叫一列，T3）----
# 前 14 欄是期中的順序，不動；X16（ROY-665）只在後面加欄。舊紀錄讀回時新欄補 None。
LLM_CALL_FIELDS: tuple[str, ...] = (
    "call_id", "ts", "model", "mode", "lang", "session_id", "prompt_ref",
    "prompt_tokens", "completion_tokens", "cost_usd", "cost_usd_reported", "latency_ms",
    "n_images", "text",
    "role", "provider", "reasoning_tokens", "finish_reason", "schema_ok", "error", "fallback_from",
)  # fmt: skip
