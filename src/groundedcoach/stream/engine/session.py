"""即時模式的一組（D14a）：一組一個 FrameProcessor，做完存成一般的 session。

逐幀核心、觀察者（D2a3 關鍵幀等）、每下把關、組 session、寫檔都用 D2a2 的同一份，這裡只負責：
  - 影格的時間：用總機收到的時間（t_recv），以這一組的第一幀為 0，不用幀號除以幀率；
  - 這一組「開始了沒」：第一組從場次一開始就算；之後的組要等第一下算進去才算開始
    （休息時手機再送一次 end_set，不會變成一個空組）；
  - 存檔：finish → write_session（原子寫入 $GC_RUNS_DIR/sessions/<session_id>.json）。
push 會在工作執行緒裡跑（姿勢分析很重），其他方法在事件迴圈裡呼叫。
"""

from __future__ import annotations

import importlib
import threading
from pathlib import Path

import cv2

from groundedcoach.analysis.frame_processor import (
    GATE_REGISTRY,
    OBSERVER_REGISTRY,
    AnalysisContext,
    FrameOutput,
    FrameProcessor,
    live_session_id,
    load_registered,
)
from groundedcoach.config import Settings
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.session import write_session

KEYFRAMES_MODULE = "groundedcoach.vision.keyframes"  # D2a3：丟掉一組時清它寫的圖


def live_source() -> dict:
    return {"type": "live", "path_or_url": None, "license": None}


class LiveSet:
    def __init__(
        self,
        *,
        index: int,
        exercise: str,
        rules: ExerciseRules,
        backend,
        app_settings: Settings,
        opened: bool,
        counter_mode: str = "hysteresis",
    ):
        self.index = index  # 這一場即時裡的第幾組（1 起算）
        self.session_id = live_session_id()
        self.app_settings = app_settings
        self.opened = opened
        self.closed = False  # 已經存了或丟了
        self._lock = (
            threading.Lock()
        )  # push 在工作執行緒跑；取消時的 save 不能和它同時碰 FrameProcessor
        self.counted = 0
        self.n_frames = 0
        self.t0: float | None = None  # 第一幀的 t_recv
        self.last_t = 0.0  # 最後一幀的相對秒數
        self.state: str | None = None  # 計次狀態（最後一幀處理完後）
        actx = AnalysisContext(
            session_id=self.session_id,
            exercise=exercise,
            rules=rules,
            counter_mode=counter_mode,
            fps=None,
            settings=app_settings,
            source=live_source(),
        )
        self.proc = FrameProcessor(
            exercise,
            rules,
            backend,
            counter_mode,
            load_registered(OBSERVER_REGISTRY, actx),
            load_registered(GATE_REGISTRY, actx),
            session_id=self.session_id,
            exercises_dir=app_settings.exercises_dir,
        )

    def push(self, frame) -> FrameOutput:
        """一幀 → FrameOutput（在工作執行緒裡跑：解碼、轉 RGB、姿勢、計次）。"""
        with self._lock:
            return self._push(frame)

    def _push(self, frame) -> FrameOutput:
        rgb = cv2.cvtColor(frame.as_bgr(), cv2.COLOR_BGR2RGB)
        if self.t0 is None:
            self.t0 = frame.t_recv
        t = max(0.0, frame.t_recv - self.t0)
        out = self.proc.push(rgb, self.n_frames, t)
        self.n_frames += 1
        self.last_t = t
        self.state = out.state
        if out.rep is not None and out.rep.counted:
            self.counted += 1
            self.opened = True
        return out

    def save(self, user_id: str | None) -> tuple[dict, Path]:
        """組 session 並寫檔（寫檔前 assert_no_image）。之後這一組不能再 push。"""
        with self._lock:
            res = self.proc.finish(live_source(), self.last_t, user_id=user_id)
            path = write_session(res.session, self.app_settings.runs_dir)
            return res.session, path

    def discard(self) -> None:
        """不存檔：清掉觀察者在這一組寫的關鍵幀（D2a3 還沒裝就沒有要清的）。"""
        try:
            keyframes = importlib.import_module(KEYFRAMES_MODULE)
        except ModuleNotFoundError as e:
            if e.name != KEYFRAMES_MODULE:  # 模組在、但它 import 的東西壞了：讓錯誤出去
                raise
            return
        purge = getattr(keyframes, "purge", None)
        if callable(purge):
            purge(self.session_id, self.app_settings.runs_dir)
