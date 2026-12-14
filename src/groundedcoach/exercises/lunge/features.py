"""弓箭步外掛（介面見 `groundedcoach.exercises`；規則與出處見 docs/standards/lunge.md）。

原地弓箭步：前後腳站定、上下蹲起，側拍。計次和深蹲一樣看膝角（髖-膝-踝），`deepest` 取兩膝裡比較彎的那個：
站起來約 160–180 度，蹲到底兩膝都約 90 度。站起來時膝角變大，所以 CONCENTRIC 是 "increasing"。

前腿每一幀用幾何判斷，不看左右標籤（MoveNet 會把左右認反）：小腿對垂直的角度比較小（比較直）的那條是前腿。
蹲下時後腿小腿往後倒、接近水平，前腿小腿接近直立，兩者差很多；站起來時兩條小腿都斜，分不太出來，
但那時大腿角很大，不影響「這一下最低」的值。任一條腿的髖、膝、踝有一點看不到，就分不出前後腿，
前腿的特徵給 None，規則判成看不到（low_confidence）。

- `front_thigh_angle`：前腿大腿（髖→膝）高於水平幾度，算法同 goblet_squat/features.py 的 `thigh_angle_deg`
  （各放一份：改一邊不會動到另一邊）。平行是 0，站直約 90。
- `front_shin_tilt`：前腿小腿（膝→踝）對垂直的角度，用 `counting.geometry.shin_tilt_deg`。COCO 17 點沒有腳尖，
  所以「膝蓋超過腳尖」改看小腿前傾多少。
- 這一下的「最低點」＝前腿大腿角最小的那一幀；`front_shin_tilt_deg` 取那一幀的前腿小腿傾角。
"""

from __future__ import annotations

import math
from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.geometry import shin_tilt_deg
from groundedcoach.counting.rep_table import min_of, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "hip", "knee", "ankle")
COUNTER_JOINTS = ("hip", "knee", "ankle")
CONCENTRIC = "increasing"  # 站起來時膝角變大
# 計次界線（D2d）：和深蹲一樣，每一下肩膀本來就會大幅上下，分不出彎腰拿放，不把關
SET_BOUNDARY = None

LEG = ("hip", "knee", "ankle")


def thigh_angle_deg(px, side: str) -> float | None:
    """大腿（髖→膝）高於水平幾度：站直約 90、平行 0、髖低於膝是負的。兩點重疊 ⇒ None。

    影像 y 向下，所以膝比髖低時 dy > 0。水平分量取絕對值，面向左或右都一樣。
    """
    hip, knee = px[KP[f"{side}_hip"]], px[KP[f"{side}_knee"]]
    dx, dy = abs(float(knee[0] - hip[0])), float(knee[1] - hip[1])
    if math.hypot(dx, dy) < 1e-6:
        return None
    return math.degrees(math.atan2(dy, dx))


def _finite(x: float | None) -> float | None:
    return x if x is not None and math.isfinite(x) else None


def front_leg(f: dict[str, float | None]) -> str | None:
    """這一幀哪個標籤是前腿：小腿對垂直的角度比較小的那條。任一條腿看不全（沒有小腿傾角）⇒ None。"""
    tilt = {s: f.get(f"shin_tilt_{s}") for s in SIDES}
    seen = {s: v for s, v in tilt.items() if v is not None}
    if len(seen) < len(SIDES):
        return None
    return min(seen, key=seen.__getitem__)


def frame_features(kp, px, h) -> dict[str, float | None]:
    f: dict[str, float | None] = {}
    for s in SIDES:
        f[f"knee_angle_{s}"] = h.angle(f"{s}_hip", f"{s}_knee", f"{s}_ankle")
    for s in SIDES:
        whole_leg = h.visible([f"{s}_{j}" for j in LEG])
        f[f"thigh_angle_{s}"] = thigh_angle_deg(px, s) if whole_leg else None
        f[f"shin_tilt_{s}"] = _finite(shin_tilt_deg(px, s)) if whole_leg else None
    front = front_leg(f)
    f["front_thigh_angle"] = f[f"thigh_angle_{front}"] if front else None
    f["front_shin_tilt"] = f[f"shin_tilt_{front}"] if front else None
    return f


def _lowest(window) -> dict[str, Any] | None:
    """這一下前腿大腿角最小的那一幀（最低點）；整下都分不出前後腿 ⇒ None。"""
    best = None
    for _, f in window:
        v = f.get("front_thigh_angle")
        if v is not None and f.get("front_shin_tilt") is not None:
            if best is None or v < best["front_thigh_angle"]:
                best = f
    return best


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    bottom = _lowest(w)
    return {
        "min_knee": min_of(vals(w, f"knee_angle_{s}")),  # rep row 的期中欄位
        "min_front_thigh_angle": bottom["front_thigh_angle"] if bottom else None,
        "front_shin_tilt_deg": bottom["front_shin_tilt"] if bottom else None,
    }
