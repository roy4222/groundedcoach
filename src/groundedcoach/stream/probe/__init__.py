"""連線診斷（ROY-630 X6a）：畫面裡的時間碼、回 probe_echo 的探針引擎、診斷頁。只供量測。

- clock.py：encode_clock(ms) → 時間碼條；decode_clock(bgr) → ms 或 None。
- engine.py：GC_LIVE_ENGINE=groundedcoach.stream.probe.engine 時，每一幀回一則 probe_echo。
- static/probe.html：GET /api/live/probe 的頁面（GC_LIVE_PROBE=1 才有，端點在 api/routes/live_probe.py）。
"""

from groundedcoach.stream.probe.clock import decode_clock, encode_clock, stamp_clock

__all__ = ["decode_clock", "encode_clock", "stamp_clock"]
