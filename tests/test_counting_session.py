"""AC-17 rep row／session JSON；AC-18 rep table CSV；form_checks → flags。"""

import json

import numpy as np
import pandas as pd
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rep_table import build_rep_row, check_triggered, rows_to_csv
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import (
    assert_no_image,
    build_session,
    read_session,
    write_session,
)
from groundedcoach.counting.state_machine import RepCounter, RepEvent
from groundedcoach.errors import GCError
from groundedcoach.schema import (
    REP_ROW_FIELDS,
    SESSION_FIELDS,
    SESSION_PERF_FIELDS,
    SESSION_SUMMARY_FIELDS,
)
from tests.fixtures.counting.synth import curl_sequence, feats_for

EX = EXERCISES_DIR


@pytest.fixture
def curl_rules():
    return load_exercise("bicep_curl", EX)


@pytest.fixture
def five_rows(curl_rules):
    """AC-11 的 5 下。"""
    rc = RepCounter(curl_rules)
    rows = []
    for t, v in curl_sequence(5, 30, 50, 170, 2.0):
        ev = rc.update(t, v, "right", feats_for("bicep_curl", v))
        if ev:
            rows.append(build_rep_row(ev, curl_rules, "bicep_curl", "34", 0.8))
    assert len(rows) == 5
    return rows


def _session(rules, rows, path_or_url="bicep_curl/x.mp4"):
    return build_session(
        session_id="t-0001",
        source={"type": "file", "path_or_url": path_or_url, "license": "CC BY"},
        exercise="bicep_curl",
        model={"pose": "movenet_lightning", "onnx": "115L/model_float32.onnx", "threads": 4},
        rules=rules,
        counter_mode="hysteresis",
        rows=rows,
        poses_meta={"duration_sec": 12.0, "dominant_view": "34", "mean_keypoint_conf": 0.9},
        perf={"e2e_fps": 30.0, "pose_ms_p50": 3.4, "pose_ms_p95": 3.6},
    )


def test_rep_row_fields(five_rows):
    for i, row in enumerate(five_rows, 1):
        d = row.to_dict()
        n = len(REP_ROW_FIELDS)
        assert tuple(d)[:n] == REP_ROW_FIELDS
        # D2d：後面接看得到的規則的證據值（view 34：elbow_flare 看不到，不放）
        assert tuple(d)[n:] == ("upper_arm_range_deg", "shoulder_shift_norm", "eccentric_sec")
        assert [c["rule_id"] for c in d["rule_checks"]] == [
            "upper_arm_swing", "trunk_swing", "elbow_flare", "eccentric_fast",
        ]  # fmt: skip
        assert d["rep"] == i and d["counted"] is True and d["reject_reason"] is None
        assert d["min_knee"] is None and d["body_line_deg"] is None
        assert d["min_elbow"] <= 70 and d["max_elbow"] >= 150
        assert d["shoulder_rise"] == 0.0 and d["trunk_swing_deg"] == 0.0
        assert d["view"] == "34" and d["view_confidence"] == 0.8
        assert d["visible_joints"] == ["right_shoulder", "right_elbow", "right_wrist", "right_hip"]
        # 餘弦 2 s 一下：< 70° 到 > 150° 只要 0.5 s（< 0.8 s），eccentric_fast 本來就該觸發
        assert d["flags"] == ["eccentric_fast"]


def test_build_session_order_and_summary(curl_rules, five_rows, fixtures_dir):
    s = _session(curl_rules, five_rows)
    assert tuple(s) == SESSION_FIELDS
    sample = json.loads((fixtures_dir / "session_sample.json").read_text())
    assert tuple(s) == tuple(sample)
    for k in ("source", "model", "summary", "perf"):
        assert tuple(s[k]) == tuple(sample[k])
    assert tuple(s["summary"]) == SESSION_SUMMARY_FIELDS
    assert tuple(s["perf"]) == SESSION_PERF_FIELDS
    assert s["summary"]["reps_counted"] == 5 and s["summary"]["reps_rejected"] == 0
    assert s["rules_version"] == "0.1.0" and s["counter_mode"] == "hysteresis"
    assert s["unobservable"] == curl_rules.unobservable
    assert all(tuple(r)[: len(REP_ROW_FIELDS)] == REP_ROW_FIELDS for r in s["reps"])


