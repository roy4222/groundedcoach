"""即時計次引擎的設定（D14a）：全部從環境變數讀，變數清單見 env.d/D14a.env。"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

from groundedcoach.errors import GCError

DEFAULT_SET_END_SEC = 8.0
DEFAULT_MIN_REPS = 1


@dataclass(frozen=True)
class LiveEngineSettings:
    """測試用 LiveEngineSettings(...) 直接建；正式用 load_engine_settings()。"""

    set_end_sec: float = DEFAULT_SET_END_SEC  # 最後一下之後幾秒沒有新的一下 ⇒ 這一組結束
    min_reps: int = DEFAULT_MIN_REPS  # 一組至少幾下才存；不到就丟掉（set_discarded）
    timing: bool = False  # 事件多帶 timing（t_recv、t_pose_done、t_emit），給 X7c 量延遲

    def __post_init__(self) -> None:
        if not (math.isfinite(self.set_end_sec) and self.set_end_sec > 0):
            raise GCError(
                f"GC_LIVE_SET_END_SEC must be a finite number > 0, got {self.set_end_sec!r}"
            )
        if self.min_reps < 1:
            raise GCError(f"GC_LIVE_MIN_REPS must be >= 1, got {self.min_reps!r}")


def _get(env: Mapping[str, str], name: str) -> str | None:
    raw = env.get(name)
    return raw.strip() if raw is not None and raw.strip() != "" else None


def load_engine_settings(env: Mapping[str, str] | None = None) -> LiveEngineSettings:
    env = os.environ if env is None else env
    kw: dict = {}
    if (raw := _get(env, "GC_LIVE_SET_END_SEC")) is not None:
        try:
            kw["set_end_sec"] = float(raw)
        except ValueError:
            raise GCError(f"GC_LIVE_SET_END_SEC must be a number, got {raw!r}") from None
    if (raw := _get(env, "GC_LIVE_MIN_REPS")) is not None:
        try:
            kw["min_reps"] = int(raw)
        except ValueError:
            raise GCError(f"GC_LIVE_MIN_REPS must be an integer, got {raw!r}") from None
    if (raw := _get(env, "GC_LIVE_TIMING")) is not None:
        if raw not in ("0", "1"):
            raise GCError(f"GC_LIVE_TIMING must be 0 or 1, got {raw!r}")
        kw["timing"] = raw == "1"
    return LiveEngineSettings(**kw)
