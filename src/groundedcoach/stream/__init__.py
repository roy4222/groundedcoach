"""即時模式的底座（ROY-619 D7b1）：傳輸、總機、最新一幀、環形緩衝、引擎插槽。

傳輸（D7b2、D7b3）和引擎（D14a）只實作這裡的介面，不改它。用法見 `hub.py` 開頭。
"""

from groundedcoach.stream.engine_api import EVENT_TYPES, LiveContext, LiveEngine
from groundedcoach.stream.frames import Frame, FrameRing, LatestSlot
from groundedcoach.stream.hub import LiveError, LiveHandle, LiveHub, LiveSession
from groundedcoach.stream.settings import LiveSettings, load_live_settings
from groundedcoach.stream.transports import LiveTransport, load_transports

__all__ = [
    "EVENT_TYPES",
    "Frame",
    "FrameRing",
    "LatestSlot",
    "LiveContext",
    "LiveEngine",
    "LiveError",
    "LiveHandle",
    "LiveHub",
    "LiveSession",
    "LiveSettings",
    "LiveTransport",
    "load_live_settings",
    "load_transports",
]
