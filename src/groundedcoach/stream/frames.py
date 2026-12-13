"""影格、最新一幀的位置、環形緩衝。影格只在記憶體，不落地。

收流迴圈只呼叫 `LatestSlot.put` 和 `FrameRing.append`，兩個都不等待、不解碼：
姿勢分析慢的時候，舊的幀被新的蓋掉（記在 `dropped`），延遲不會累積。
全部在同一個 event loop 裡呼叫，不跨執行緒。
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from groundedcoach.errors import GCError


@dataclass(eq=False)
class Frame:
    """一張影格。`t_recv` 是後端收到時的 time.monotonic() 秒；`t_capture` 是手機給的拍攝時間（可無）。

    WebSocket 傳來的是 `jpeg`，WebRTC 解出來的是 `bgr`；至少要有一個。
    """

    t_recv: float
    t_capture: float | None = None
    jpeg: bytes | None = None
    bgr: np.ndarray | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.jpeg is None and self.bgr is None:
            raise ValueError("Frame needs jpeg or bgr")

    def as_bgr(self) -> np.ndarray:
        """要用時才解碼 JPEG，解一次就留著。"""
        if self.bgr is None:
            import cv2

            img = cv2.imdecode(np.frombuffer(self.jpeg or b"", np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise GCError("frame is not a decodable JPEG")
            self.bgr = img
        return self.bgr


class LatestSlot:
    """最新一幀的位置：最多放一張。put 不等待，蓋掉還沒被拿走的那張就 dropped +1。"""

    def __init__(self) -> None:
        self._frame: Frame | None = None
        self._ready = asyncio.Event()
        self.put_count = 0
        self.taken = 0
        self.dropped = 0

    def __len__(self) -> int:
        return 0 if self._frame is None else 1

    def put(self, frame: Frame) -> None:
        if self._frame is not None:
            self.dropped += 1
        self._frame = frame
        self.put_count += 1
        self._ready.set()

    def take_nowait(self) -> Frame | None:
        frame, self._frame = self._frame, None
        self._ready.clear()
        if frame is not None:
            self.taken += 1
        return frame

    async def take(self, timeout: float | None = None) -> Frame | None:
        """等到有幀就拿走最新的那張；timeout 秒內都沒有回 None。"""
        if self._frame is None:
            self._ready.clear()
            try:
                await asyncio.wait_for(self._ready.wait(), timeout)
            except asyncio.TimeoutError:
                return None
        return self.take_nowait()

    def clear(self) -> None:
        self._frame = None
        self._ready.clear()


class FrameRing:
    """最近 `window_sec` 秒的影格（以 t_recv 算），給挑關鍵幀用。

    只存 JPEG 位元組、不存解開的畫面（10 秒 × 每秒 15 幀約幾 MB）。只有 bgr 的幀不收，
    記在 `skipped`：要進緩衝的傳輸（D7b2）在收流迴圈之外編好 JPEG 再一起帶進來。
    手機送多快、多大不由我們決定，所以另有上限：最多 window_sec × 每秒 30 張、總共 max_bytes，
    超過就丟最舊的。
    """

    def __init__(self, window_sec: float, *, max_fps: int = 30, max_bytes: int = 64 << 20) -> None:
        self.window_sec = window_sec
        self.max_frames = max(1, int(window_sec * max_fps))
        self.max_bytes = max_bytes
        self.nbytes = 0
        self._frames: deque[Frame] = deque()
        self.skipped = 0

    def __len__(self) -> int:
        return len(self._frames)

    def append(self, frame: Frame) -> bool:
        if frame.jpeg is None or (self._frames and frame.t_recv < self._frames[-1].t_recv):
            self.skipped += 1
            return False
        self._frames.append(Frame(frame.t_recv, frame.t_capture, jpeg=frame.jpeg))
        self.nbytes += len(frame.jpeg)
        cutoff = frame.t_recv - self.window_sec
        while len(self._frames) > 1 and (
            self._frames[0].t_recv < cutoff
            or len(self._frames) > self.max_frames
            or self.nbytes > self.max_bytes
        ):
            self.nbytes -= len(self._frames.popleft().jpeg or b"")
        return True

    def frames(self) -> list[Frame]:
        """由舊到新的副本清單。"""
        return list(self._frames)

    def clear(self) -> None:
        self._frames.clear()
        self.nbytes = 0
