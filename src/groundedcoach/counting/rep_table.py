"""一下 → rep row（brief §5）；form_checks 觸發的 id 放進 flags。"""

from __future__ import annotations

import csv
import json
import operator
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

from groundedcoach.counting import rep_metrics
from groundedcoach.counting.features import EXERCISE_JOINTS, counter_feature
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.state_machine import RepEvent
from groundedcoach.schema import REP_ROW_FIELDS, RepRow

OPS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
}


def _series(window: list[tuple[float, dict]], key: str) -> list[tuple[float, float]]:
    return [(t, f[key]) for t, f in window if f.get(key) is not None]


def _vals(window, key) -> list[float]:
    return [v for _, v in _series(window, key)]


def _min(xs):
    return min(xs) if xs else None


def _max(xs):
    return max(xs) if xs else None


def _range(xs):
    return max(xs) - min(xs) if xs else None


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _at_min(window, key: str, other: str):
    """key 最小的那一幀的 other 值（例：膝角最低點的 body_line）。"""
    best = None
    for _, f in window:
        if f.get(key) is None:
            continue
        if best is None or f[key] < best[key]:
            best = f
    return best.get(other) if best is not None else None


def _eccentric_sec(window, rules: ExerciseRules) -> float | None:
    """計次值從 < enter 回到 > exit 的秒數（最後一次 < enter 到之後第一次 > exit）。"""
    enter = float(rules.counter["enter_threshold"])
    exit_ = float(rules.counter["exit_threshold"])
    vals = [(t, counter_feature(f, rules)[0]) for t, f in window]
    vals = [(t, v) for t, v in vals if v is not None]
    last_low = None
    for i, (_, v) in enumerate(vals):
        if v < enter:
            last_low = i
    if last_low is None:
        return None
    for t, v in vals[last_low + 1 :]:
        if v > exit_:
            return t - vals[last_low][0]
    return None


def _rise_ratio(window, bottom_t: float | None) -> list[tuple[float, float]]:
    """上升段（最低點之後）每幀 髖上升速度／肩上升速度。y 向下，上升＝y 變小。"""
    hip = {t: v for t, v in _series(window, "hip_y_norm")}
    sh = {t: v for t, v in _series(window, "shoulder_y_norm")}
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


def rep_features(ev: RepEvent, rules: ExerciseRules, exercise: str) -> dict:
    """一下的彙總特徵；form_check 的 feature 名對到這裡的 key。"""
    w, s = ev.window, ev.side
    r: dict = {}
    r["trunk_swing_deg"] = _range(_vals(w, "trunk_tilt"))
    r["max_trunk_tilt"] = _max(_vals(w, "trunk_tilt"))
    r["keypoint_conf"] = _mean(_vals(w, "conf_mean"))
    if exercise == "bicep_curl":
        r["min_elbow"] = _min(_vals(w, f"elbow_angle_{s}"))
        r["max_elbow"] = _max(_vals(w, f"elbow_angle_{s}"))
        r["upper_arm_range_deg"] = _range(_vals(w, f"upper_arm_angle_{s}"))
        r["shoulder_shift_norm"] = _range(_vals(w, "shoulder_mid_x_norm"))
        ys = _series(w, "shoulder_mid_y_norm")
        r["shoulder_rise"] = ys[0][1] - min(v for _, v in ys) if ys else None
        r["elbow_hip_dx_norm_max"] = _max(_vals(w, f"elbow_hip_dx_norm_{s}"))
        r["eccentric_sec"] = _eccentric_sec(w, rules)
    elif exercise == "squat":
        knee = f"knee_angle_{s}"
        r["min_knee"] = _min(_vals(w, knee))
        r["body_line_deg"] = _at_min(w, knee, f"body_line_{s}")
        trunk_b = _at_min(w, knee, "trunk_tilt")
        shin_b = _at_min(w, knee, f"shin_tilt_{s}")
        r["trunk_shin_diff_deg"] = (
            abs(trunk_b - shin_b) if trunk_b is not None and shin_b is not None else None
        )
        bottom_t = next(
            (t for t, f in w if f.get(knee) is not None and f[knee] == r["min_knee"]), None
        )
        r["hip_shoulder_rise_ratio"] = _rise_ratio(w, bottom_t)
        r["knee_ankle_ratio_min"] = _min(_vals(w, "knee_dist_over_ankle_dist"))
    return r


