"""成本：usage × 每百萬 token 價格（brief D8；價格來自 Settings）。"""

from __future__ import annotations


def cost_usd(
    prompt_tokens: int, completion_tokens: int, price_in_per_m: float, price_out_per_m: float
) -> float:
    """1000／500 tokens @ 0.15／0.60 ⇒ 0.00045。四捨五入到 1e-10，避免浮點尾巴進 log。"""
    raw = (prompt_tokens * price_in_per_m + completion_tokens * price_out_per_m) / 1_000_000
    return round(raw, 10)
