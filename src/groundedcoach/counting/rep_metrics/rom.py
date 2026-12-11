"""幅度：一下裡計次角度的最大減最小（度），以及和這組第一下比的百分比（D13）。

範圍和節奏同一段（turn_range）：從視窗起點到極值點、再回到起點那個角度。計次確認多收的幾幀不算，
所以幅度不會隨下放速度變（審查 r1 必修 1）。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    Metric,
    counter_key,
    turn_range,
    visible_series,
)


def rom_deg(window, side, rules, plugin, view):
    pts = visible_series(window, counter_key(rules, side), rules)
    rom = None if pts is None else turn_range(pts, rules, plugin)
    return (None, LOW_CONFIDENCE) if rom is None else rom


METRICS = [
    Metric(
        name="rom_deg",
        unit="deg",
        description=(
            "Range of motion: max minus min of the counter joint angle over the same span as "
            "the tempo phases, from where the rep window starts (where the angle crosses the "
            "counter exit threshold) to the turning point and back to that angle. Motion beyond "
            "the threshold is not included. Use it to compare reps, not as the full range."
        ),
        compute=rom_deg,
    ),
    Metric(
        name="rom_pct_of_first",
        unit="pct_of_first_rep",
        description=(
            "rom_deg of this rep as a percentage of the first counted rep of the set that has "
            "a rom_deg value."
        ),
        relative_to="rom_deg",
    ),
]
