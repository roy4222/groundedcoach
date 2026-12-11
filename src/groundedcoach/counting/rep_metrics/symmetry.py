"""左右差：同一下裡左右兩側計次角度的幅度差（度），只在正面視角算（D13）。

彎舉常是交替式，左右不同步，所以比的是兩側各自整下的幅度，不是同一時刻的角度。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    VIEW_NOT_FRONT,
    counter_key,
    visible_series,
)

NAME = "lr_diff_deg"
UNIT = "deg"
DESCRIPTION = (
    "Absolute difference between the left and right range of motion of the counter joint angle "
    "in the rep window. Front view only. Each side is measured over the whole rep, not at the "
    "same instant, because alternating reps are not in sync."
)


def compute(window, side, rules, plugin, view):
    if view != "front":
        return None, VIEW_NOT_FRONT
    roms = []
    for s in ("left", "right"):
        pts = visible_series(window, counter_key(rules, s), rules)
        if pts is None:
            return None, LOW_CONFIDENCE
        vals = [v for _, v in pts]
        roms.append(max(vals) - min(vals))
    return abs(roms[0] - roms[1])
