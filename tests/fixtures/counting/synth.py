"""合成角度序列（T2 測試用）。curl_sequence 已搬進套件 `groundedcoach.vision._synth`，這裡只重新匯出。"""

from __future__ import annotations

from groundedcoach.vision._synth import curl_sequence  # 期中的測試從這裡 import


def squat_sequence(
    reps: int, fps: float, bottom_deg: float, top_deg: float, rep_sec: float, **kw
) -> list[tuple[float, float | None]]:
    """膝角序列；與 curl_sequence 相同形狀。"""
    return curl_sequence(reps, fps, bottom_deg, top_deg, rep_sec, **kw)


def feats_for(exercise: str, value: float | None, side: str = "right", **extra) -> dict:
    """由計次角度造一幀 feats（只填 side 那一側；另一側 None）。extra 覆寫任意 key。"""
    other = "left" if side == "right" else "right"
    conf = 0.9 if value is not None else 0.1
    if exercise == "bicep_curl":
        f = {
            f"elbow_angle_{side}": value,
            f"elbow_angle_{other}": None,
            f"upper_arm_angle_{side}": 15.0 if value is not None else None,
            f"upper_arm_angle_{other}": None,
            "trunk_tilt": 3.0,
            "shoulder_mid_x_norm": 1.0,
            "shoulder_mid_y_norm": 1.0,
            f"elbow_hip_dx_norm_{side}": 0.1,
            f"elbow_hip_dx_norm_{other}": None,
        }
        joints = ("shoulder", "elbow", "wrist", "hip")
    else:
        f = {
            f"knee_angle_{side}": value,
            f"knee_angle_{other}": None,
            "trunk_tilt": 20.0,
            f"shin_tilt_{side}": 20.0,
            f"shin_tilt_{other}": None,
            "hip_y_norm": 2.0,
            "shoulder_y_norm": 1.0,
            "knee_dist_over_ankle_dist": 1.0,
            f"body_line_{side}": 170.0 if value is not None else None,
            f"body_line_{other}": None,
        }
        joints = ("shoulder", "hip", "knee", "ankle")
    f.update({"torso_len": 100.0, "conf_mean": conf})
    for j in joints:
        f[f"conf_{side}_{j}"] = conf
        f[f"conf_{other}_{j}"] = 0.1
    f[f"side_conf_{side}"] = conf
    f[f"side_conf_{other}"] = 0.1
    f.update(extra)
    return f
