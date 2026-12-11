"""即時引擎的插槽（引擎本體是 D14a 的）與即時事件。

引擎是一個物件，有 `async run(ctx)`：用 `ctx.next_frame()` 拿最新一幀、`ctx.emit(event)` 發事件。
`GC_LIVE_ENGINE` 填模組路徑，那個模組要有 `make_engine() -> LiveEngine`；每一場新建一個引擎，
所以同一場斷線續接時引擎狀態（例：已經數到幾下）延續，換一場就從頭。
`run` 正常結束＝這場結束（closed，原因 engine_done）；丟例外＝error 事件＋closed（engine_error）。
這場被結束（superseded、idle、resume_timeout、deleted）時，引擎的工作被取消：`next_frame()`
那裡丟 CancelledError，要收尾就用 try/finally（最多等 2 秒）。

事件一則一個 dict，`type` 照 C1f（ROY-623）草案；欄位以 C1f 合併後的合約為準。
"""

from __future__ import annotations

import asyncio
import importlib
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from groundedcoach.errors import GCError
from groundedcoach.stream.frames import Frame, FrameRing, LatestSlot

EVENT_TYPES = (
    "hello",
    "rep_counted",
    "cue",
    "keypoints",
    "set_end",
    "report_ready",
    "set_discarded",
    "stalled",
    "closed",
    "stats",
    "error",
)


def event(type_: str, **fields: Any) -> dict:
    return checked({"type": type_, **fields})


def checked(ev: dict) -> dict:
    """事件型別不在 EVENT_TYPES → GCError（引擎發錯事件，這場以 engine_error 結束）。"""
    if ev.get("type") not in EVENT_TYPES:
        raise GCError(f"unknown live event type {ev.get('type')!r}")
    return dict(ev)


class LiveContext:
    """引擎看得到的全部東西；引擎不碰總機與傳輸。

    `controls` 是手機送來的控制訊息（dict，型別照 C1f）的 asyncio.Queue，滿了丟最舊的；總機不看內容。
    `stats()` 回 {frames_received, fps, frames_dropped}，和 GET /api/live/sessions/{live_id} 同名。
    """

    def __init__(
        self,
        *,
        exercise: str,
        user_id: str,
        slot: LatestSlot,
        ring: FrameRing,
        controls: asyncio.Queue,
        emit: Callable[[dict], None],
        stats: Callable[[], dict],
    ) -> None:
        self.exercise = exercise
        self.user_id = user_id
        self.ring = ring
        self.controls = controls
        self._slot = slot
        self._emit = emit
        self.stats = stats

    async def next_frame(self, timeout: float | None = None) -> Frame | None:
        """等下一張比上次拿的新的幀（中間的已被蓋掉）。timeout 秒內沒有回 None；沒給就一直等。"""
        return await self._slot.take(timeout)

    def emit(self, ev: dict) -> None:
        self._emit(checked(ev))


@runtime_checkable
class LiveEngine(Protocol):
    async def run(self, ctx: LiveContext) -> None: ...


class NullEngine:
    """沒設 GC_LIVE_ENGINE 時用：只把幀拿掉，不分析、不發事件。"""

    async def run(self, ctx: LiveContext) -> None:
        while True:
            await ctx.next_frame()


def resolve_engine(module_path: str) -> Callable[[], LiveEngine]:
    """GC_LIVE_ENGINE → 建引擎的函式。建總機時就檢查，壞掉直接 GCError。"""
    if not module_path:
        return NullEngine
    try:
        mod = importlib.import_module(module_path)
    except ImportError as e:
        raise GCError(f"GC_LIVE_ENGINE: cannot import {module_path!r}: {e}") from None
    make = getattr(mod, "make_engine", None)
    if not callable(make):
        raise GCError(f"GC_LIVE_ENGINE: {module_path} must define make_engine()")
    return make
