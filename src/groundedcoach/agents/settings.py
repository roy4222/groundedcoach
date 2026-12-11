"""流程總管的設定（D1d）：只從環境變數讀，每次呼叫都重讀，測試用 monkeypatch 換值。

config.Settings 在 ROY-635 之後凍結，新設定寫在各套件自己的 settings.py。
變數與預設值的說明在 env.d/D1d.env。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Mode = Literal["sequential", "parallel"]
MODES: tuple[Mode, ...] = ("sequential", "parallel")

DEFAULT_MODE: Mode = "parallel"
# 骨架分析在 Pi 上跑一支 40 多秒的影片要好幾分鐘，所以預設給寬一點；單站可用 station.timeout_s 覆寫。
DEFAULT_STATION_TIMEOUT_S = 600.0


@dataclass(frozen=True)
class OrchSettings:
    mode: Mode = DEFAULT_MODE
    station_timeout_s: float = DEFAULT_STATION_TIMEOUT_S


def parse_mode(raw: str) -> Mode:
    mode = raw.strip().lower()
    if mode not in MODES:
        raise ValueError(f"GC_ORCH_MODE 只能是 {'｜'.join(MODES)}，收到 {raw!r}")
    return mode  # type: ignore[return-value]


def load_orch_settings(env: Mapping[str, str] | None = None) -> OrchSettings:
    """讀 GC_ORCH_MODE、GC_ORCH_STATION_TIMEOUT（秒）；值不合法就丟 ValueError，不默默用預設。"""
    env = os.environ if env is None else env
    mode = parse_mode(env.get("GC_ORCH_MODE") or DEFAULT_MODE)
    raw_timeout = env.get("GC_ORCH_STATION_TIMEOUT") or str(DEFAULT_STATION_TIMEOUT_S)
    try:
        timeout = float(raw_timeout)
    except ValueError:
        raise ValueError(f"GC_ORCH_STATION_TIMEOUT 要是秒數，收到 {raw_timeout!r}") from None
    if not (math.isfinite(timeout) and timeout > 0):
        raise ValueError(f"GC_ORCH_STATION_TIMEOUT 要是大於 0 的有限秒數，收到 {raw_timeout!r}")
    return OrchSettings(mode=mode, station_timeout_s=timeout)
