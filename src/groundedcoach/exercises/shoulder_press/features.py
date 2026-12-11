"""站姿啞鈴肩推外掛（介面見 `groundedcoach.exercises`；標準與出處見 docs/standards/shoulder_press.md）。

計次角度是肘角（肩-肘-腕）：推起時變大，所以 CONCENTRIC 是 "increasing"、
rules.json 的 counter.direction 是 up_then_down（先上後下）。

規則用的每下特徵：

- `max_elbow`：這一下肘角最大值（沒推到頂）。只在正面拍準：側面拍時手臂在身體兩側，
  2D 肘角在手肘高過肩膀後就接近 180 度，彎著手也一樣。
- `wrist_level_diff`：每幀左右手腕高度差（軀幹長的倍數）的時間序列（左右不對稱）。
- `lean_back_max_deg`：肩-髖連線往後仰的最大角度，往前傾是負的（身體後仰）。
- `drift_forward_deg`：推到頂那段（手腕離最高點 0.1 個軀幹長以內），肩→腕連線往前
  偏離垂直的角度中位數（啞鈴前飄）。

後兩個要知道人面向畫面哪一邊：看鼻子在耳朵中點的哪一側（不用肩膀：身體後仰時頭跟著往後，
鼻子和肩膀的水平距離會變小）。正面拍時鼻子幾乎在兩耳中點正前方，分不出前後，這兩個就是
None（規則也只在側面、斜側面判）。
"""

from __future__ import annotations

import math
from statistics import median
from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, series, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "elbow", "wrist", "hip")
COUNTER_JOINTS = ("shoulder", "elbow", "wrist")
CONCENTRIC = "increasing"  # 推起時肘角變大

# 鼻子離兩耳中點的水平距離（軀幹長的倍數）中位數小於這個 ⇒ 分不出面向（正面拍）
FACING_MIN = 0.08
TOP_BAND = 0.1  # 手腕高度離這一下最高點不到這麼多（軀幹長的倍數）＝推到頂那段


def _lean_deg(top, bottom) -> float:
    """bottom→top 偏離「正上方」的有號角度（度）；top 在 bottom 的右邊（影像 +x）為正。"""
    return math.degrees(math.atan2(float(top[0] - bottom[0]), float(bottom[1] - top[1])))


def _trunk(px, h):
    """肩、髖用同一組側邊：四點都看得到用兩側中點，否則用肩、髖都看得到的那一側（同引擎的
    trunk_tilt）。只看得到一側的髖卻拿兩側肩中點比，斜側面會多出十度上下的假傾斜。"""
    if h.visible(["left_shoulder", "right_shoulder", "left_hip", "right_hip"]):
        return h.point("shoulder"), h.point("hip")
    for s in SIDES:
        if h.visible([f"{s}_shoulder", f"{s}_hip"]):
            return px[KP[f"{s}_shoulder"]], px[KP[f"{s}_hip"]]
    return None, None


def frame_features(kp, px, h) -> dict[str, Any]:
    f: dict[str, Any] = {}
    tl = h.torso_norm
    for s in SIDES:
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
        ok = h.visible([f"{s}_shoulder", f"{s}_wrist"])
        sh_s, wr_s = px[KP[f"{s}_shoulder"]], px[KP[f"{s}_wrist"]]
        f[f"arm_lean_{s}"] = _lean_deg(wr_s, sh_s) if ok else None
        f[f"wrist_rise_{s}"] = float((sh_s[1] - wr_s[1]) / tl) if ok and tl else None
    f["wrist_level_diff"] = (
        float(abs(px[KP["left_wrist"], 1] - px[KP["right_wrist"], 1]) / tl)
        if tl and h.visible(["left_wrist", "right_wrist"])
        else None
    )
    sh, hp = _trunk(px, h)
    f["trunk_lean"] = _lean_deg(sh, hp) if sh is not None and hp is not None else None
    ear = h.point("ear")
    f["nose_dx"] = (
        float((px[KP["nose"], 0] - ear[0]) / tl)
        if ear is not None and tl and h.visible(["nose"])
        else None
    )
    return f


def _facing(window) -> int | None:
    """這一下人面向畫面右邊 +1、左邊 -1；鼻子看不到或太靠近兩耳中點（正面拍）⇒ None。"""
    xs = vals(window, "nose_dx")
    if not xs:
        return None
    m = median(xs)
    if abs(m) < FACING_MIN:
        return None
    return 1 if m > 0 else -1


def _top_frames(window, side: str) -> list[dict[str, Any]]:
    """推到頂那段：手腕高度離這一下最高點不到 TOP_BAND 的幀。

    不用肘角找：側面拍時手肘一高過肩膀，2D 肘角就接近 180 度，推到一半也算進來。
    """
    key = f"wrist_rise_{side}"
    seen = [f for _, f in window if f.get(key) is not None]
    if not seen:
        return []
    peak = max(f[key] for f in seen)
    return [f for f in seen if f[key] >= peak - TOP_BAND]


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    r: dict[str, Any] = {}
    r["min_elbow"] = min_of(vals(w, f"elbow_angle_{s}"))
    r["max_elbow"] = max_of(vals(w, f"elbow_angle_{s}"))
    r["wrist_level_diff"] = series(w, "wrist_level_diff")
    r["wrist_level_diff_max"] = max_of(vals(w, "wrist_level_diff"))
    facing = _facing(w)
    if facing is None:
        r["lean_back_max_deg"] = None
        r["drift_forward_deg"] = None
        return r
    # 面向右邊時，肩在髖的左邊（trunk_lean < 0）＝往後仰
    r["lean_back_max_deg"] = max_of([-facing * v for v in vals(w, "trunk_lean")])
    arm = [f[f"arm_lean_{s}"] for f in _top_frames(w, s) if f.get(f"arm_lean_{s}") is not None]
    r["drift_forward_deg"] = facing * median(arm) if arm else None
    return r
