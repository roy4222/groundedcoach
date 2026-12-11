"""探針引擎（ROY-630 X6a）：每拿到一幀就解時間碼，回一則 probe_echo。只供量測，不進產品合約。

接法照 D7b1 的插槽：`GC_LIVE_ENGINE=groundedcoach.stream.probe.engine`（模組有 make_engine()）。

probe_echo 的欄位：
- t_encoded：送端畫在畫面裡的毫秒數（送端自己的時鐘，2**32 的餘數）；讀不出來是 null。
- t_recv：後端收到這一幀的時間；t_done：解完（GC_PROBE_POSE=1 時是姿勢也算完）的時間。
  兩個都是後端 time.monotonic() 的秒數，只拿來相減（後端處理多久），不跟送端的時鐘比。
- n：這一場引擎處理到第幾幀（被較新的幀蓋掉的不算，丟幀數看場次狀態的 frames_dropped）。
- width、height：後端收到的畫面大小（WebRTC 頻寬不夠時會自己降解析度）。
- cpu_s：後端整個程序（含收流、解碼的執行緒）到 t_done 為止用掉的 CPU 秒數，從 /proc/self/stat 讀
  （沒有 /proc 的系統用 os.times()）。兩則相減再除以 t_done 的差＝這段時間用了幾個核心。
送端收到後用 (現在的毫秒數 − t_encoded) mod 2**32 算來回時間。

GC_PROBE_POSE=1：每一幀另外跑一次姿勢後端（GC_POSE_BACKEND 選哪個），量「同時跑姿勢模型」的負擔。
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.stream.probe.clock import decode_clock

if TYPE_CHECKING:  # D7b1 的介面；執行時只靠 next_frame()、emit()
    from groundedcoach.stream.engine_api import LiveContext

EVENT_TYPE = "probe_echo"
PROC_STAT = Path("/proc/self/stat")
_TICK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def process_cpu_seconds() -> float:
    """這個程序用掉的 CPU 秒數（user＋system，所有執行緒）。"""
    try:
        fields = PROC_STAT.read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / _TICK  # 第 14、15 欄 utime、stime
    except (OSError, IndexError, ValueError):
        t = os.times()
        return t.user + t.system


def probe_echo(t_encoded: int | None, t_recv: float, t_done: float, n: int, shape) -> dict:
    h, w = (shape[0], shape[1]) if shape is not None else (None, None)
    return {
        "type": EVENT_TYPE,
        "t_encoded": t_encoded,
        "t_recv": round(t_recv, 4),
        "t_done": round(t_done, 4),
        "n": n,
        "width": w,
        "height": h,
        "cpu_s": round(process_cpu_seconds(), 3),
    }


class ProbeEngine:
    """`pose` 給了就每幀跑 `pose.process(rgb, n, t)`。

    解 JPEG、讀時間碼、姿勢都在執行緒裡做：收流和這個引擎在同一個 event loop，卡住它會讓
    量到的延遲和收幀數失真（正式引擎也不該在 loop 裡做重的事）。
    """

    def __init__(self, pose: Any | None = None) -> None:
        self.pose = pose
        self.frames = 0
        self._pose_lock = threading.Lock()  # 收尾時不能在 process() 跑到一半就 close()
        self._pose_closed = False

    async def run(self, ctx: LiveContext) -> None:
        try:
            while True:
                frame = await ctx.next_frame()
                if frame is None:
                    continue
                ctx.emit(await self._echo(frame))
        finally:
            if self.pose is not None:
                # 被取消時執行緒裡可能還在跑 process()：在執行緒裡等它做完再關
                await asyncio.to_thread(self._close_pose)

    def _close_pose(self) -> None:
        with self._pose_lock:
            if not self._pose_closed:
                self._pose_closed = True
                self.pose.close()

    async def _echo(self, frame) -> dict:
        self.frames += 1
        n = self.frames
        t_encoded, shape = await asyncio.to_thread(self._analyse, frame, n)
        return probe_echo(t_encoded, frame.t_recv, time.monotonic(), n, shape)

    def _analyse(self, frame, n: int) -> tuple[int | None, tuple | None]:
        try:
            bgr: np.ndarray = frame.as_bgr()
        except GCError:  # 壞掉的 JPEG：照樣回一則，送端記成讀不出來
            return None, None
        t_encoded = decode_clock(bgr)
        if self.pose is not None:
            with self._pose_lock:
                if not self._pose_closed:
                    self.pose.process(bgr[..., ::-1].copy(), n, frame.t_recv)
        return t_encoded, bgr.shape


def make_engine() -> ProbeEngine:
    """D7b1 每一場呼叫一次。GC_PROBE_POSE=1 時同時載入姿勢後端（載不起來就 GCError，這場不開）。"""
    if os.environ.get("GC_PROBE_POSE", "").strip() == "1":
        from groundedcoach.vision.backends import make_backend

        return ProbeEngine(pose=make_backend())
    return ProbeEngine()
