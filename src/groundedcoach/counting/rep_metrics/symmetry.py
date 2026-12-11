"""左右差：左右兩側計次角度的幅度差（度），只在正面視角算（D13）。

兩種做法，看另一側在這一下的視窗裡有沒有做到一下的深度（越過 enter 門檻）：
- 有（兩手一起做）：同一個視窗裡比兩側各自的幅度。
- 沒有（交替式：這個視窗裡只有一手在動）：回 too_few_reps，由 SetMetricsObserver 拿這一下的
  rom_deg 和另一側最近一下（正面、計入）的 rom_deg 比（other_side_of）。還沒有另一側的下 ⇒
  維持 too_few_reps。比的都是整下的幅度，不是同一時刻的角度（審查 r1 必修 2）。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    TOO_FEW_REPS,
    VIEW_NOT_FRONT,
    Metric,
    counter_key,
    passes_enter,
    turn_range,
    visible_series,
)

SIDES = ("left", "right")


def lr_diff(window, side, rules, plugin, view):
    if view != "front":
        return None, VIEW_NOT_FRONT
    series = {s: visible_series(window, counter_key(rules, s), rules) for s in SIDES}
    if any(pts is None for pts in series.values()):
        return None, LOW_CONFIDENCE
    if not all(passes_enter(pts, rules) for pts in series.values()):
        return None, TOO_FEW_REPS  # 交替式：另一側這一下沒做，交給 SetMetricsObserver 配對
    roms = [turn_range(series[s], rules, plugin) for s in SIDES]
    if roms[0] is None or roms[1] is None:
        return None, LOW_CONFIDENCE
    return abs(roms[0] - roms[1])


METRICS = [
    Metric(
        name="lr_diff_deg",
        unit="deg",
        description=(
            "Absolute difference between left and right range of motion (rom_deg) of the "
            "counter joint. Front view only. When both arms do the rep together, both sides of "
            "the same rep are compared; when they alternate, this rep is compared with the "
            "latest counted rep of the other side."
        ),
        compute=lr_diff,
        other_side_of="rom_deg",
    ),
]
