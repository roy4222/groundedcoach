"""計次狀態機（spec §6.2、form_standards §0.3）。

輸入的 value 已是平滑後的角度（平滑在 vision 層做），這裡不再平滑。
direction：down_then_up 角度先變小（彎起／蹲下）再變大；up_then_down 先變大（推起／抬起）再變小。
up_then_down 在入口把值和門檻一起取負號，之後的遲滯、最少幀數、時長、暫停都是同一套邏輯。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from groundedcoach.counting.rules import DIRECTIONS, ExerciseRules
from groundedcoach.errors import GCError

TOP, ATTEMPT, BOTTOM, PAUSED = "TOP", "ATTEMPT", "BOTTOM", "PAUSED"


@dataclass
class RepEvent:
    rep_index: int
    t_start: float
    t_end: float
    counted: bool
    reject_reason: str | None
    side: str
    window: list[tuple[float, dict]] = field(default_factory=list)  # 這一下每幀 (t, feats)


class RepCounter:
    """hysteresis：TOP→ATTEMPT(v<mid)→BOTTOM(v<enter)→TOP(v>exit) ⇒ 一下。

    single_threshold：只有一個門檻，刻意不防抖（讓 F5 能發生）。
    """

    def __init__(self, rules: ExerciseRules, mode: str = "hysteresis"):
        if mode not in ("hysteresis", "single_threshold"):
            raise GCError(f"unknown counter mode: {mode}")
        c = rules.counter
        direction = c.get("direction", "down_then_up")
        if direction not in DIRECTIONS:
            raise GCError(f"unknown counter direction: {direction!r} (use one of {DIRECTIONS})")
        self.rules = rules
        self.mode = mode
        self.direction = direction
        self._flip = direction == "up_then_down"  # 值和門檻一起取負號，狀態機不分方向
        sign = -1.0 if self._flip else 1.0
        self.enter = sign * float(c["enter_threshold"])
        self.exit = sign * float(c["exit_threshold"])
        self.mid = (self.enter + self.exit) / 2.0
        st = c.get("single_threshold")
        self.th = sign * float(st) if st is not None else self.mid
        self.min_frames = max(1, int(c["min_frames_in_state"]))
        self.min_rep_sec = float(c["min_rep_sec"])
        self.max_rep_sec = float(c["max_rep_sec"])
        self.max_invisible_ratio = float(c["max_invisible_ratio"])
        self.pause_sec = float(c["pause_sec"])
        self._state = TOP
        self._pending: str | None = None
        self._pending_n = 0
        self._none_since: float | None = None
        self._rep_index = 0
        # 這一下的幀：(t, feats, value, side)
        self._window: list[tuple[float, dict, float | None, str]] = []

    @property
    def state(self) -> str:
        return self._state

    def update(self, t_sec: float, value: float | None, side: str, feats: dict) -> RepEvent | None:
        if value is not None and self._flip:
            value = -value
        cur = (t_sec, feats, value, side)
        if value is None:  # None 幀不推進也不清除待切換的計數
            if self._state == PAUSED:
                return None
            self._window.append(cur)
            if self._none_since is None:
                self._none_since = t_sec
            if t_sec - self._none_since > self.pause_sec:
                ev = None
                if self._state in (ATTEMPT, BOTTOM):
                    ev = self._emit(t_sec, False, "paused")
                self._state = PAUSED
                self._window = []
                return ev
            return None
        self._none_since = None
        if self.mode == "single_threshold":
            return self._update_single(cur)
        return self._update_hysteresis(cur)

    # ---- single_threshold：沒有 ATTEMPT、沒有 min_frames、沒有時長檢查 ----
    def _update_single(self, cur) -> RepEvent | None:
        t, _, v, _ = cur
        if self._state in (TOP, PAUSED):
            if v > self.th:
                self._state = TOP
                self._window = [cur]
            elif self._state == TOP:
                self._state = BOTTOM
                self._window.append(cur)
            return None
        self._window.append(cur)  # BOTTOM
        if v > self.th:
            ev = self._emit(t, True, None)
            self._state = TOP
            self._window = [cur]
            return ev
        return None

    # ---- hysteresis ----
    def _update_hysteresis(self, cur) -> RepEvent | None:
        t, _, v, _ = cur
        s = self._state
        if s == TOP and v > self.exit:
            self._window = [cur]
            self._pending = None
            return None
        if s != PAUSED:
            self._window.append(cur)
        if s == TOP:
            target = ATTEMPT if v < self.mid else None
        elif s == ATTEMPT:
            target = BOTTOM if v < self.enter else (TOP if v > self.exit else None)
        else:  # BOTTOM／PAUSED
            target = TOP if v > self.exit else None
        if target is None:
            self._pending = None
            return None
        if target == self._pending:
            self._pending_n += 1
        else:
            self._pending, self._pending_n = target, 1
        if self._pending_n < self.min_frames:
            return None
        self._state, self._pending = target, None
        if target != TOP:
            return None
        if s == PAUSED:
            self._window = [cur]
            return None
        reason = "partial_range" if s == ATTEMPT else self._quality_reason(t)
        ev = self._emit(t, reason is None, reason)
        self._window = [cur]
        return ev

    def _quality_reason(self, t_end: float) -> str | None:
        n = len(self._window)
        n_none = sum(1 for w in self._window if w[2] is None)
        if n and n_none / n > self.max_invisible_ratio:
            return "low_confidence"
        dur = t_end - self._window[0][0]
        if dur < self.min_rep_sec:
            return "too_fast"
        if dur > self.max_rep_sec:
            return "too_slow"
        return None

    def _emit(self, t_end: float, counted: bool, reason: str | None) -> RepEvent:
        self._rep_index += 1
        sides = Counter(w[3] for w in self._window if w[2] is not None)
        side = sides.most_common(1)[0][0] if sides else "both"
        return RepEvent(
            rep_index=self._rep_index,
            t_start=self._window[0][0] if self._window else t_end,
            t_end=t_end,
            counted=counted,
            reject_reason=reason,
            side=side,
            window=[(w[0], w[1]) for w in self._window],
        )
