"""每組：速度衰退（首尾兩下峰值速度差幾 %）與平均每下秒數（D13）。

只用計入（counted）的那幾下。這裡只量不判：衰退多少該休息是 D5a3 的事。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import LOW_CONFIDENCE, TOO_FEW_REPS, Metric

MIN_REPS = 3


def _counted(rows):
    return [r for r in rows if r.get("counted")]


def velocity_loss(rows, rules):
    counted = _counted(rows)
    if len(counted) < MIN_REPS:
        return None, TOO_FEW_REPS
    vs = [(r.get("metrics") or {}).get("peak_velocity_deg_s") for r in counted]
    vs = [v for v in vs if v is not None]
    if len(vs) < MIN_REPS or vs[0] <= 0:
        return None, LOW_CONFIDENCE
    return (vs[0] - vs[-1]) / vs[0] * 100.0


def mean_rep_sec(rows, rules):
    counted = _counted(rows)
    if not counted:
        if any(r.get("reject_reason") == "low_confidence" for r in rows):
            return None, LOW_CONFIDENCE
        return None, TOO_FEW_REPS
    return sum(r["t_end"] - r["t_start"] for r in counted) / len(counted)


METRICS = [
    Metric(
        name="velocity_loss_pct",
        unit="pct",
        description=(
            "Velocity loss over the set: (first - last) / first * 100 of peak_velocity_deg_s, "
            "using counted reps with a visible velocity. Needs at least 3 counted reps."
        ),
        compute=velocity_loss,
    ),
    Metric(
        name="mean_rep_sec",
        unit="sec",
        description="Mean duration (t_end - t_start) of the counted reps.",
        compute=mean_rep_sec,
    ),
]
