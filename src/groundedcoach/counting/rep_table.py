"""一下 → rep row（brief §5）；form_checks 觸發的 id 放進 flags。

動作相關的每下特徵由外掛算（`exercises/<id>/features.py` 的 `rep_features`）；
這裡留共用的部分：軀幹擺幅、信心、組 rep row。每條規則的判定在 counting/rule_checks.py
（D2d）：rule_checks 每條一筆，status 是 flagged 的才進 flags。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from groundedcoach.counting import rule_checks
from groundedcoach.counting.rule_checks import OPS
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.state_machine import RepEvent
from groundedcoach.exercises import load_plugin
from groundedcoach.schema import REP_ROW_FIELDS, RepRow


def series(window: list[tuple[float, dict]], key: str) -> list[tuple[float, float]]:
    """window 裡 key 不是 None 的 (t, 值)。外掛的 rep_features 也用。"""
    return [(t, f[key]) for t, f in window if f.get(key) is not None]


def vals(window, key) -> list[float]:
    return [v for _, v in series(window, key)]


def min_of(xs):
    return min(xs) if xs else None


def max_of(xs):
    return max(xs) if xs else None


def range_of(xs):
    return max(xs) - min(xs) if xs else None


def mean_of(xs):
    return sum(xs) / len(xs) if xs else None


def rep_features(
    ev: RepEvent, rules: ExerciseRules, exercise: str, *, exercises_dir: Path | None = None
) -> dict:
    """一下的彙總特徵；form_check 的 feature 名對到這裡的 key。

    動作相關的鍵由外掛的 rep_features 算；共用的三個鍵寫在後面，同名就蓋掉外掛的。
    exercises_dir 沒給時外掛從 GC_EXERCISES_DIR 找。
    """
    w, s = ev.window, ev.side
    r: dict = dict(load_plugin(exercise, exercises_dir).rep_features(w, s, rules))
    r["trunk_swing_deg"] = range_of(vals(w, "trunk_tilt"))
    r["max_trunk_tilt"] = max_of(vals(w, "trunk_tilt"))
    r["keypoint_conf"] = mean_of(vals(w, "conf_mean"))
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
    ev: RepEvent,
    rules: ExerciseRules,
    exercise: str,
    view: str,
    view_conf,
    *,
    exercises_dir: Path | None = None,
) -> RepRow:
    """rep row 的期中數值欄：外掛 rep_features 有回同名的鍵就填，沒有就是 None。"""
    plugin = load_plugin(exercise, exercises_dir)
    feats = rep_features(ev, rules, exercise, exercises_dir=exercises_dir)
    checks = rule_checks.evaluate_all(rules.form_checks, feats, view, ev.window, ev.side)
    flags: list[str] = []
    if ev.reject_reason:  # 退件原因照期中放在 flags 最前面；rule_checks 只有規則
        flags.append(ev.reject_reason)
    for rc in checks:
        if rc.status == "flagged" and rc.rule_id not in flags:
            flags.append(rc.rule_id)
    conf_min = float(rules.counter["conf_min"])
    sides = ("left", "right") if ev.side == "both" else (ev.side,)
    visible_joints = []
    for j in plugin.joints:
        for s in sides:
            m = mean_of(vals(ev.window, f"conf_{s}_{j}"))
            if m is not None and m >= conf_min:
                visible_joints.append(f"{s}_{j}")
    return RepRow(
        rep=ev.rep_index,
        exercise=exercise,
        side=ev.side,
        t_start=round(ev.t_start, 3),
        t_end=round(ev.t_end, 3),
        counted=ev.counted,
        reject_reason=ev.reject_reason,
        min_elbow=_r(feats.get("min_elbow")),
        max_elbow=_r(feats.get("max_elbow")),
        shoulder_rise=_r(feats.get("shoulder_rise")),
        trunk_swing_deg=_r(feats.get("trunk_swing_deg")),
        body_line_deg=_r(feats.get("body_line_deg")),
        min_knee=_r(feats.get("min_knee")),
        keypoint_conf=_r(feats.get("keypoint_conf")),
        view=view,
        view_confidence=view_conf,
        visible_joints=visible_joints,
        flags=flags,
        rule_checks=[rc.to_dict() for rc in checks],
        evidence=rule_checks.evidence_values(rules.form_checks, checks, feats),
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


def rows_to_csv(rows: list[RepRow], path: Path) -> None:
    """欄＝REP_ROW_FIELDS，後面接頂層證據值（各列出現過的名字，照第一次出現的順序）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    dicts = [row.to_dict() for row in rows]
    cols = list(REP_ROW_FIELDS) + list(
        dict.fromkeys(k for d in dicts for k in d if k not in REP_ROW_FIELDS)
    )
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(cols)
        for d in dicts:
            wr.writerow([_cell(d.get(k)) for k in cols])
