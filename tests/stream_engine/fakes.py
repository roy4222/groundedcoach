"""即時總機的替身：照 D7b1（ROY-619）的 LiveContext 與 LiveHub 做（真總機的整合測試在 test_hub_integration）。

引擎用得到的（D7b1 的 engine_api.LiveContext）：
  `next_frame()`（async，等到有幀才回）、`emit(event)`（同步）、`controls`（asyncio.Queue）、
  `ring`、`exercise`、`user_id`、`stats()`（{received, dropped, fps}）、`t0`（建立場次的 time.monotonic()）。
總機那一側也照做（C1f）：
  - 一開始送 hello；每則事件蓋 seq（從 1 起）與 t（從 t0 起算的秒數，取到小數 3 位）。
  - 結束一場（`stop`）：先取消引擎、最多等 CLEANUP_SEC 秒讓它收尾（這段時間的事件照送），之後才送
    closed；closed 之後的事件丟掉（記在 after_close）。
  - stats 由總機送（每 5 秒），引擎不送；這裡不模擬心跳，測試直接看 `stats()`。
`Frame.t_recv` 用 time.monotonic()（傳輸的做法，PM 12/11 定：引擎時鐘統一用 monotonic）。
最新一幀的位置只放一張（D7b1 驗收 1）：新的一幀進來時上一張還沒被取走，就蓋掉並 dropped += 1。
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from groundedcoach.stream.hub import SCHEMA_VERSION

CLEANUP_SEC = 2.0  # D7b1 hub.CLEANUP_SEC：結束一場時最多等引擎收尾幾秒
LIVE_ID = "fake_live_0123456789abcdef"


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
        self.t0 = time.monotonic()
        self.controls: asyncio.Queue = asyncio.Queue()
        self.ring: deque = deque(maxlen=150)
        self.events: list[dict] = []
        self.emit_times: list[float] = []
        self.after_close: list[dict] = []  # 總機已經 closed 之後引擎才送的（手機收不到）
        self.received = 0
        self.dropped = 0
        self.late: list[float] = []  # 送幀比排定晚了幾秒（run_live 填）
        self.taken: list[Frame] = []  # 引擎實際拿走的幀（沒被蓋掉的那些）
        self.closed_reason: str | None = None
        self._seq = 0
        self._slot: Frame | None = None
        self._new = asyncio.Event()
        self._send(
            {
                "type": "hello",
                "live_id": LIVE_ID,
                "exercise": exercise,
                "transport": "ws",
                "resumed": False,
                "set": 1,
                "count": 0,
                "schema_version": SCHEMA_VERSION,
            }
        )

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

    def close(self, reason: str = "stopped") -> None:
        """總機送 closed；之後引擎送的事件都丟掉。"""
        if self.closed_reason is None:
            self._send({"type": "closed", "reason": reason})
            self.closed_reason = reason

    # ---- 引擎那一側（LiveContext）----
    async def next_frame(self) -> Frame:
        while self._slot is None:
            self._new.clear()
            await self._new.wait()
        frame, self._slot = self._slot, None
        self.taken.append(frame)
        return frame

    def emit(self, event: dict) -> None:
        if self.closed_reason is not None:
            self.after_close.append(dict(event))
            return
        self._send(event)

    def stats(self) -> dict:
        return {"received": self.received, "dropped": self.dropped, "fps": 0.0}

    def _send(self, event: dict) -> None:
        self._seq += 1
        now = time.monotonic()
        body = {k: v for k, v in event.items() if k not in ("type", "seq", "t")}
        self.events.append(
            {"type": event["type"], "seq": self._seq, "t": round(now - self.t0, 3), **body}
        )
        self.emit_times.append(now)

    # ---- 測試用 ----
    def of_type(self, kind: str) -> list[dict]:
        return [e for e in self.events if e.get("type") == kind]

    def types(self, *, keypoints: bool = False) -> list[str]:
        """事件型別的順序。keypoints（每幀的骨架，最多每秒 10 則）預設不列：看計次與一組的流程用。"""
        return [e.get("type") for e in self.events if keypoints or e.get("type") != "keypoints"]


async def stop(ctx: FakeLiveContext, task: asyncio.Task, reason: str = "stopped") -> None:
    """照總機結束一場：取消引擎、最多等 CLEANUP_SEC 秒，然後送 closed。

    引擎先自己出錯結束的（例：存檔失敗）把例外丟出來；收尾超過 CLEANUP_SEC 算失敗
    （總機會直接送 closed，引擎收尾的 set_end 就送不到手機）。
    """
    if not task.done():
        task.cancel()
    done, _ = await asyncio.wait([task], timeout=CLEANUP_SEC)
    ctx.close(reason)
    assert task in done, f"引擎被取消後 {CLEANUP_SEC} 秒還沒收完尾"
    if not task.cancelled() and task.exception() is not None:
        raise task.exception()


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
