"""深蹲外掛（介面見 `groundedcoach.exercises`）。算法從期中的 counting/features.py、rep_table.py 原樣搬來。"""

from __future__ import annotations

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.geometry import shin_tilt_deg
from groundedcoach.counting.rep_table import min_of, series, vals
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import KP

JOINTS = ("shoulder", "hip", "knee", "ankle")
COUNTER_JOINTS = ("hip", "knee", "ankle")
CONCENTRIC = "increasing"  # 起身時膝角變大
# 計次界線（D2d）：深蹲每一下肩膀本來就會大幅上下（9 支期中片實測 0.25–0.85 個上臂長），
# 分不出彎腰拿放，不把關
SET_BOUNDARY = None


def frame_features(kp, px, h) -> dict:
    f: dict = {}
    for s in SIDES:
        f[f"knee_angle_{s}"] = h.angle(f"{s}_hip", f"{s}_knee", f"{s}_ankle")
    for s in SIDES:
        f[f"shin_tilt_{s}"] = (
            shin_tilt_deg(px, s) if h.visible([f"{s}_knee", f"{s}_ankle"]) else None
        )
    hp = h.point("hip")
    sh = h.point("shoulder")
    tl = h.torso_norm
    f["hip_y_norm"] = float(hp[1] / tl) if hp is not None and tl else None
    f["shoulder_y_norm"] = float(sh[1] / tl) if sh is not None and tl else None
    four = ["left_knee", "right_knee", "left_ankle", "right_ankle"]
    ankle_dx = abs(px[KP["left_ankle"], 0] - px[KP["right_ankle"], 0])
    f["knee_dist_over_ankle_dist"] = (
        float(abs(px[KP["left_knee"], 0] - px[KP["right_knee"], 0]) / ankle_dx)
        if h.visible(four) and ankle_dx > 0
        else None
    )
    for s in SIDES:
        f[f"body_line_{s}"] = h.angle(f"{s}_shoulder", f"{s}_hip", f"{s}_ankle")
    return f


def _at_min(window, key: str, other: str):
    """key 最小的那一幀的 other 值（例：膝角最低點的 body_line）。"""
    best = None
    for _, f in window:
        if f.get(key) is None:
            continue
        if best is None or f[key] < best[key]:
            best = f
    return best.get(other) if best is not None else None


def _rise_ratio(window, bottom_t: float | None) -> list[tuple[float, float]]:
    """上升段（最低點之後）每幀 髖上升速度／肩上升速度。y 向下，上升＝y 變小。"""
    hip = {t: v for t, v in series(window, "hip_y_norm")}
    sh = {t: v for t, v in series(window, "shoulder_y_norm")}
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


def rep_features(window, side: str, rules: ExerciseRules) -> dict:
    w, s = window, side
    r: dict = {}
    knee = f"knee_angle_{s}"
    r["min_knee"] = min_of(vals(w, knee))
    r["body_line_deg"] = _at_min(w, knee, f"body_line_{s}")
    trunk_b = _at_min(w, knee, "trunk_tilt")
    shin_b = _at_min(w, knee, f"shin_tilt_{s}")
    r["trunk_shin_diff_deg"] = (
        abs(trunk_b - shin_b) if trunk_b is not None and shin_b is not None else None
    )
    bottom_t = next((t for t, f in w if f.get(knee) is not None and f[knee] == r["min_knee"]), None)
    r["hip_shoulder_rise_ratio"] = _rise_ratio(w, bottom_t)
    r["knee_ankle_ratio_min"] = min_of(vals(w, "knee_dist_over_ankle_dist"))
    return r
