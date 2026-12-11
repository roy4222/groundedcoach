"""站姿啞鈴肩推外掛（介面見 `groundedcoach.exercises`；標準與出處見 docs/standards/shoulder_press.md）。

計次用上臂抬起的角度 `arm_raise`：肩→肘連線和「正下方」的夾角。手垂著約 0 度，上臂水平 90 度，
上臂朝正上方 180 度。推起時變大，所以 CONCENTRIC 是 "increasing"、rules.json 的
counter.direction 是 up_then_down（先上後下）。

為什麼不用肘角（0.1.0 用肘角，Mendeley 真片數錯）：

- 彎腰拿啞鈴、手垂著時，肘角也接近 180 度，被當成推到頂，拿啞鈴算成一下。上臂角這時約 0 度。
- 推到頂時啞鈴常出畫面上緣，手腕點是模型猜的，肘角只到 115–135 度。手肘幾乎不會出畫面。

規則用的每下特徵：

- `top_arm_raise`：這一下上臂抬最高的角度。看得到的手各取最大值，再取比較差的那隻（沒推到頂）。
- `wrist_level_diff`：每幀左右手腕高度差（軀幹長的倍數）的時間序列（左右不對稱）。
  兩個手腕都要在畫面內：出畫面的手腕高度是猜的。
- `lean_back_max_deg`：肩-髖連線往後仰的最大角度，往前傾是負的（身體後仰）。
- `drift_forward_deg`：推到頂那段（手腕離最高點 0.1 個軀幹長以內），肩→腕連線往前
  偏離垂直的角度中位數（啞鈴前飄）。兩手都看得到時取兩手平均。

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
COUNTER_JOINTS = ("shoulder", "elbow")  # 計次只用肩、肘：手腕常出畫面
CONCENTRIC = "increasing"  # 推起時上臂角變大

# 鼻子離兩耳中點的水平距離（軀幹長的倍數）中位數小於這個 ⇒ 分不出面向（正面拍）
FACING_MIN = 0.08
TOP_BAND = 0.1  # 手腕高度離這一下最高點不到這麼多（軀幹長的倍數）＝推到頂那段
# 一隻手在這一下至少要有這個比例的幀看得到，才拿來比「比較差的那隻」
ARM_SEEN_MIN = 0.5
# 肩寬／軀幹長 ≥ 這個＝人大致面對鏡頭，兩手左右分得開。引擎分 front 的門檻是 0.66，但手舉過頭時
# 肩膀會往內收，Mendeley 正面片推到頂時只有 0.53–0.71，常被判成 34；側面片多半 < 0.3。
FRONTAL_MIN = 0.45

# 選填（ROY-662 逐幀序列的 angle_meta）。計次值 arm_raise 是角度，名字推不出單位（引擎會當成
# 軀幹長倍數），所以寫 unit。label 是英文（中文由前端照 key 對）；左右同一種角度用同一個編號。
ANGLES_META = {
    "arm_raise_left": {"marker": "①", "anchor": "left_shoulder", "label": "Left upper arm raise", "unit": "deg"},
    "arm_raise_right": {"marker": "①", "anchor": "right_shoulder", "label": "Right upper arm raise", "unit": "deg"},
    "trunk_tilt": {"marker": "②", "anchor": "right_hip", "label": "Torso lean"},
}  # fmt: skip


def _lean_deg(top, bottom) -> float:
    """bottom→top 偏離「正上方」的有號角度（度）；top 在 bottom 的右邊（影像 +x）為正。"""
    return math.degrees(math.atan2(float(top[0] - bottom[0]), float(bottom[1] - top[1])))


def _raise_deg(shoulder, elbow) -> float:
    """肩→肘連線和正下方的夾角（0–180 度），不分左右。"""
    return math.degrees(
        math.atan2(abs(float(elbow[0] - shoulder[0])), float(elbow[1] - shoulder[1]))
    )


def _in_frame(kp, name: str) -> bool:
    """keypoints 是原始幀的相對座標：0–1 之外就是模型猜在畫面外的點。"""
    y, x = float(kp[KP[name], 0]), float(kp[KP[name], 1])
    return 0.0 <= y <= 1.0 and 0.0 <= x <= 1.0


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
        sh_s, el_s, wr_s = px[KP[f"{s}_shoulder"]], px[KP[f"{s}_elbow"]], px[KP[f"{s}_wrist"]]
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
        f[f"arm_raise_{s}"] = (
            _raise_deg(sh_s, el_s) if h.visible([f"{s}_shoulder", f"{s}_elbow"]) else None
        )
        ok = h.visible([f"{s}_shoulder", f"{s}_wrist"])
        f[f"arm_lean_{s}"] = _lean_deg(wr_s, sh_s) if ok else None
        f[f"wrist_rise_{s}"] = float((sh_s[1] - wr_s[1]) / tl) if ok and tl else None
    frontal = (
        tl is not None
        and h.visible(["left_shoulder", "right_shoulder"])
        and float(abs(px[KP["left_shoulder"], 0] - px[KP["right_shoulder"], 0]) / tl) >= FRONTAL_MIN
    )
    f["frontal"] = 1.0 if frontal else 0.0
    both_in = all(_in_frame(kp, f"{s}_wrist") for s in SIDES)
    f["wrist_level_diff"] = (
        float(abs(px[KP["left_wrist"], 1] - px[KP["right_wrist"], 1]) / tl)
        if tl and frontal and both_in and h.visible(["left_wrist", "right_wrist"])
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


def _top_arm_raise(window) -> float | None:
    """上臂抬最高的角度：兩手各取最大值，再取比較差的那隻。

    只在人面對鏡頭（一半以上的幀 frontal）時算。側著拍時手肘朝兩側，2D 上臂幾乎對著鏡頭，
    手肘高過肩膀一點就接近 180 度，量不出推到多高 ⇒ None。
    """
    n = len(window)
    frontal = vals(window, "frontal")
    if not frontal or sum(frontal) < 0.5 * n:
        return None
    tops = []
    for s in SIDES:
        xs = vals(window, f"arm_raise_{s}")
        if xs and len(xs) >= ARM_SEEN_MIN * n:
            tops.append(max(xs))
    return min(tops) if tops else None


def _drift(window, side: str, facing: int) -> float | None:
    """推到頂那段肩→腕往前偏的角度；兩手都有就平均（斜側面兩手偏的角度不一樣）。"""
    per_arm = []
    for s in SIDES:
        arm = [
            f[f"arm_lean_{s}"] for f in _top_frames(window, s) if f.get(f"arm_lean_{s}") is not None
        ]
        if arm and len(vals(window, f"arm_lean_{s}")) >= ARM_SEEN_MIN * len(window):
            per_arm.append(facing * median(arm))
    if not per_arm:
        arm = [
            f[f"arm_lean_{side}"]
            for f in _top_frames(window, side)
            if f.get(f"arm_lean_{side}") is not None
        ]
        return facing * median(arm) if arm else None
    return sum(per_arm) / len(per_arm)


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    r: dict[str, Any] = {}
    r["min_elbow"] = min_of(vals(w, f"elbow_angle_{s}"))
    r["max_elbow"] = max_of(vals(w, f"elbow_angle_{s}"))
    r["top_arm_raise"] = _top_arm_raise(w)
    r["wrist_level_diff"] = series(w, "wrist_level_diff")
    r["wrist_level_diff_max"] = max_of(vals(w, "wrist_level_diff"))
    facing = _facing(w)
    if facing is None:
        r["lean_back_max_deg"] = None
        r["drift_forward_deg"] = None
        return r
    # 面向右邊時，肩在髖的左邊（trunk_lean < 0）＝往後仰
    r["lean_back_max_deg"] = max_of([-facing * v for v in vals(w, "trunk_lean")])
    r["drift_forward_deg"] = _drift(w, s, facing)
    return r