def test_build_session_defaults(curl_rules):
    s = build_session(
        session_id="empty",
        source={"type": "file", "path_or_url": "a.mp4"},
        exercise="bicep_curl",
        model={},
        rules=curl_rules,
        counter_mode="single_threshold",
        rows=[],
        poses_meta=None,
        perf=None,
    )
    assert s["summary"]["reps_counted"] == 0 and s["summary"]["dominant_view"] == "unknown"
    assert s["perf"] == {k: None for k in SESSION_PERF_FIELDS}
    assert s["source"]["license"] is None


def test_build_session_rejects_absolute_path(curl_rules, five_rows):
    with pytest.raises(GCError, match="absolute path"):
        _session(curl_rules, five_rows, "/data/videos/x.mp4")
    assert _session(curl_rules, five_rows, "https://youtu.be/x")["source"]["path_or_url"]


def test_write_and_read_session(tmp_path, curl_rules, five_rows):
    s = _session(curl_rules, five_rows)
    p = write_session(s, tmp_path)
    assert p == tmp_path / "sessions" / "t-0001.json"
    back = read_session(p)
    assert back == json.loads(json.dumps(s))
    assert tuple(back) == SESSION_FIELDS
    assert sorted(x.name for x in (tmp_path / "sessions").iterdir()) == ["t-0001.json"]


def test_write_session_rejects_base64_and_no_file(tmp_path, curl_rules, five_rows):
    s = _session(curl_rules, five_rows)
    s["source"]["path_or_url"] = "data:image/jpeg;base64,/9j/AAAA"
    with pytest.raises(GCError, match=r"\$\.source\.path_or_url"):
        write_session(s, tmp_path)
    assert not (tmp_path / "sessions").exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"a": np.zeros((2, 2))},
        {"a": [b"\xff\xd8"]},
        {"a": {"b": "/9j/4AAQSkZJRg"}},
        {"a": "iVBORw0KGgo"},
        {"a": "x" * 2001},
        {"a": ("ok", "data:image/png;base64,AAAA")},
    ],
)
def test_assert_no_image_raises(bad):
    with pytest.raises(GCError):
        assert_no_image(bad)


def test_assert_no_image_ok(curl_rules, five_rows):
    assert_no_image(_session(curl_rules, five_rows))
    assert_no_image({"a": "x" * 2000, "b": [1, 2.5, None, True]})


def test_read_session_missing(tmp_path):
    with pytest.raises(GCError, match="session not found"):
        read_session(tmp_path / "nope.json")


def test_rows_to_csv(tmp_path, five_rows):
    """AC-18：header＝REP_ROW_FIELDS（後面接頂層證據值）、5 列、list 用 ; 連接、counted 讀回 True。"""
    p = tmp_path / "out" / "t.csv"
    rows_to_csv(five_rows, p)
    lines = p.read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    assert header[:18] == list(REP_ROW_FIELDS[:18])  # 期中 18 欄
    i = header.index("rule_checks")
    assert all(c.startswith("metrics.") for c in header[18:i])  # D13：metrics 展開成 metrics.<名>
    assert header[i + 1 :] == ["upper_arm_range_deg", "shoulder_shift_norm", "eccentric_sec"]
    assert len(lines) == 6
    df = pd.read_csv(p)
    assert list(df.columns) == header
    rc = json.loads(df["rule_checks"][0])  # 物件型的欄寫成 JSON
    assert [c["rule_id"] for c in rc][0] == "upper_arm_swing"
    assert df["counted"].tolist() == [True] * 5
    assert df["visible_joints"][0] == "right_shoulder;right_elbow;right_wrist;right_hip"
    flagged = five_rows[0]
    flagged.flags = ["trunk_swing", "upper_arm_swing"]
    rows_to_csv([flagged], p)
    assert pd.read_csv(p)["flags"][0] == "trunk_swing;upper_arm_swing"


# ---- form_checks → flags ----


def _event(exercise, values, side="right", **extra):
    window = [(i / 30, feats_for(exercise, v, side, **extra)) for i, v in enumerate(values)]
    return RepEvent(1, 0.0, window[-1][0], True, None, side, window)


