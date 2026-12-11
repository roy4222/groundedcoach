"""左右差：左右兩側計次角度的差（度），只在正面視角算（D13）。

看另一側在這一下的視窗裡有沒有離開休息區（越過 exit 門檻，down_then_up 是低於、up_then_down 是高於）：
- 有（兩手一起做）：同一個視窗裡比兩側極值點的角度。門檻以上那段不在視窗裡，兩側能用同一個基準比的
  就是極值點；各自從視窗第一幀量幅度的話，兩手差幾幀就會量出左右差（審查 r2 必修）。
- 沒有（交替式：這個視窗裡只有一手在動，另一手垂在休息區）：回 too_few_reps，由 SetMetricsObserver
  拿這一下的 rom_deg 和另一側最近一下（正面、計入）的 rom_deg 比（other_side_of）。還沒有另一側的下 ⇒
  維持 too_few_reps（PM 同意沿用這個代碼）。
比的都是整下的動作，不是同一時刻的角度。
"""

from __future__ import annotations

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    TOO_FEW_REPS,
    VIEW_NOT_FRONT,
    Metric,
    counter_key,
    split_at_turn,
    visible_series,
)

SIDES = ("left", "right")


def _down_up(rules) -> bool:
    return rules.counter.get("direction", "down_then_up") != "up_then_down"


def left_rest(pts: list[tuple[float, float]], rules) -> bool:
    """這一側在視窗裡有沒有離開休息區：角度越過 exit 門檻。交替式時垂著的那手不會。"""
    exit_ = float(rules.counter["exit_threshold"])
    vals = [v for _, v in pts]
    return min(vals) < exit_ if _down_up(rules) else max(vals) > exit_


def turn_angle(pts: list[tuple[float, float]], rules, plugin) -> float | None:
    """極值點的角度（down_then_up 取最小、up_then_down 取最大）；切不出兩段 ⇒ None。"""
    if split_at_turn(pts, rules, plugin) is None:
        return None
    vals = [v for _, v in pts]
    return min(vals) if _down_up(rules) else max(vals)


def lr_diff(window, side, rules, plugin, view):
    if view != "front":
        return None, VIEW_NOT_FRONT
    series = {s: visible_series(window, counter_key(rules, s), rules) for s in SIDES}
    if any(pts is None for pts in series.values()):
        return None, LOW_CONFIDENCE
    if not all(left_rest(pts, rules) for pts in series.values()):
        return None, TOO_FEW_REPS  # 交替式：另一手這一下沒做，交給 SetMetricsObserver 配對
    turns = [turn_angle(series[s], rules, plugin) for s in SIDES]
    if turns[0] is None or turns[1] is None:
        return None, LOW_CONFIDENCE
    return abs(turns[0] - turns[1])


METRICS = [
    Metric(
        name="lr_diff_deg",
        unit="deg",
        description=(
            "Left-right difference of the counter joint angle, in degrees. Front view only. "
            "When both arms do the rep together (both leave the rest zone past the counter exit "
            "threshold), the turning-point angles of the two sides in the same rep window are "
            "compared. When they alternate, this rep's rom_deg is compared with the latest "
            "counted rep of the other side."
        ),
        compute=lr_diff,
        other_side_of="rom_deg",
    ),
]
