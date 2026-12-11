"""啞鈴側平舉外掛（介面見 `groundedcoach.exercises`；標準與出處見 docs/standards/lateral_raise.md）。

計次看「手肘比肩膀高多少」（`elbow_height_<側>`，軀幹長的倍數）：0＝手肘和肩膀一樣高，
手垂在身體兩側約 -0.6，手肘高過肩膀是正的。舉起時變大，所以 CONCENTRIC 是 "increasing"、
rules.json 的 counter.direction 是 up_then_down（先上後下）。

不用肩角（髖-肩-肘）計次：側面拍時手是往鏡頭方向舉，舉到肩膀高時 2D 的上臂縮成一點，
角度量不準；高度只看上下，正面、側面、斜側面量到的一樣。

規則用的每下特徵：

- `max_elbow_height`：這一下手肘最高比肩膀高多少（舉過肩）。
- `shrug_norm`：耳朵到肩膀的垂直距離（軀幹長的倍數），這一下開頭減掉這一下最小的
  （聳肩：肩膀往耳朵靠）。「這一下開頭」是手肘剛過 exit 門檻（約舉起 40 度）那一幀：
  計次引擎的 window 從那裡開始，手還垂著時就先聳起的那一段量不到。
- `trunk_swing_deg`：軀幹傾角的擺幅（借力），引擎算，這裡不算。
- `elbow_range_deg`：這一下 2D 肘角（肩-肘-腕）的最大減最小（手肘彎曲角度一直變）。
  只在正面拍判：手肘往前彎時前臂朝著鏡頭，側面拍時舉到頂上臂也朝著鏡頭，2D 角度都量不準。
"""

from __future__ import annotations

from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, range_of, series, vals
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
    f["neck_gap"] = (
        float((sh[1] - ear[1]) / tl) if sh is not None and ear is not None and tl else None
    )
    return f


def _shrug(window) -> float | None:
    """這一下第一幀（手肘剛過 exit 門檻）的耳肩距離，減掉這一下最小的耳肩距離。"""
    gaps = series(window, "neck_gap")
    if not gaps:
        return None
    return gaps[0][1] - min(v for _, v in gaps)


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    r: dict[str, Any] = {}
    r["max_elbow_height"] = max_of(vals(w, f"elbow_height_{s}"))
    r["min_elbow"] = min_of(vals(w, f"elbow_angle_{s}"))
    r["max_elbow"] = max_of(vals(w, f"elbow_angle_{s}"))
    r["elbow_range_deg"] = range_of(vals(w, f"elbow_angle_{s}"))
    r["shrug_norm"] = _shrug(w)
    r["shoulder_rise"] = r["shrug_norm"]  # rep row 期中欄：肩膀往上抬多少（軀幹長的倍數）
    return r