def test_curl_trunk_swing_flag_by_degree_or_shift(curl_rules):
    vals = [170, 120, 60] + [60 + 3 * k for k in range(1, 35)]  # 下放 ≈ 1 s，不觸發 eccentric_fast
    ev = _event("bicep_curl", vals)
    for i, (_, f) in enumerate(ev.window):
        f["trunk_tilt"] = 2.0 + min(i, 4) * 3.0  # 範圍 12° > 10
    row = build_rep_row(ev, curl_rules, "bicep_curl", "side", 0.9)
    assert row.flags == ["trunk_swing"] and row.trunk_swing_deg == 12.0
    ev2 = _event("bicep_curl", vals)
    for i, (_, f) in enumerate(ev2.window):
        f["shoulder_mid_x_norm"] = 1.0 + 0.04 * min(i, 4)  # 位移 0.16 > 0.10
    assert build_rep_row(ev2, curl_rules, "bicep_curl", "side", 0.9).flags == ["trunk_swing"]
    plain = build_rep_row(_event("bicep_curl", vals), curl_rules, "bicep_curl", "side", 0.9)
    assert plain.flags == []


def test_curl_view_gates_checks(curl_rules):
    vals = [170, 60, 170]
    ev = _event("bicep_curl", vals, elbow_hip_dx_norm_right=0.5)
    assert "elbow_flare" in build_rep_row(ev, curl_rules, "bicep_curl", "front", 0.9).flags
    assert "elbow_flare" not in build_rep_row(ev, curl_rules, "bicep_curl", "side", 0.9).flags
    ev = _event("bicep_curl", vals)
    for i, (_, f) in enumerate(ev.window):
        f["upper_arm_angle_right"] = 10.0 + 20.0 * i  # 範圍 40 > 35
    assert "upper_arm_swing" in build_rep_row(ev, curl_rules, "bicep_curl", "34", 0.9).flags
    assert "upper_arm_swing" not in build_rep_row(ev, curl_rules, "bicep_curl", "front", 0.9).flags


def test_curl_eccentric_fast(curl_rules):
    slow = _event("bicep_curl", [170, 60, 60] + [60 + 3 * k for k in range(1, 35)])
    assert "eccentric_fast" not in build_rep_row(slow, curl_rules, "bicep_curl", "34", 0.9).flags
    fast = _event("bicep_curl", [170, 60, 60, 110, 160])  # 2 幀 ≈ 0.067 s
    assert "eccentric_fast" in build_rep_row(fast, curl_rules, "bicep_curl", "34", 0.9).flags


def test_squat_flags():
    rules = load_exercise("squat", EX)
    vals = [175, 140, 110, 140, 175]
    ev = _event("squat", vals)
    row = build_rep_row(ev, rules, "squat", "side", 0.9)
    assert row.flags == ["depth_shallow"]  # min_knee 110 > 100
    assert row.body_line_deg == 170.0 and row.min_knee == 110.0
    ev = _event("squat", [175, 90, 175], trunk_tilt=55.0, knee_dist_over_ankle_dist=0.6)
    side = build_rep_row(ev, rules, "squat", "side", 0.9).flags
    assert side == ["trunk_lean", "trunk_shin_parallel"]  # |55−20| = 35 > 15
    three_q = build_rep_row(ev, rules, "squat", "34", 0.9).flags
    assert three_q == ["trunk_lean", "trunk_shin_parallel"]  # 實測側拍也判 "34"（spec §6.1）
    front = build_rep_row(ev, rules, "squat", "front", 0.9).flags
    assert front == ["knee_valgus"]


def test_hip_rise_first_needs_duration():
    check = {"feature": "r", "op": ">", "value": 1.5, "min_duration_sec": 0.2}
    long_run = [(i / 30, 3.0) for i in range(10)]  # 0.3 s
    short_run = [(i / 30, 3.0 if i < 4 else 1.0) for i in range(10)]  # 0.1 s
    assert check_triggered(check, {"r": long_run})
    assert not check_triggered(check, {"r": short_run})


def test_hip_rise_first_from_window():
    rules = load_exercise("squat", EX)
    knee = [175, 150, 120, 95] + [100 + 8 * k for k in range(1, 10)]
    ev = _event("squat", knee)
    for i, (_, f) in enumerate(ev.window):
        if i >= 3:  # 上升段：髖每幀升 0.05、肩只升 0.01
            f["hip_y_norm"] = 2.0 - 0.05 * (i - 3)
            f["shoulder_y_norm"] = 1.0 - 0.01 * (i - 3)
    assert "hip_rise_first" in build_rep_row(ev, rules, "squat", "side", 0.9).flags
