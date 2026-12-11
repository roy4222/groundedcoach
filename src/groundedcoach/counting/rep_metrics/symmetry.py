"""左右差：左右兩側計次角度的差（度），只在正面視角算（D13）。

先判斷這一下是「兩手一起做」還是「交替式」，判斷沿用計次狀態機自己的「開始一下」條件，不另訂門檻：

1. 主側＝這一下的 side（left／right）；side 是 both 時取極值比較極端的那一側。
2. 主側的極值點時間 t*（turn_point，和節奏、幅度同一個點）；切不出來 ⇒ low_confidence。
3. 另一側取時間離 t* 最近的 k 個看得到的點，k＝規則檔的 min_frames_in_state，算中位數 m。
   用中位數，單幀雜訊不會改變結果；只看 t* 附近，交替式手有重疊時，視窗尾端另一手已經開始做也不會誤判。
4. 線是 mid＝(enter＋exit)／2，也就是 RepCounter 從 TOP 進 ATTEMPT 的那條線（彎舉 110°）。
   down_then_up 時 m < mid 算一起做，up_then_down 反過來（m > mid）；其他算交替式。
5. 一起做：比兩側極值點的角度。門檻以上那段不在視窗裡，兩側能用同一個基準比的就是極值點
   （審查 r2）。另一側的極值點在視窗頭或尾 ⇒ low_confidence。
6. 交替式：回 too_few_reps，由 fill_from_history（逐幀核心組 rep row 時）拿這一下的 rom_deg 和另一側最近一下（正面、計入）
   的 rom_deg 比（other_side_of）。還沒有另一側的下 ⇒ 維持 too_few_reps（PM 同意沿用這個代碼）。
7. 主側或另一側看不到 ⇒ low_confidence。另一側看不到時刻意不猜：分不出是一起做還是交替式。

已知的邊界：
- 兩手一起做，但另一手只做到 mid 以上（例：彎舉只彎到 130°）：算成交替式，交給 observer 配對。
  狀態機自己也不會把這種當成一次嘗試，所以說得通。同步時另一手沒有自己的一下，會維持 too_few_reps。
- 另一手晚很多幀，到 t* 時還在 mid 以上：也算成交替式。
"""

from __future__ import annotations

from statistics import median

from groundedcoach.counting.rep_metrics import (
    LOW_CONFIDENCE,
    TOO_FEW_REPS,
    VIEW_NOT_FRONT,
    Metric,
    counter_key,
    turn_point,
    visible_series,
)

SIDES = ("left", "right")
OTHER = {"left": "right", "right": "left"}


def _down_up(rules) -> bool:
    return rules.counter.get("direction", "down_then_up") != "up_then_down"


def _main_side(series: dict, side: str, rules) -> str | None:
    if side in SIDES:
        return side
    seen = [s for s in SIDES if series[s] is not None]
    if not seen:
        return None
    ext = {s: [v for _, v in series[s]] for s in seen}
    if _down_up(rules):
        return min(seen, key=lambda s: min(ext[s]))
    return max(seen, key=lambda s: max(ext[s]))


def other_is_doing(pts: list[tuple[float, float]], t_star: float, rules) -> bool:
    """另一側在主側極值點附近有沒有越過計次的「開始一下」線（enter 與 exit 的中點）。"""
    c = rules.counter
    mid = (float(c["enter_threshold"]) + float(c["exit_threshold"])) / 2
    k = max(1, int(c["min_frames_in_state"]))
    near = sorted(pts, key=lambda p: abs(p[0] - t_star))[:k]
    m = median(v for _, v in near)
    return m < mid if _down_up(rules) else m > mid


def lr_diff(window, side, rules, plugin, view):
    if view != "front":
        return None, VIEW_NOT_FRONT
    series = {s: visible_series(window, counter_key(rules, s), rules) for s in SIDES}
    main = _main_side(series, side, rules)
    if main is None or series[main] is None:
        return None, LOW_CONFIDENCE
    turn = turn_point(series[main], rules)
    other_pts = series[OTHER[main]]
    if turn is None or other_pts is None:
        return None, LOW_CONFIDENCE
    if not other_is_doing(other_pts, turn[0], rules):
        return None, TOO_FEW_REPS  # 交替式：交給 fill_from_history 和另一側最近一下配對
    other_turn = turn_point(other_pts, rules)
    if other_turn is None:
        return None, LOW_CONFIDENCE
    return abs(turn[1] - other_turn[1])


METRICS = [
    Metric(
        name="lr_diff_deg",
        unit="deg",
        description=(
            "Left-right difference of the counter joint angle, in degrees. Front view only. "
            "If at this rep's turning point the other arm is past the counter's start line "
            "(midway between the enter and exit thresholds), both arms did the rep together "
            "and their turning-point angles are compared. Otherwise the reps alternate, and "
            "this rep's rom_deg is compared with the latest counted rep of the other side."
        ),
        compute=lr_diff,
        other_side_of="rom_deg",
    ),
]
