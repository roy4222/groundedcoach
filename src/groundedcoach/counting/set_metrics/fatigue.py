"""每組：速度衰退（最快那一下到最後一下，峰值速度掉幾 %）與平均每下秒數（D13）。

只用計入（counted）的那幾下。這裡只量不判：衰退多少該休息是 D5a3 的事。

速度衰退的基準是這組最快的那一下，不是第一下：
- 合約範例的 metrics_meta 就這樣寫（contracts/fixtures/session/bicep_curl.json，
  「Drop in peak speed from the fastest rep to the last rep」）；ROY-671 的格式照合約 C1 步驟 1。
- 速度本位訓練（VBT）的常見算法也是「最快一下 → 最後一下」，例如 Pareja-Blanco 等 2019
  （Sports 7(3):59，PMC6473797）的「percent loss in MPV from the fastest to the slowest repetition」。
- 第一下常常不是最快（起手慢、暖身）。用第一下當基準時，後面只要有一下比第一下快就會變負的
  （PM 第 3 輪：/stream 那組第一下 316、最後一下 1017 度每秒，算出 -221.6%）。
用最快那一下當基準，最快 ≥ 最後，結果自然在 0–100% 之間，不用另外夾。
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
    if len(vs) < MIN_REPS:
        return None, LOW_CONFIDENCE
    fastest, last = max(vs), vs[-1]
    # 收縮段的峰值速度不是正的＝沒看到往收縮方向動，這一下的速度量不準
    if fastest <= 0 or last < 0:
        return None, LOW_CONFIDENCE
    return (fastest - last) / fastest * 100.0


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
            "Velocity loss over the set: drop in peak_velocity_deg_s from the fastest rep to "
            "the last rep, (fastest - last) / fastest * 100, using counted reps with a visible "
            "velocity. Between 0 and 100. Needs at least 3 counted reps."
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
