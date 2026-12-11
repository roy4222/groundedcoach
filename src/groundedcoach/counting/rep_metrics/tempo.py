"""節奏：以計次角度的極值點把一下切成收縮、離心兩段，各段幾秒（D13）。

名稱刻意加 tempo_ 前綴：彎舉規則 eccentric_fast 用的 eccentric_sec 是「計次值從 < enter 回到
> exit」跨門檻的秒數，這裡是「以極值點切兩段」，兩個數字不一樣。
前段從計次視窗第一個看得到的幀算到極值點，後段從極值點算到角度回到前段起點的那個值
（split_at_turn）。計次視窗要等角度跨過 exit 門檻才開始，所以門檻外那一截兩段都不算在內。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    Metric,
    counter_key,
    split_at_turn,
    visible_series,
)


def _phases(window, side, rules, plugin):
    pts = visible_series(window, counter_key(rules, side), rules)
    return None if pts is None else split_at_turn(pts, rules, plugin)


def concentric_sec(window, side, rules, plugin, view):
    phases = _phases(window, side, rules, plugin)
    if phases is None:
        return None, LOW_CONFIDENCE
    seg = phases[0]
    return seg[-1][0] - seg[0][0]


def eccentric_sec(window, side, rules, plugin, view):
    phases = _phases(window, side, rules, plugin)
    if phases is None:
        return None, LOW_CONFIDENCE
    seg = phases[1]
    return seg[-1][0] - seg[0][0]


METRICS = [
    Metric(
        name="tempo_concentric_sec",
        unit="sec",
        description=(
            "Seconds of the lifting (concentric) phase of the rep. The rep is split at the "
            "turning point of the counter joint angle. Both phases are timed between that point "
            "and the angle at which the rep window starts (where the angle crosses the counter "
            "exit threshold), so motion beyond that threshold is not included. Use it to "
            "compare reps, not as the full duration."
        ),
        compute=concentric_sec,
    ),
    Metric(
        name="tempo_eccentric_sec",
        unit="sec",
        description=(
            "Seconds of the lowering (eccentric) phase of the rep. The rep is split at the "
            "turning point of the counter joint angle. Both phases are timed between that point "
            "and the angle at which the rep window starts (where the angle crosses the counter "
            "exit threshold), so motion beyond that threshold is not included. Use it to "
            "compare reps, not as the full duration."
        ),
        compute=eccentric_sec,
    ),
]
