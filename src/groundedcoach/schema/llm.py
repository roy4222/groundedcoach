"""LLM 呼叫紀錄欄位（runs/llm_calls.jsonl 一次呼叫一列）。"""

from __future__ import annotations

# ---- LLM 呼叫紀錄（每次呼叫一列，T3）----
LLM_CALL_FIELDS: tuple[str, ...] = (
    "call_id", "ts", "model", "mode", "lang", "session_id", "prompt_ref",
    "prompt_tokens", "completion_tokens", "cost_usd", "cost_usd_reported", "latency_ms",
    "n_images", "text",
)  # fmt: skip
