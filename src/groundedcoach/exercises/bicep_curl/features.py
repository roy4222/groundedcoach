"""彎舉外掛（介面見 `groundedcoach.exercises`）。算法從期中的 counting/features.py、rep_table.py 原樣搬來。"""

from __future__ import annotations

from groundedcoach.counting.features import SIDES, counter_feature
from groundedcoach.counting.rep_table import max_of, min_of, range_of, series, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "elbow", "wrist", "hip")
COUNTER_JOINTS = ("shoulder", "elbow", "wrist")
CONCENTRIC = "decreasing"  # 彎起時肘角變小

# 選填（ROY-662 逐幀序列的 angle_meta）：每幀要存的角度；marker＝影片上的編號，anchor＝標在哪個關節，
# label 是英文（中文由前端照 key 對）。左右同一種角度用同一個編號。
ANGLES_META = {
    "elbow_angle_left": {"marker": "①", "anchor": "left_elbow", "label": "Left elbow angle"},
    "elbow_angle_right": {"marker": "①", "anchor": "right_elbow", "label": "Right elbow angle"},
    "upper_arm_angle_left": {"marker": "②", "anchor": "left_shoulder", "label": "Left upper arm angle"},
    "upper_arm_angle_right": {"marker": "②", "anchor": "right_shoulder", "label": "Right upper arm angle"},
    "trunk_tilt": {"marker": "③", "anchor": "right_hip", "label": "Torso lean"},
}  # fmt: skip


def frame_features(kp, px, h) -> dict:
    f: dict = {}
    for s in SIDES:
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
        f[f"upper_arm_angle_{s}"] = h.angle(f"{s}_elbow", f"{s}_shoulder", f"{s}_hip")
    sh = h.point("shoulder")
    tl = h.torso_norm
    f["shoulder_mid_x_norm"] = float(sh[0] / tl) if sh is not None and tl else None
    f["shoulder_mid_y_norm"] = float(sh[1] / tl) if sh is not None and tl else None
    both_sh = h.visible(["left_shoulder", "right_shoulder"])
    sw = float(abs(px[KP["left_shoulder"], 0] - px[KP["right_shoulder"], 0])) if both_sh else 0
    for s in SIDES:
        ok = sw > 0 and h.visible([f"{s}_elbow", f"{s}_hip"])
        f[f"elbow_hip_dx_norm_{s}"] = (
            float(abs(px[KP[f"{s}_elbow"], 0] - px[KP[f"{s}_hip"], 0]) / sw) if ok else None
        )
    return f


def _eccentric_sec(window, rules: ExerciseRules) -> float | None:
    """計次值從 < enter 回到 > exit 的秒數（最後一次 < enter 到之後第一次 > exit）。

    只適用 down_then_up（enter < exit）；先上後下的動作不要照抄。
    """
    enter = float(rules.counter["enter_threshold"])
    exit_ = float(rules.counter["exit_threshold"])
    vs = [(t, counter_feature(f, rules)[0]) for t, f in window]
    vs = [(t, v) for t, v in vs if v is not None]
    last_low = None
    for i, (_, v) in enumerate(vs):
        if v < enter:
            last_low = i
    if last_low is None:
        return None
    for t, v in vs[last_low + 1 :]:
        if v > exit_:
            return t - vs[last_low][0]
    return None


def rep_features(window, side: str, rules: ExerciseRules) -> dict:
    w, s = window, side
    r: dict = {}
    r["min_elbow"] = min_of(vals(w, f"elbow_angle_{s}"))
    r["max_elbow"] = max_of(vals(w, f"elbow_angle_{s}"))
    r["upper_arm_range_deg"] = range_of(vals(w, f"upper_arm_angle_{s}"))
    r["shoulder_shift_norm"] = range_of(vals(w, "shoulder_mid_x_norm"))
    ys = series(w, "shoulder_mid_y_norm")
    r["shoulder_rise"] = ys[0][1] - min(v for _, v in ys) if ys else None
    r["elbow_hip_dx_norm_max"] = max_of(vals(w, f"elbow_hip_dx_norm_{s}"))
    r["eccentric_sec"] = _eccentric_sec(w, rules)
    return r
