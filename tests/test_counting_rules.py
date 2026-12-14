"""AC-16 規則檔齊全、門檻照 spec §5 門檻表、有來源。"""

import json
import re

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import list_exercises, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.schema import COUNTER_FIELDS, FORM_CHECK_FIELDS, VALUE_STATUS

EX = EXERCISES_DIR
POSE_TRAINER = "https://arxiv.org/abs/2006.11718"
ACE_SQUAT = "https://www.acefitness.org/resources/everyone/exercise-library/135/bodyweight-squat/"
JOSPT = "https://pubmed.ncbi.nlm.nih.gov/29895235/"


def test_list_exercises():
    assert list_exercises(EX) == [
        "bent_over_row",
        "bicep_curl",
        "goblet_squat",
        "lateral_raise",
        "lunge",
        "shoulder_press",
        "squat",
        "wall_push_up",
    ]


def test_curl_thresholds_match_table():
    r = load_exercise("bicep_curl", EX)
    assert (r.counter["enter_threshold"], r.counter["exit_threshold"]) == (70, 150)
    assert [(f["id"], f["value"], f["value_status"]) for f in r.form_checks] == [
        ("upper_arm_swing", 35, "source"),
        ("trunk_swing", 10, "proposed"),
        ("elbow_flare", 0.35, "proposed"),
        ("eccentric_fast", 0.8, "proposed"),
    ]
    by_id = {f["id"]: f for f in r.form_checks}
    assert by_id["trunk_swing"]["or"] == [
        {"feature": "shoulder_shift_norm", "op": ">", "value": 0.10}
    ]
    assert by_id["elbow_flare"]["required_view"] == ["front"]
    assert all(f["source"] == POSE_TRAINER for f in r.form_checks)
    assert r.unobservable == ["wrist_flexion", "grip_type", "scapular_elevation_detail", "load_kg"]


def test_squat_thresholds_match_table():
    r = load_exercise("squat", EX)
    assert (r.counter["enter_threshold"], r.counter["exit_threshold"]) == (130, 150)
    got = {f["id"]: (f["value"], f["value_status"]) for f in r.form_checks}
    assert got == {
        "depth_shallow": (100, "proposed"),
        "trunk_lean": (50, "proposed"),
        "trunk_shin_parallel": (15, "proposed"),
        "hip_rise_first": (1.5, "proposed"),
        "knee_valgus": (0.8, "proposed"),
    }
    by_id = {f["id"]: f for f in r.form_checks}
    assert by_id["knee_valgus"]["required_view"] == ["front"]
    assert by_id["knee_valgus"]["source"] == JOSPT
    assert by_id["hip_rise_first"]["min_duration_sec"] == 0.2
    assert {by_id[k]["source"] for k in got if k != "knee_valgus"} == {ACE_SQUAT}
    for k in ("spine_flexion", "lower_back_rounding"):
        assert k in r.unobservable


@pytest.mark.parametrize(
    "name", ["bent_over_row", "bicep_curl", "goblet_squat", "lunge", "squat", "wall_push_up"]
)
def test_every_file_complete(name):
    d = json.loads((EX / name / "rules.json").read_text(encoding="utf-8"))
    assert set(COUNTER_FIELDS) <= set(d["counter"])
    c = d["counter"]
    assert (c["conf_min"], c["pause_sec"], c["max_invisible_ratio"]) == (0.3, 1.5, 0.3)
    assert c["direction"] == "down_then_up" and c["mode"] == "hysteresis"
    for f in d["form_checks"]:
        assert set(FORM_CHECK_FIELDS) <= set(f)
        assert f["source"].startswith("http")
        assert f["value_status"] in VALUE_STATUS
        assert {"zh", "en"} <= set(f["message"])


@pytest.mark.parametrize(
    "name",
    [
        "bent_over_row",
        "bicep_curl",
        "goblet_squat",
        "lunge",
        "shoulder_press",
        "squat",
        "wall_push_up",
    ],
)
def test_required_view_front_or_side_and_34(name):
    """下游只分 front／非 front，實測側拍會判 "34"：非 front 的檢查必須同時含 side 與 34。"""
    d = json.loads((EX / name / "rules.json").read_text(encoding="utf-8"))
    for f in d["form_checks"]:
        rv = f["required_view"]
        assert rv == ["front"] or {"side", "34"} <= set(rv), (f["id"], rv)


def _write(tmp_path, data, name="bad"):
    (tmp_path / name).mkdir()
    (tmp_path / name / "rules.json").write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


def _curl():
    return json.loads((EX / "bicep_curl" / "rules.json").read_text(encoding="utf-8"))


def test_missing_source_lists_field(tmp_path):
    d = _curl()
    del d["form_checks"][0]["source"]
    with pytest.raises(GCError, match=r"form_checks\[0\]\(upper_arm_swing\) missing source"):
        load_exercise("bad", _write(tmp_path, d))


def test_bad_value_status_and_counter_key(tmp_path):
    d = _curl()
    d["form_checks"][1]["value_status"] = "guessed"
    del d["counter"]["pause_sec"]
    del d["counter"]["side_policy"]
    with pytest.raises(GCError) as ei:
        load_exercise("bad", _write(tmp_path, d))
    msg = str(ei.value)
    assert "value_status 'guessed'" in msg
    assert "counter missing side_policy" in msg and "counter missing pause_sec" in msg


def test_extra_keys_allowed(tmp_path):
    d = _curl()
    d["notes"] = "extra"
    d["counter"]["extra"] = 1
    assert load_exercise("bad", _write(tmp_path, d)).exercise == "bicep_curl"


def test_unobservable_keywords_are_read_and_checked(tmp_path):
    """選填 unobservable_keywords（代號 → 關鍵字，Verifier C2 用；ROY-785 PR5a）：讀進 ExerciseRules，
    沒寫是空的；不是物件、關鍵字不是非空字串的清單、代號不在 unobservable（多半是打錯字）都擋。"""
    assert load_exercise("bicep_curl", EX).unobservable_keywords == {}
    d = _curl()
    d["unobservable_keywords"] = {"grip_type": ["grip width", "握距"]}
    rules = load_exercise("bad", _write(tmp_path, d))
    assert rules.unobservable_keywords == {"grip_type": ["grip width", "握距"]}
    not_a_list = "unobservable_keywords.grip_type must be a list of non-empty strings"
    cases = [
        (["grip"], "unobservable_keywords must be an object"),
        ({"grip_type": "grip"}, not_a_list),
        ({"grip_type": ["", "握距"]}, not_a_list),
        ({"grip_type": [3]}, not_a_list),
        ({"grip_typo": ["grip"]}, "unobservable_keywords.grip_typo is not in unobservable"),
    ]
    for i, (bad, needle) in enumerate(cases):
        d["unobservable_keywords"] = bad
        with pytest.raises(GCError, match=re.escape(needle)):
            load_exercise(f"bad{i}", _write(tmp_path, d, f"bad{i}"))


def test_unknown_exercise_message(tmp_path):
    with pytest.raises(GCError, match=r"unknown exercise: squat2 \(looked in .*squat2/rules\.json"):
        load_exercise("squat2", tmp_path)
