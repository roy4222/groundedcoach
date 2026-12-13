"""即時模式的一組（D14a）：一組一個 FrameProcessor，做完存成一般的 session。

逐幀核心、觀察者（D2a3 關鍵幀等）、每下把關、組 session、寫檔都用 D2a2 的同一份，這裡只負責：
  - 影格的時間：用總機收到的時間（t_recv），以這一組的第一幀為 0，不用幀號除以幀率；
  - 這一組「開始了沒」：第一組從場次一開始就算；之後的組要等第一下算進去才算開始
    （休息時手機再送一次 end_set，不會變成一個空組）；
  - 存檔：finish → write_session（原子寫入 $GC_RUNS_DIR/sessions/<session_id>.json）。
push、save、discard 會在工作執行緒裡跑（姿勢分析很重）；引擎被取消時，工作執行緒裡的那一個還在跑
（或還在排隊），所以都拿同一把鎖：seal 之後、存了或丟了之後不能再 push；save 重複呼叫只寫一次，
存失敗過就不再試（FrameProcessor 可能已經 finish 一半）。
"""

from __future__ import annotations

import importlib
import threading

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
from groundedcoach.errors import GCError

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
        self.closed = False  # 已經存了或丟了：之後不能再 push
        self.sealed = False  # 不再收幀（引擎被取消）：之後不能再 push，還能存或丟
        self.saved = False  # session 已寫檔
        self.save_failed = False
        self._lock = threading.Lock()  # push、save、discard 不能同時碰 FrameProcessor 與關鍵幀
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
            if self.closed or self.sealed:
                raise GCError(f"live set {self.session_id} takes no more frames")
            return self._push(frame)

    def seal(self) -> None:
        """不再收幀（引擎被取消時用）：等進行中的 push、save 做完，還在排隊的 push 之後會被擋掉；
        之後 counted、saved 就是最終值。"""
        with self._lock:
            self.sealed = True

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

    def save(self, user_id: str | None) -> None:
        """組 session 並寫檔（寫檔前 assert_no_image）。已經存過就不再寫。之後這一組不能再 push。"""
        with self._lock:
            if not self.saved:
                if self.save_failed:
                    raise GCError(f"live set {self.session_id}: an earlier save failed")
                try:
                    # 和上傳那條路（vision 的 analyze）一樣補齊合約的鍵：schema_version、created_at、
                    # media…；少了它們，報告頁照 Session 合約讀 GET /api/sessions/<id> 會整頁讀不到
                    from groundedcoach.mcp.servers.vision import complete_session

                    res = self.proc.finish(live_source(), self.last_t, user_id=user_id)
                    session = complete_session(res.session, user_id=user_id or "")
                    write_session(session, self.app_settings.runs_dir)
                except BaseException:
                    self.save_failed = True
                    raise
                self.saved = True
            self.closed = True

    def discard(self) -> None:
        """不存檔：清掉觀察者在這一組寫的關鍵幀（D2a3 還沒裝就沒有要清的）。已經存了就不清。"""
        with self._lock:  # 等進行中的 push 做完，它寫的關鍵幀才清得到
            self.closed = True
            if self.saved:
                return
        try:
            keyframes = importlib.import_module(KEYFRAMES_MODULE)
        except ModuleNotFoundError as e:
            if e.name != KEYFRAMES_MODULE:  # 模組在、但它 import 的東西壞了：讓錯誤出去
                raise
            return
        purge = getattr(keyframes, "purge", None)
        if callable(purge):
            purge(self.session_id, self.app_settings.runs_dir)