def _cond(value, op: str, th: float) -> bool:
    return value is not None and OPS[op](value, th)


def check_triggered(check: dict, feats: dict) -> bool:
    """單一 form_check 是否觸發。feature 為時間序列時需連續成立 ≥ min_duration_sec。"""
    val = feats.get(check["feature"])
    if isinstance(val, list):
        need = float(check.get("min_duration_sec", 0.0))
        run_start = prev_t = None
        for t, v in val:
            if _cond(v, check["op"], check["value"]):
                if run_start is None:
                    run_start = prev_t if prev_t is not None else t
                if t - run_start > need:
                    return True
            else:
                run_start = None
            prev_t = t
        return False
    if _cond(val, check["op"], check["value"]):
        return True
    return any(
        _cond(feats.get(alt["feature"]), alt["op"], alt["value"]) for alt in check.get("or", [])
    )


def build_rep_row(
    ev: RepEvent, rules: ExerciseRules, exercise: str, view: str, view_conf
) -> RepRow:
    feats = rep_features(ev, rules, exercise)
    flags: list[str] = []
    if ev.reject_reason:
        flags.append(ev.reject_reason)
    for check in rules.form_checks:
        if view not in check.get("required_view", []):
            continue
        if check_triggered(check, feats) and check["id"] not in flags:
            flags.append(check["id"])
    conf_min = float(rules.counter["conf_min"])
    sides = ("left", "right") if ev.side == "both" else (ev.side,)
    visible_joints = []
    for j in EXERCISE_JOINTS.get(exercise, ()):
        for s in sides:
            m = _mean(_vals(ev.window, f"conf_{s}_{j}"))
            if m is not None and m >= conf_min:
                visible_joints.append(f"{s}_{j}")
    is_curl = exercise == "bicep_curl"
    # TODO(ROY-679)：D2c 合併後換成 exercises.load_plugin(exercise)
    plugin = SimpleNamespace(CONCENTRIC="increasing" if exercise == "squat" else "decreasing")
    metrics, reasons = rep_metrics.compute_rep_metrics(ev.window, ev.side, rules, plugin, view)
    return RepRow(
        rep=ev.rep_index,
        exercise=exercise,
        side=ev.side,
        t_start=round(ev.t_start, 3),
        t_end=round(ev.t_end, 3),
        counted=ev.counted,
        reject_reason=ev.reject_reason,
        min_elbow=_r(feats.get("min_elbow")) if is_curl else None,
        max_elbow=_r(feats.get("max_elbow")) if is_curl else None,
        shoulder_rise=_r(feats.get("shoulder_rise")) if is_curl else None,
        trunk_swing_deg=_r(feats.get("trunk_swing_deg")),
        body_line_deg=_r(feats.get("body_line_deg")) if exercise == "squat" else None,
        min_knee=_r(feats.get("min_knee")) if exercise == "squat" else None,
        keypoint_conf=_r(feats.get("keypoint_conf")),
        view=view,
        view_confidence=view_conf,
        visible_joints=visible_joints,
        flags=flags,
        metrics=metrics,
        metric_reasons=reasons,
    )


def _r(v, nd: int = 3):
    return round(float(v), nd) if v is not None else None


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, list) and not any(isinstance(x, dict | list) for x in v):
        return ";".join(str(x) for x in v)
    if isinstance(v, dict | list):  # 物件型的欄：JSON
        return json.dumps(v, ensure_ascii=False)
    return str(v)


def _csv_columns(dicts: list[dict]) -> list[str]:
    """REP_ROW_FIELDS，metrics 展開成 metrics.<名>（各列出現過的名字，照第一次出現的順序）。"""
    names = list(dict.fromkeys(k for d in dicts for k in d["metrics"]))
    cols: list[str] = []
    for f in REP_ROW_FIELDS:
        cols += [f"metrics.{k}" for k in names] if f == "metrics" else [f]
    return cols


def rows_to_csv(rows: list[RepRow], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    dicts = [row.to_dict() for row in rows]
    cols = _csv_columns(dicts)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(cols)
        for d in dicts:
            m = d["metrics"]
            wr.writerow([_cell(m.get(c[8:]) if c.startswith("metrics.") else d[c]) for c in cols])
