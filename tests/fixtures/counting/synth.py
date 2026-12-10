"""合成角度序列（T2 測試用；T5 的 FakeSinePose 也 import，簽名要穩）。

每一下是餘弦曲線 top→bottom→top；序列前後各 lead_sec 停在 top。
回傳 [(t_sec, value)]，value 為 None 表示關鍵點看不到。
"""

from __future__ import annotations

import math


def curl_sequence(
    reps: int,
    fps: float,
    bottom_deg: float,
    top_deg: float,
    rep_sec: float,
    jitter: tuple[float, float, int] | None = None,
    gap: tuple[int, float] | None = None,
    *,
    lead_sec: float = 1.0,
) -> list[tuple[float, float | None]]:
    """jitter=(lo, hi, n)：每一下下降途中第一次 ≤ lo 之後，插入 n 幀 hi／lo 交替（hi 先）。
    gap=(第幾下(1 起算), 秒數)：在那一下的中點（最低點）插入該秒數的 None，之後時間順延。
    """
    mid = (top_deg + bottom_deg) / 2.0
    amp = (top_deg - bottom_deg) / 2.0
    vals: list[float | None] = []
    n_lead = round(lead_sec * fps)
    n_rep = round(rep_sec * fps)
    vals += [float(top_deg)] * n_lead
    for r in range(1, reps + 1):
        jittered = False
        for i in range(n_rep):
            if gap is not None and gap[0] == r and i == n_rep // 2:
                vals += [None] * round(gap[1] * fps)
            v = mid + amp * math.cos(2 * math.pi * i / n_rep)
            vals.append(v)
            if jitter is not None and not jittered and i < n_rep // 2 and v <= jitter[0]:
                lo, hi, n = jitter
                vals += [float(hi) if k % 2 == 0 else float(lo) for k in range(n)]
                jittered = True
    vals += [float(top_deg)] * (n_lead + 1)
    return [(k / fps, v) for k, v in enumerate(vals)]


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
