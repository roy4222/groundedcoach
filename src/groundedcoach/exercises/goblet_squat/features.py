"""高腳杯深蹲外掛（介面見 `groundedcoach.exercises`；規則與出處見 docs/standards/goblet_squat.md）。

計次和徒手深蹲一樣看膝角（髖-膝-踝）。深度改看大腿：出處講的是「大腿約與地面平行」（NASM）、
「髖低於膝」（ACE），不是膝角。膝角會跟著小腿前傾變：抱啞鈴時膝蓋往前多，大腿還高於平行，
膝角就已經很小。大腿角在側拍、斜拍都一樣：平行時是 0 度，不受身體轉向影響。

髖先抬（`_rise_ratio`）的算法和 squat/features.py 相同，各放一份：改一邊不會動到另一邊。
"""

from __future__ import annotations

import math
from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import min_of, series, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "hip", "knee", "ankle")
COUNTER_JOINTS = ("hip", "knee", "ankle")
CONCENTRIC = "increasing"  # 起身時膝角變大
# 計次界線（D2d）：和深蹲一樣，每一下肩膀本來就會大幅上下，分不出彎腰拿放，不把關
SET_BOUNDARY = None


def thigh_angle_deg(px, side: str) -> float | None:
    """大腿（髖→膝）高於水平幾度：站直約 90、平行 0、髖低於膝是負的。兩點重疊 ⇒ None。

    影像 y 向下，所以膝比髖低時 dy > 0。水平分量取絕對值，面向左或右都一樣。
    """
    hip, knee = px[KP[f"{side}_hip"]], px[KP[f"{side}_knee"]]
    dx, dy = abs(float(knee[0] - hip[0])), float(knee[1] - hip[1])
    if math.hypot(dx, dy) < 1e-6:
        return None
    return math.degrees(math.atan2(dy, dx))


def frame_features(kp, px, h) -> dict[str, float | None]:
    f: dict[str, float | None] = {}
    for s in SIDES:
        f[f"knee_angle_{s}"] = h.angle(f"{s}_hip", f"{s}_knee", f"{s}_ankle")
    for s in SIDES:
        f[f"thigh_angle_{s}"] = (
            thigh_angle_deg(px, s) if h.visible([f"{s}_hip", f"{s}_knee"]) else None
        )
    hp = h.point("hip")
    sh = h.point("shoulder")
    tl = h.torso_norm
    f["hip_y_norm"] = float(hp[1] / tl) if hp is not None and tl else None
    f["shoulder_y_norm"] = float(sh[1] / tl) if sh is not None and tl else None
    return f


def _rise_ratio(window, bottom_t: float | None) -> list[tuple[float, float]]:
    """上升段（最低點之後）每幀 髖上升速度／肩上升速度。y 向下，上升＝y 變小。"""
    hip = dict(series(window, "hip_y_norm"))
    sh = dict(series(window, "shoulder_y_norm"))
    ts = [t for t, _ in window if t in hip and t in sh and (bottom_t is None or t >= bottom_t)]
    out = []
    for t0, t1 in zip(ts, ts[1:], strict=False):
        dt = t1 - t0
        if dt <= 0:
            continue
        v_hip = (hip[t0] - hip[t1]) / dt
        v_sh = (sh[t0] - sh[t1]) / dt
        if v_hip <= 0:
            out.append((t1, 0.0))
        elif v_sh <= 1e-9:
            out.append((t1, float("inf")))
        else:
            out.append((t1, v_hip / v_sh))
    return out


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    knee = f"knee_angle_{s}"
    r: dict[str, Any] = {"min_knee": min_of(vals(w, knee))}  # rep row 的期中欄位
    r["min_thigh_angle"] = min_of(vals(w, f"thigh_angle_{s}"))
    bottom_t = next((t for t, f in w if f.get(knee) is not None and f[knee] == r["min_knee"]), None)
    r["hip_shoulder_rise_ratio"] = _rise_ratio(w, bottom_t)
    return r
