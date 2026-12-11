"""啞鈴划船外掛（介面見 `groundedcoach.exercises`；規則與出處見 docs/standards/bent_over_row.md）。

計次看肘角（肩-肘-腕）：手臂垂下約 170 度，拉到頂約 70–100 度，先變小再變大（down_then_up）。
`side_policy` 用 `min`（和彎舉一樣）：撐著或垂著的那隻手是直的，兩側看得到時取彎的那隻＝拉的手；
不用 `best`：拉的手在動、會被身體擋，信心常比不動的那隻低，會讀到直的手而數不到。

軀幹只量肩-髖連線，看不到脊椎彎不彎（不判，列在 `unobservable`）。
「背的上方」：俯身時背朝上，所以取軀幹線兩側中、影像上比較高的那一側，面向左或右都一樣。
"""

from __future__ import annotations

import math
import statistics
from typing import Any

import numpy as np

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "elbow", "wrist", "hip", "ear")
COUNTER_JOINTS = ("shoulder", "elbow", "wrist")
CONCENTRIC = "decreasing"  # 拉起時肘角變小
# 計次界線（D2d）：整組都彎著腰，肩膀位置跟著軀幹晃；Mendeley 真影片（MoveNet）實測誤殺 4 下，不把關
SET_BOUNDARY = None

# 軀幹比這更直（對垂直不到 20 度）時，分不出背在哪一側：elbow_lift 給 None
MIN_TILT_FOR_LIFT_DEG = 20.0
# 聳肩的基準：這一下開頭幾幀（手臂還垂著）的耳-肩距離中位數；這幾幀都看不到耳朵 ⇒ 不判
SHRUG_BASELINE_FRAMES = 3


def _torso_axis(px, side: str) -> tuple[np.ndarray, float] | None:
    """髖→肩的單位向量與長度（像素）；兩點重疊 ⇒ None。"""
    v = px[KP[f"{side}_shoulder"]] - px[KP[f"{side}_hip"]]
    n = float(math.hypot(float(v[0]), float(v[1])))
    if n < 1e-6:
        return None
    return v / n, n


def elbow_lift(px, side: str) -> float | None:
    """手肘高出軀幹線（肩-髖連線）多少，以這側軀幹長為單位：正＝在背的那一側，負＝在胸的那一側。

    軀幹太直時上下分不清 ⇒ None（那種情況由 torso_upright 規則處理）。
    """
    axis = _torso_axis(px, side)
    if axis is None:
        return None
    u, n = axis
    if abs(float(u[0])) < math.sin(math.radians(MIN_TILT_FOR_LIFT_DEG)):
        return None
    normal = np.array([u[1], -u[0]])
    if normal[1] > 0:  # 影像 y 向下：取朝上的那個法向量
        normal = -normal
    return float(np.dot(px[KP[f"{side}_elbow"]] - px[KP[f"{side}_shoulder"]], normal) / n)


def ear_gap(px, side: str) -> float | None:
    """耳朵沿軀幹方向（髖→肩）超出肩膀多少，以這側軀幹長為單位。聳肩時肩膀往耳朵靠，這個值變小。

    只取沿軀幹的分量：拉到頂時肩膀往背的方向收（和軀幹垂直），不算聳肩。
    """
    axis = _torso_axis(px, side)
    if axis is None:
        return None
    u, n = axis
    return float(np.dot(px[KP[f"{side}_ear"]] - px[KP[f"{side}_shoulder"]], u) / n)


def frame_features(kp, px, h) -> dict[str, float | None]:
    f: dict[str, float | None] = {}
    for s in SIDES:
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
    for s in SIDES:
        ok = h.visible([f"{s}_shoulder", f"{s}_elbow", f"{s}_hip"])
        f[f"elbow_lift_{s}"] = elbow_lift(px, s) if ok else None
    for s in SIDES:
        ok = h.visible([f"{s}_ear", f"{s}_shoulder", f"{s}_hip"])
        f[f"ear_gap_{s}"] = ear_gap(px, s) if ok else None
    return f


def _shrug(window, side: str) -> float | None:
    """這一下耳-肩距離比開頭少了多少（軀幹長為單位）。

    開頭＝依時間的前 SHRUG_BASELINE_FRAMES 幀裡看得到的值取中位數。不往後找：
    開頭看不到耳朵時，往後找到的可能已經是聳起來的位置，會把聳肩算成 0。
    """
    key = f"ear_gap_{side}"
    head = vals(window[:SHRUG_BASELINE_FRAMES], key)
    gaps = vals(window, key)
    if not head:
        return None
    return statistics.median(head) - min(gaps)


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    tilts = vals(w, "trunk_tilt")
    return {
        "min_elbow": min_of(vals(w, f"elbow_angle_{s}")),  # rep row 的期中欄位
        "max_elbow": max_of(vals(w, f"elbow_angle_{s}")),
        "trunk_tilt_median": statistics.median(tilts) if tilts else None,
        "max_elbow_lift": max_of(vals(w, f"elbow_lift_{s}")),
        "shrug_norm": _shrug(w, s),
    }
