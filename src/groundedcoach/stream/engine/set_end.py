"""一組什麼時候算結束（D14a）。

三種觸發，名字就是 C1f set_end 的 reason（期中狀態機的 PAUSED 只在人不見時觸發，站著不動不會，
所以另外判斷）：
  idle     已經有至少一下，之後 GC_LIVE_SET_END_SEC 秒沒有新的一下
  end_set  手機送 {"type": "end_set"}
  closed   場次結束時收尾（總機取消引擎：手機按停止、閒置被關、被新場次取代…）
結束時算進去的下數不到 GC_LIVE_MIN_REPS ⇒ 不存檔，送 set_discarded（原因見 discard_reason）。
時間一律用影格收到的時間（t_recv）；沒有新的影格時用同一個時鐘（time.monotonic）的現在時間。
"""

from __future__ import annotations

from groundedcoach.errors import GCError

END_IDLE = "idle"
END_CONTROL = "end_set"
END_CLOSED = "closed"

DISCARD_NO_REPS = "no_reps"
DISCARD_TOO_FEW = "too_few_reps"


class SetEndTimer:
    """最後一下之後的計時；還沒有任何一下時不會到期。"""

    def __init__(self, set_end_sec: float):
        if not set_end_sec > 0:
            raise GCError(f"set_end_sec must be > 0, got {set_end_sec!r}")
        self.set_end_sec = float(set_end_sec)
        self.last_rep_t: float | None = None

    def on_rep(self, t: float) -> None:
        self.last_rep_t = t

    def remaining(self, now: float) -> float | None:
        """還要幾秒到期；還沒有一下 ⇒ None。"""
        if self.last_rep_t is None:
            return None
        return self.last_rep_t + self.set_end_sec - now

    def due(self, now: float) -> bool:
        left = self.remaining(now)
        return left is not None and left <= 0


def discard_reason(counted: int, min_reps: int) -> str | None:
    """一組結束時要不要丟掉：None ⇒ 存；否則回原因。"""
    if counted <= 0:
        return DISCARD_NO_REPS
    if counted < min_reps:
        return DISCARD_TOO_FEW
    return None
