"""每幀特徵（spec §6.2）。看不到（score < conf_min）的特徵填 None。

除 spec 列出的 key 外，另有輔助 key（下游可用，不是合約）：
`side_conf_left/right`（該側計次關節平均 score，side_policy="best" 用）、
`conf_<關鍵點名>`（相關關節的 score，rep row 的 visible_joints 用）、
squat 的 `body_line_left/right`（angle(肩,髖,踝)）。
"""

from __future__ import annotations

import numpy as np

from groundedcoach.counting.geometry import (
    angle,
    shin_tilt_deg,
    to_px,
    torso_length,
    trunk_tilt_deg,
    visible,
)
from groundedcoach.schema import KP, FramePose

SIDES = ("left", "right")
# 各動作相關關節（每側）；計次關節＝side_conf 用的那幾個
EXERCISE_JOINTS = {
    "bicep_curl": ("shoulder", "elbow", "wrist", "hip"),
    "squat": ("shoulder", "hip", "knee", "ankle"),
}
COUNTER_JOINTS = {
    "bicep_curl": ("shoulder", "elbow", "wrist"),
    "squat": ("hip", "knee", "ankle"),
}
DEFAULT_JOINTS = ("shoulder", "hip")


def _torso(kp: np.ndarray, px: np.ndarray, conf_min: float) -> tuple[float | None, str | None]:
    """回 (軀幹長, 用哪一側)。四點都看得到用中點（side="both"）；否則用看得到的單側。"""
    if visible(kp, ["left_shoulder", "right_shoulder", "left_hip", "right_hip"], conf_min):
        return torso_length(px), "both"
    for s in SIDES:
        if visible(kp, [f"{s}_shoulder", f"{s}_hip"], conf_min):
            return float(np.linalg.norm(px[KP[f"{s}_shoulder"]] - px[KP[f"{s}_hip"]])), s
    return None, None


def _point(kp: np.ndarray, px: np.ndarray, joint: str, conf_min: float) -> np.ndarray | None:
    """兩側都看得到取中點，只看得到一側取那側，都看不到 None。"""
    vis = [s for s in SIDES if visible(kp, [f"{s}_{joint}"], conf_min)]
    if not vis:
        return None
    return np.mean([px[KP[f"{s}_{joint}"]] for s in vis], axis=0)


def _nz(x: float | None) -> float | None:
    """torso_len 為 0 時避免除 0。"""
    return x if x else None


def frame_features(pose: FramePose, exercise: str, conf_min: float) -> dict[str, float | None]:
    kp = np.asarray(pose.keypoints, dtype=np.float64)
    px = to_px(kp, pose.frame_w, pose.frame_h)
    joints = EXERCISE_JOINTS.get(exercise, DEFAULT_JOINTS)
    f: dict[str, float | None] = {}

    def ang(a: str, b: str, c: str) -> float | None:
        if not visible(kp, [a, b, c], conf_min):
            return None
        return angle(px[KP[a]], px[KP[b]], px[KP[c]])

    torso_len, torso_side = _torso(kp, px, conf_min)
    tl = _nz(torso_len)
    trunk = trunk_tilt_deg(px, torso_side) if torso_side else None

    if exercise == "bicep_curl":
        for s in SIDES:
            f[f"elbow_angle_{s}"] = ang(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
            f[f"upper_arm_angle_{s}"] = ang(f"{s}_elbow", f"{s}_shoulder", f"{s}_hip")
        f["trunk_tilt"] = trunk
        sh = _point(kp, px, "shoulder", conf_min)
        f["shoulder_mid_x_norm"] = float(sh[0] / tl) if sh is not None and tl else None
        f["shoulder_mid_y_norm"] = float(sh[1] / tl) if sh is not None and tl else None
        both_sh = visible(kp, ["left_shoulder", "right_shoulder"], conf_min)
        sw = float(abs(px[KP["left_shoulder"], 0] - px[KP["right_shoulder"], 0])) if both_sh else 0
        for s in SIDES:
            ok = sw > 0 and visible(kp, [f"{s}_elbow", f"{s}_hip"], conf_min)
            f[f"elbow_hip_dx_norm_{s}"] = (
                float(abs(px[KP[f"{s}_elbow"], 0] - px[KP[f"{s}_hip"], 0]) / sw) if ok else None
            )
    elif exercise == "squat":
        for s in SIDES:
            f[f"knee_angle_{s}"] = ang(f"{s}_hip", f"{s}_knee", f"{s}_ankle")
        f["trunk_tilt"] = trunk
        for s in SIDES:
            f[f"shin_tilt_{s}"] = (
                shin_tilt_deg(px, s) if visible(kp, [f"{s}_knee", f"{s}_ankle"], conf_min) else None
            )
        hp = _point(kp, px, "hip", conf_min)
        sh = _point(kp, px, "shoulder", conf_min)
        f["hip_y_norm"] = float(hp[1] / tl) if hp is not None and tl else None
        f["shoulder_y_norm"] = float(sh[1] / tl) if sh is not None and tl else None
        four = ["left_knee", "right_knee", "left_ankle", "right_ankle"]
        ankle_dx = abs(px[KP["left_ankle"], 0] - px[KP["right_ankle"], 0])
        f["knee_dist_over_ankle_dist"] = (
            float(abs(px[KP["left_knee"], 0] - px[KP["right_knee"], 0]) / ankle_dx)
            if visible(kp, four, conf_min) and ankle_dx > 0
            else None
        )
        for s in SIDES:
            f[f"body_line_{s}"] = ang(f"{s}_shoulder", f"{s}_hip", f"{s}_ankle")
    else:
        f["trunk_tilt"] = trunk

    f["torso_len"] = torso_len
    names = [f"{s}_{j}" for j in joints for s in SIDES]
    f["conf_mean"] = float(np.mean([kp[KP[n], 2] for n in names]))
    for n in names:
        f[f"conf_{n}"] = float(kp[KP[n], 2])
    cj = COUNTER_JOINTS.get(exercise, DEFAULT_JOINTS)
    for s in SIDES:
        f[f"side_conf_{s}"] = float(np.mean([kp[KP[f"{s}_{j}"], 2] for j in cj]))
    return f


def counter_feature(feats: dict, rules) -> tuple[float | None, str]:
    """依 side_policy 取計次用的值。

    "min"：兩側看得到的最小值；"best"：看得到的側中 side_conf 較高者；"left"／"right"：固定一側。
    兩側都看不到 ⇒ (None, "both")。
    """
    name = rules.counter["feature"]
    policy = rules.counter.get("side_policy", "min")
    vals = {s: feats.get(f"{name}_{s}") for s in SIDES}
    avail = [s for s in SIDES if vals[s] is not None]
    if policy in SIDES:
        avail = [s for s in avail if s == policy]
    if not avail:
        return None, "both"
    if policy == "best":
        side = max(avail, key=lambda s: feats.get(f"side_conf_{s}") or 0.0)
    else:
        side = min(avail, key=lambda s: vals[s])
    return vals[side], side
