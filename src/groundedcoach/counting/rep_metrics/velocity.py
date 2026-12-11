"""速度：收縮段計次角度的峰值角速度（度每秒），以及和這組第一下比的百分比（D13）。

角度已在 vision 層平滑；這裡對相鄰兩個看得到的點做差分，先用 3 點中位數濾一次
（去掉單幀的跳點），再取峰值。速度的正負照外掛的 concentric：往收縮方向動是正的。
"""

from __future__ import annotations

from statistics import median

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    Metric,
    counter_key,
    split_at_turn,
    visible_series,
)

MEDIAN_KERNEL = 3
MIN_VELOCITY_POINTS = 2


def median_filter(xs: list[float], k: int = MEDIAN_KERNEL) -> list[float]:
    """k 點中位數濾波；頭尾用邊上的值補（不補 0，避免把峰值拉低）。"""
    h = k // 2
    padded = [xs[0]] * h + list(xs) + [xs[-1]] * h
    return [median(padded[i : i + k]) for i in range(len(xs))]


def peak_velocity(window, side, rules, plugin, view):
    pts = visible_series(window, counter_key(rules, side), rules)
    phases = None if pts is None else split_at_turn(pts, rules, plugin)
    if phases is None:
        return None, LOW_CONFIDENCE
    seg = phases[0]
    sign = -1.0 if plugin.concentric == "decreasing" else 1.0
    vel = [
        sign * (b[1] - a[1]) / (b[0] - a[0])
        for a, b in zip(seg, seg[1:], strict=False)
        if b[0] > a[0]
    ]
    if len(vel) < MIN_VELOCITY_POINTS:
        return None, LOW_CONFIDENCE
    return max(median_filter(vel))


METRICS = [
    Metric(
        name="peak_velocity_deg_s",
        unit="deg_per_sec",
        description=(
            "Peak angular speed of the counter joint during the lifting (concentric) phase. "
            "Frame-to-frame differences of the smoothed angle, median-filtered over 3 points "
            "before taking the peak."
        ),
        compute=peak_velocity,
    ),
    Metric(
        name="peak_velocity_pct_of_first",
        unit="pct_of_first_rep",
        description=(
            "peak_velocity_deg_s of this rep as a percentage of the first counted rep of the "
            "set that has a peak_velocity_deg_s value."
        ),
        relative_to="peak_velocity_deg_s",
    ),
]
