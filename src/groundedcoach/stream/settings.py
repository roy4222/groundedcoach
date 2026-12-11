"""即時模式的設定：全部從環境變數讀（變數清單見 env.d/D7b1.env）。"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

from groundedcoach.errors import GCError


def _env_sec(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise GCError(f"{name} must be a number of seconds, got {raw!r}") from None


@dataclass(frozen=True)
class LiveSettings:
    """測試用 LiveSettings(...) 直接建；正式用 load_live_settings()。"""

    ring_sec: float = 10.0  # 環形緩衝留最近幾秒
    stall_sec: float = 3.0  # 接著卻幾秒沒幀 → stalled
    idle_close_sec: float = 60.0  # 幾秒沒幀 → 自動結束（從沒接上的場次也算，live_id 因此有時效）
    resume_sec: float = 30.0  # 斷線後幾秒內可以用同一個 live_id 接回
    engine: str = ""  # 引擎的模組路徑（要有 make_engine()）；空的＝只把幀拿掉、不分析

    def __post_init__(self) -> None:
        for name in ("ring_sec", "stall_sec", "idle_close_sec", "resume_sec"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0):
                raise GCError(f"GC_LIVE_{name.upper()} must be > 0, got {v}")
        if self.idle_close_sec <= self.stall_sec:
            raise GCError("GC_LIVE_IDLE_CLOSE_SEC must be greater than GC_LIVE_STALL_SEC")


def load_live_settings() -> LiveSettings:
    d = LiveSettings()
    return LiveSettings(
        ring_sec=_env_sec("GC_LIVE_RING_SEC", d.ring_sec),
        stall_sec=_env_sec("GC_LIVE_STALL_SEC", d.stall_sec),
        idle_close_sec=_env_sec("GC_LIVE_IDLE_CLOSE_SEC", d.idle_close_sec),
        resume_sec=_env_sec("GC_LIVE_RESUME_SEC", d.resume_sec),
        engine=os.environ.get("GC_LIVE_ENGINE", "").strip(),
    )
