"""即時總機的替身：照 D7b1（ROY-619）票面的介面做，D7b1 合併後改接真的 LiveHub。

票面介面（引擎只用這些）：
  Frame(t_recv, t_capture, jpeg, bgr)；`.as_bgr()` 要用時才解碼。
  LiveContext：`next_frame()`、`emit(event)`、`ring`、`exercise`、`user_id`、`controls`。
另外假設（已請主腦轉告 D7b1）：`next_frame()` 是 async，場次關閉回 None；`controls` 是
asyncio.Queue；`stats()` 回 {"received", "dropped"}。
`t_recv` 用 time.monotonic()（傳輸那邊的做法，PM 12/11 定：引擎時鐘統一用 monotonic）。

最新一幀的位置只放一張（D7b1 驗收 1）：新的一幀進來時上一張還沒被取走，就蓋掉並 dropped += 1。
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Frame:
    t_recv: float
    t_capture: float | None = None
    jpeg: bytes | None = None
    bgr: np.ndarray | None = None
    k: int | None = None  # 測試用：送出時的序號（D7b1 的 Frame 沒有這欄）

    def as_bgr(self) -> np.ndarray:
        if self.bgr is None:
            buf = np.frombuffer(self.jpeg or b"", np.uint8)
            self.bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        return self.bgr


class FakeLiveContext:
    def __init__(self, exercise: str = "bicep_curl", user_id: str = "demo_live"):
        self.exercise = exercise
        self.user_id = user_id
        self.controls: asyncio.Queue = asyncio.Queue()
        self.ring: deque = deque(maxlen=150)
        self.events: list[dict] = []
        self.emit_times: list[float] = []
        self.received = 0
        self.dropped = 0
        self.late: list[float] = []  # 送幀比排定晚了幾秒（run_live 填）
        self.taken: list[Frame] = []  # 引擎實際拿走的幀（沒被蓋掉的那些）
        self._slot: Frame | None = None
        self._new = asyncio.Event()
        self._closed = False

    # ---- 傳輸那一側 ----
    def push(self, frame: Frame) -> None:
        self.received += 1
        if self._slot is not None:
            self.dropped += 1
        self._slot = frame
        self.ring.append(frame)
        self._new.set()

    def control(self, msg: dict) -> None:
        self.controls.put_nowait(msg)

    def close(self) -> None:
        self._closed = True
        self._new.set()

    # ---- 引擎那一側（LiveContext）----
    async def next_frame(self) -> Frame | None:
        while self._slot is None:
            if self._closed:
                return None
            self._new.clear()
            await self._new.wait()
        frame, self._slot = self._slot, None
        self.taken.append(frame)
        return frame

    def emit(self, event: dict) -> None:
        self.events.append(dict(event))
        self.emit_times.append(time.monotonic())

    def stats(self) -> dict:
        return {"received": self.received, "dropped": self.dropped}

    # ---- 測試用 ----
    def of_type(self, kind: str) -> list[dict]:
        return [e for e in self.events if e.get("type") == kind]

    def types(self) -> list[str]:
        return [e.get("type") for e in self.events if e.get("type") != "stats"]


async def feed(
    ctx: FakeLiveContext,
    frames: list[np.ndarray],
    fps: float,
    *,
    jpeg: bool = False,
) -> list[float]:
    """照真實時間間隔一幀一幀送（第 k 幀排在 t0 + k/fps）；回每幀實際送出比排定晚了幾秒。

    t_capture 放排定時間（手機拍下的時間）；t_recv 是總機真的收到的時間。
    """
    t0 = time.monotonic()
    late: list[float] = []
    for k, bgr in enumerate(frames):
        due = t0 + k / fps
        delay = due - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        now = time.monotonic()
        late.append(now - due)
        if jpeg:
            ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])
            assert ok
            ctx.push(Frame(t_recv=now, t_capture=due, jpeg=buf.tobytes(), k=k))
        else:
            ctx.push(Frame(t_recv=now, t_capture=due, bgr=bgr, k=k))
    return late


async def idle(seconds: float) -> None:
    await asyncio.sleep(seconds)
