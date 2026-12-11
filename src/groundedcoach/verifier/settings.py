"""交叉查核（C8）的門檻設定。變數名與說明見 env.d/D6b4.env。

門檻套在「模型回傳的選項機率」上（不是校準過的機率）。0.7／0.3 是 12/10 決定 3 的提案值
（proposed），還沒校正；X1b、X2 有數字後再調環境變數，不改程式。

- 只用被選項目的機率（probabilities[choice]），不用 confidence 欄。
- 選了「有」的選項：機率 ≥ high ⇒ 模型說有。選了「沒有」的選項：機率 ≥ 1 − low ⇒ 模型說沒有
  （換成「有這個問題」的機率就是 ≤ low）。其他 ⇒ 模型沒把握。
- high 小於 low ⇒ GCError（c8 載入時就讀一次，啟動即報錯）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from groundedcoach.errors import GCError

DEFAULT_HIGH = 0.7  # proposed（12/10 決定 3），未校正
DEFAULT_LOW = 0.3  # proposed（12/10 決定 3），未校正
VALUE_STATUS = "proposed"


def _env_prob(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise GCError(f"{name} must be a number between 0 and 1, got {raw!r}") from None
    if not 0.0 <= value <= 1.0:
        raise GCError(f"{name} must be between 0 and 1, got {value}")
    return value


@dataclass(frozen=True)
class XCheckSettings:
    high: float = DEFAULT_HIGH
    low: float = DEFAULT_LOW

    def __post_init__(self) -> None:
        if self.high < self.low:
            raise GCError(
                f"GC_XCHECK_HIGH ({self.high}) must not be below GC_XCHECK_LOW ({self.low})"
            )

    @property
    def threshold_no(self) -> float:
        """選了「沒有」時，被選項目的機率要達到的值（＝1 − low）。"""
        return round(1.0 - self.low, 6)


def load_xcheck_settings() -> XCheckSettings:
    return XCheckSettings(
        high=_env_prob("GC_XCHECK_HIGH", DEFAULT_HIGH),
        low=_env_prob("GC_XCHECK_LOW", DEFAULT_LOW),
    )
