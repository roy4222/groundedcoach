"""啞鈴側平舉外掛（介面見 `groundedcoach.exercises`；標準與出處見 docs/standards/lateral_raise.md）。

計次看「手肘比肩膀高多少」（`elbow_height_<側>`，軀幹長的倍數）：0＝手肘和肩膀一樣高，
手垂在身體兩側約 -0.6，手肘高過肩膀是正的。舉起時變大，所以 CONCENTRIC 是 "increasing"、
rules.json 的 counter.direction 是 up_then_down（先上後下）。

不用肩角（髖-肩-肘）計次：側面拍時手是往鏡頭方向舉，舉到肩膀高時 2D 的上臂縮成一點，
角度量不準；高度只看上下，正面、側面、斜側面量到的一樣。

規則用的每下特徵（「這一下」從手肘剛過 exit 門檻、約舉起 40 度開始：計次引擎的 window
從那裡開始，更早的幀外掛拿不到）：

- `max_elbow_height`：手肘最高比肩膀高多少（舉過肩）。兩手都看得到時取較高的那隻。
- `shoulder_rise`：肩膀相對頭和髖都往上抬了多少，用這一下開頭的軀幹長當單位（聳肩）。
  每幀取「耳肩距離縮短的量」和「軀幹變長的量」較小的那個，再取最大值：只低頭（耳朵往下）
  或只有髖點抖動，兩個量只有一個會變，不算聳肩。直接用 rep row 的期中欄位，
  Verifier 的 C5、C7 查得到。
- `trunk_swing_deg`：軀幹傾角的擺幅（借力），引擎算，這裡不算。
- `elbow_range_deg`：2D 肘角（肩-肘-腕）的最大減最小（手肘彎曲角度一直變）。兩手都看得到時
  取變化較大的那隻。只在正面拍判：手肘往前彎時前臂朝著鏡頭，側面拍時舉到頂上臂也朝著鏡頭，
  2D 角度都量不準。

「兩手都看得到」：計次那隻手一定看；另一隻要在這一下至少 1 - max_invisible_ratio 的幀看得到
才看（側面拍時遠側的手常被擋住，或位置是模型亂猜的）。
"""

from __future__ import annotations

from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "elbow", "wrist", "hip", "ear")
COUNTER_JOINTS = ("shoulder", "elbow")
CONCENTRIC = "increasing"  # 舉起時手肘高度變大


def frame_features(kp, px, h) -> dict[str, Any]:
    f: dict[str, Any] = {}
    tl = h.torso_norm
    for s in SIDES:
        ok = tl and h.visible([f"{s}_shoulder", f"{s}_elbow"])
        # 影像 y 往下變大：肩膀的 y 減手肘的 y＝手肘比肩膀高多少
        f[f"elbow_height_{s}"] = (
            float((px[KP[f"{s}_shoulder"], 1] - px[KP[f"{s}_elbow"], 1]) / tl) if ok else None
        )
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
    sh, ear = h.point("shoulder"), h.point("ear")
    # 耳肩距離（像素）；每下再除以這一下開頭的軀幹長，不用每幀的：聳肩時軀幹長也跟著變
    f["neck_gap_px"] = float(sh[1] - ear[1]) if sh is not None and ear is not None else None
    return f


BASELINE_FRAMES = 3  # 聳肩的基準要落在這一下的前幾幀；開頭看不到耳朵就不判


def _shoulder_rise(window) -> float | None:
    """肩膀相對頭和髖都往上抬了多少（這一下開頭的軀幹長的倍數）。"""
    both = [
        (i, f["neck_gap_px"], f["torso_len"])
        for i, (_, f) in enumerate(window)
        if f.get("neck_gap_px") is not None and f.get("torso_len")
    ]
    if not both or both[0][0] >= BASELINE_FRAMES:
        return None
    _, gap0, len0 = both[0]
    return max(min(gap0 - gap, tl - len0) for _, gap, tl in both) / len0


def _arms(window, key: str, side: str, rules: ExerciseRules) -> list[list[float]]:
    """要看的手各自的值：計次那隻，加上看得到的幀夠多的另一隻。"""
    need = 1.0 - float(rules.counter["max_invisible_ratio"])
    out = []
    for s in SIDES:
        xs = vals(window, f"{key}_{s}")
        if xs and (s == side or len(xs) >= need * len(window)):
            out.append(xs)
    return out


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    r: dict[str, Any] = {}
    heights = _arms(w, "elbow_height", s, rules)
    r["max_elbow_height"] = max(max(xs) for xs in heights) if heights else None
    angles = _arms(w, "elbow_angle", s, rules)
    r["elbow_range_deg"] = max(max(xs) - min(xs) for xs in angles) if angles else None
    r["min_elbow"] = min_of(vals(w, f"elbow_angle_{s}"))  # rep row 期中欄：計次那隻手
    r["max_elbow"] = max_of(vals(w, f"elbow_angle_{s}"))
    r["shoulder_rise"] = _shoulder_rise(w)
    return r
