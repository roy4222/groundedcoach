"""D14a 即時引擎的替身：ROY-627 合併前，照它票面的插槽約定跑 D14b 的提示策略。

約定（ROY-627 工程細節＋PM 12/11 定案）：每一下結束時呼叫 `on_rep(row, now=偵測時間)`，回傳的每一則
當 `cue` 事件送出；每組結束時 `set_end` 事件併上 `on_set_end()` 的內容（`cues_suppressed`），提示狀態歸零。
發出的事件照 C1f（contracts/src/live.ts）：hello、rep_counted、cue、set_end；`seq`、`t`、`set`、`timing`
由引擎補（timing 只在 GC_LIVE_TIMING=1 時有值，這裡是 null）。一個替身只跑一組。
`run_frames` 走 ROY-684 的逐幀核心（`FrameProcessor.push`，D14a 也用它），不是寫死的事件清單。
不掛登記的觀察者與把關（關鍵幀會寫檔；D2d 的把關合併後另外驗）。
D14a 合併後，整合測試改接真引擎，這個替身刪掉。
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import numpy as np

from groundedcoach.analysis.frame_processor import FrameProcessor
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise

LIVE_ID = "0123456789abcdef0123456789abcdef"


class StubEngine:
    def __init__(self, policy) -> None:
        self.policy = policy
        self.events: list[dict] = []
        self.count = 0
        self.rep_t_end: dict[int, float] = {}  # 第幾下 → 那一下的 t_end（測試量延遲用，不是事件）
        hello = {"type": "hello", "live_id": LIVE_ID, "exercise": policy.exercise,
                 "transport": "ws", "resumed": False, "set": 1, "count": 0,
                 "schema_version": "1.0"}  # fmt: skip
        self._emit(hello, 0.0)

    def _emit(self, ev: dict, t: float) -> None:
        t = max(round(t, 3), self.events[-1]["t"] if self.events else 0.0)  # t 不倒退
        self.events.append({**ev, "seq": len(self.events) + 1, "t": t})

    def rep_done(self, row: dict, now: float) -> None:
        if row.get("counted", True):
            self.count += 1
            self.rep_t_end[self.count] = row["t_end"]
            self._emit({"type": "rep_counted", "set": 1, "count": self.count, "timing": None}, now)
        for cue in self.policy.on_rep(row, now=now):
            self._emit({**cue, "set": 1, "timing": None}, now)

    def end_set(self, now: float) -> None:
        ev = {"type": "set_end", "set": 1, "count": self.count, "session_id": "stub-set-1",
              "reason": "end_set", **self.policy.on_set_end()}  # fmt: skip
        self._emit(ev, now)

    def run_rows(self, rows: list[dict], *, lag: float = 0.2) -> StubEngine:
        """每一下在 t_end + lag 時結束（引擎偵測到一下完成的時間）。"""
        for r in rows:
            self.rep_done(r, now=r["t_end"] + lag)
        self.end_set(now=(rows[-1]["t_end"] if rows else 0.0) + 5.0)
        return self

    def run_frames(
        self,
        backend,
        times: Iterable[float],
        *,
        exercise: str,
        exercises_dir: Path = EXERCISES_DIR,
    ) -> StubEngine:
        """一幀一幀 push 進逐幀核心；這一幀剛完成一下就呼叫插槽。now＝那一幀的時間。"""
        rules = load_exercise(exercise, exercises_dir)
        fp = FrameProcessor(exercise, rules, backend, exercises_dir=exercises_dir)
        rgb = np.zeros((8, 8, 3), dtype=np.uint8)  # 測試後端不看影像
        t = 0.0
        for i, t in enumerate(times):
            out = fp.push(rgb, i, t)
            if out.rep is not None:
                self.rep_done(out.rep.to_dict(), now=out.t_sec)
        self.end_set(now=t)
        return self

    # ---- 查詢 ----
    def cues(self) -> list[dict]:
        return [e for e in self.events if e["type"] == "cue"]

    def set_end(self) -> dict:
        ends = [e for e in self.events if e["type"] == "set_end"]
        assert len(ends) == 1, ends
        return ends[0]

    def suppressed(self, reason: str | None = None) -> list[dict]:
        out = self.set_end()["cues_suppressed"]
        return [s for s in out if reason is None or s["reason"] == reason]
