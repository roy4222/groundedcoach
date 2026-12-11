"""D14a 即時引擎的替身：ROY-627 合併前，照它票面的插槽約定跑 D14b 的提示策略。

約定（ROY-627 工程細節＋PM 12/11 定案）：每一下結束時呼叫 `on_rep(row, now=偵測時間)`，回傳的每一則
當 `cue` 事件送出；每組結束時 `set_end` 事件併上 `on_set_end()` 的內容（`cues_suppressed`），提示狀態歸零。
`run_frames` 走真的計次狀態機與每下資料（`RepCounter`、`build_rep_row`），不是寫死的事件清單。
D14a 合併後，整合測試改接真引擎，這個替身刪掉。
"""

from __future__ import annotations

from pathlib import Path

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.features import counter_feature
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter

EVENT_TYPES = ("rep_counted", "cue", "set_end")  # 這個替身會發的；C1f 的完整清單見 D7b1


class StubEngine:
    def __init__(self, policy) -> None:
        self.policy = policy
        self.events: list[dict] = []
        self.count = 0

    def _emit(self, ev: dict, t: float) -> None:
        assert ev.get("type") in EVENT_TYPES, ev
        self.events.append({**ev, "t_emit": round(t, 3)})

    def rep_done(self, row: dict, now: float) -> None:
        if row.get("counted", True):
            self.count += 1
            rep = {
                "type": "rep_counted",
                "count": self.count,
                "rep": row["rep"],
                "t_end": row["t_end"],
            }
            self._emit(rep, now)
        for cue in self.policy.on_rep(row, now=now):
            self._emit(cue, now)

    def end_set(self, now: float) -> None:
        self._emit({"type": "set_end", "count": self.count, **self.policy.on_set_end()}, now)
        self.count = 0

    def run_rows(self, rows: list[dict], *, lag: float = 0.2) -> StubEngine:
        """每一下在 t_end + lag 時結束（引擎偵測到一下完成的時間）。"""
        for r in rows:
            self.rep_done(r, now=r["t_end"] + lag)
        self.end_set(now=(rows[-1]["t_end"] if rows else 0.0) + 5.0)
        return self

    def run_frames(
        self,
        frames: list[tuple[float, dict]],
        *,
        exercise: str,
        view: str,
        view_conf: float,
        exercises_dir: Path = EXERCISES_DIR,
    ) -> StubEngine:
        """一幀一幀餵計次狀態機；完成一下就組每下資料、呼叫插槽。now＝偵測到的那一幀的時間。"""
        rules = load_exercise(exercise, exercises_dir)
        counter = RepCounter(rules)
        for t, feats in frames:
            value, side = counter_feature(feats, rules)
            ev = counter.update(t, value, side, feats)
            if ev is not None:
                row = build_rep_row(
                    ev, rules, exercise, view, view_conf, exercises_dir=exercises_dir
                )
                self.rep_done(row.to_dict(), now=t)
        self.end_set(now=frames[-1][0] if frames else 0.0)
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
