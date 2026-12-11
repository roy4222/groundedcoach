"""幅度：一下裡計次角度的最大減最小（度），以及和這組第一下比的百分比（D13）。"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import LOW_CONFIDENCE, Metric, counter_key, visible_series


def rom_deg(window, side, rules, plugin, view):
    pts = visible_series(window, counter_key(rules, side), rules)
    if pts is None:
        return None, LOW_CONFIDENCE
    vals = [v for _, v in pts]
    return max(vals) - min(vals)


METRICS = [
    Metric(
        name="rom_deg",
        unit="deg",
        description=(
            "Range of motion: max minus min of the counter joint angle in the rep window. The "
            "window starts where the angle crosses the counter exit threshold, so motion beyond "
            "that threshold is not included (same window as min_elbow and max_elbow). Use it "
            "to compare reps, not as the full range."
        ),
        compute=rom_deg,
    ),
    Metric(
        name="rom_pct_of_first",
        unit="pct_of_first_rep",
        description="rom_deg of this rep as a percentage of the first counted rep of the set.",
        relative_to="rom_deg",
    ),
]
