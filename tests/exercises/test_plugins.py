"""ROY-679 動作外掛：加動作只加資料夾；外掛缺東西載入時就報錯，不默默退回空特徵。"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from groundedcoach.exercises import list_exercises, load_plugin
from groundedcoach.schema import FramePose
from groundedcoach.vision.fake_pose import curl_keypoints
from tests.fixtures.counting.synth import curl_sequence

# 玩具動作：計次角度＝肩-肘-腕（借 FakeSinePose 的姿勢），每下回 min_elbow 與 toy_peak
TOY_FEATURES = """
from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, vals

JOINTS = ("shoulder", "elbow", "wrist")
COUNTER_JOINTS = ("shoulder", "elbow", "wrist")
CONCENTRIC = "decreasing"


def frame_features(kp, px, h):
    return {f"toy_angle_{s}": h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist") for s in SIDES}


def rep_features(window, side, rules):
    return {
        "min_elbow": min_of(vals(window, f"toy_angle_{side}")),
        "toy_peak": max_of(vals(window, f"toy_angle_{side}")),
    }
"""


def toy_rules() -> dict:
    rules = json.loads((EXERCISES_DIR / "bicep_curl" / "rules.json").read_text(encoding="utf-8"))
    rules["exercise"] = "toy_raise"
    rules["counter"]["feature"] = "toy_angle"
    rules["form_checks"] = [
        {
            "id": "toy_peak_low",
            "feature": "toy_peak",
            "op": "<",
            "value": 175,
            "message": {"zh": "玩具：手沒伸直", "en": "toy: arm not straight"},
            "required_joints": ["shoulder", "elbow", "wrist"],
            "required_view": ["side"],
            "source": "https://example.org/toy",
            "value_status": "proposed",
        }
    ]
    rules["unobservable"] = []
    return rules


def write_plugin(root: Path, name: str, *, rules: dict | None = None, features: str | None = None):
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    if rules is not None:
        (d / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
    if features is not None:
        (d / "features.py").write_text(textwrap.dedent(features), encoding="utf-8")
    return d


@pytest.fixture
def toy_dir(tmp_path, monkeypatch) -> Path:
    write_plugin(tmp_path, "toy_raise", rules=toy_rules(), features=TOY_FEATURES)
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    return tmp_path


def test_builtin_plugins_load():
    assert list_exercises(EXERCISES_DIR) == [
        "bent_over_row",
        "bicep_curl",
        "goblet_squat",
        "lateral_raise",
        "lunge",
        "shoulder_press",
        "squat",
        "wall_push_up",
    ]
    curl = load_plugin("bicep_curl", EXERCISES_DIR)
    assert curl.joints == ("shoulder", "elbow", "wrist", "hip")
    assert curl.counter_joints == ("shoulder", "elbow", "wrist")
    assert curl.concentric == "decreasing"
    assert curl.rules.exercise == "bicep_curl"
    squat = load_plugin("squat", EXERCISES_DIR)
    assert squat.joints == ("shoulder", "hip", "knee", "ankle")
    assert squat.counter_joints == ("hip", "knee", "ankle")
    assert squat.concentric == "increasing"


def test_new_exercise_is_just_a_folder(toy_dir):
    """驗收 2：暫存資料夾放 toy_raise/rules.json＋features.py，不改既有檔就能載入、算出 rep row。"""
    assert list_exercises() == ["toy_raise"]
    plugin = load_plugin("toy_raise")
    assert plugin.folder == toy_dir / "toy_raise" and plugin.rules.exercise == "toy_raise"
    # 套件內的資料夾沒動
    assert list_exercises(EXERCISES_DIR) == [
        "bent_over_row",
        "bicep_curl",
        "goblet_squat",
        "lateral_raise",
        "lunge",
        "shoulder_press",
        "squat",
        "wall_push_up",
    ]

    rules = load_exercise("toy_raise", toy_dir)
    counter = RepCounter(rules)
    events = []
    for k, (t, deg) in enumerate(curl_sequence(2, 30, 40, 170, 2.0)):
        pose = FramePose(k, t, curl_keypoints(deg), frame_w=192, frame_h=192)
        feats = frame_features(pose, "toy_raise", float(rules.counter["conf_min"]))
        assert set(feats) >= {"toy_angle_left", "trunk_tilt", "conf_mean", "side_conf_left"}
        value, side = counter_feature(feats, rules)
        ev = counter.update(t, value, side, feats)
        if ev is not None:
            events.append(ev)
    assert [e.counted for e in events] == [True, True]

    row = build_rep_row(events[0], rules, "toy_raise", "side", 0.9)
    assert row.exercise == "toy_raise" and row.counted
    assert row.min_elbow == pytest.approx(40.0, abs=0.5)  # 外掛回了同名鍵 ⇒ 填
    assert row.max_elbow is None and row.min_knee is None  # 沒回 ⇒ None
    assert row.trunk_swing_deg == 0.0 and row.keypoint_conf == pytest.approx(0.9)  # 引擎的共用欄
    assert row.visible_joints == ["left_shoulder", "left_elbow", "left_wrist"]  # 照外掛的 JOINTS
    assert row.flags == ["toy_peak_low"]  # form_check 的 feature 對到外掛 rep_features 的鍵
    assert build_rep_row(events[0], rules, "toy_raise", "front", 0.9).flags == []


@pytest.mark.parametrize(
    ("old", "new", "missing"),
    [
        ("def frame_features(", "def _frame_features(", "frame_features"),
        ("\nJOINTS = ", "\n_JOINTS = ", "JOINTS"),
        ("\nCOUNTER_JOINTS = ", "\n_COUNTER_JOINTS = ", "COUNTER_JOINTS"),
        ("\nCONCENTRIC = ", "\n_CONCENTRIC = ", "CONCENTRIC"),
        ("def rep_features(", "def _rep_features(", "rep_features"),
    ],
)
def test_plugin_missing_attr_fails_at_load(tmp_path, old, new, missing):
    """驗收 4：缺 frame_features 或 JOINTS（或其他必要名稱）⇒ 載入時 GCError，指出資料夾與缺什麼。"""
    assert TOY_FEATURES.count(old) == 1
    src = TOY_FEATURES.replace(old, new)
    folder = write_plugin(tmp_path, "toy_raise", rules=toy_rules(), features=src)
    with pytest.raises(GCError) as e:
        load_plugin("toy_raise", tmp_path)
    msg = str(e.value)
    assert str(folder) in msg and msg.endswith(f"features.py missing {missing}"), msg


def test_rules_without_features_fails_loudly(tmp_path, monkeypatch):
    """驗收 4：只有 rules.json、沒有 features.py ⇒ 報錯，不默默退回空特徵（引擎入口也一樣）。"""
    folder = write_plugin(tmp_path, "toy_raise", rules=toy_rules())
    with pytest.raises(GCError, match=r"missing features\.py") as e:
        load_plugin("toy_raise", tmp_path)
    assert str(folder) in str(e.value)
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    assert list_exercises() == ["toy_raise"]  # 列得出來，載入才報錯（不藏起來）
    pose = FramePose(0, 0.0, curl_keypoints(90.0), frame_w=192, frame_h=192)
    with pytest.raises(GCError, match=r"missing features\.py"):
        frame_features(pose, "toy_raise", 0.3)


def test_features_without_rules_fails(tmp_path):
    folder = write_plugin(tmp_path, "toy_raise", features=TOY_FEATURES)
    with pytest.raises(GCError, match=r"missing rules\.json") as e:
        load_plugin("toy_raise", tmp_path)
    assert str(folder) in str(e.value)


def test_unknown_exercise_fails(tmp_path):
    with pytest.raises(GCError, match="unknown exercise: nope"):
        load_plugin("nope", tmp_path)


@pytest.mark.parametrize("bad_id", ["../squat", "squat/..", "..", ".", "", "a b", "a\\b"])
def test_exercise_id_must_be_a_plain_name(bad_id):
    """features.py 會被執行，id 不能帶路徑。"""
    with pytest.raises(GCError, match="invalid exercise id"):
        load_plugin(bad_id, EXERCISES_DIR)


@pytest.mark.parametrize(
    ("old", "new", "expect"),
    [
        ('CONCENTRIC = "decreasing"', 'CONCENTRIC = "down"', "CONCENTRIC 'down' not in"),
        ('\nJOINTS = ("shoulder", "elbow", "wrist")', '\nJOINTS = ("shoulder", "toe")', "toe"),
        ('\nJOINTS = ("shoulder", "elbow", "wrist")', '\nJOINTS = "elbow"', "non-empty tuple"),
        ('COUNTER_JOINTS = ("shoulder", "elbow", "wrist")', "COUNTER_JOINTS = ()", "non-empty"),
        ("def frame_features(", "frame_features = 1\ndef _ff(", "must be a function"),
        ("\nJOINTS = ", "\nimport no_such_module_roy679\nJOINTS = ", "failed to load"),
    ],
)
def test_bad_plugin_values_fail_at_load(tmp_path, old, new, expect):
    assert TOY_FEATURES.count(old) == 1
    src = TOY_FEATURES.replace(old, new)
    folder = write_plugin(tmp_path, "toy_raise", rules=toy_rules(), features=src)
    with pytest.raises(GCError) as e:
        load_plugin("toy_raise", tmp_path)
    assert str(folder) in str(e.value) and expect in str(e.value), str(e.value)


def test_engine_keys_win_over_plugin_keys(tmp_path, monkeypatch):
    """引擎的鍵（trunk_tilt、conf_mean…）由引擎填；外掛回同名鍵會被蓋掉。"""
    src = TOY_FEATURES.replace(
        '    return {f"toy_angle_{s}"',
        '    return {"trunk_tilt": -1.0, "conf_mean": -1.0} | {f"toy_angle_{s}"',
    )
    write_plugin(tmp_path, "toy_raise", rules=toy_rules(), features=src)
    monkeypatch.setenv("GC_EXERCISES_DIR", str(tmp_path))
    f = frame_features(FramePose(0, 0.0, curl_keypoints(90.0), 192, 192), "toy_raise", 0.3)
    assert f["trunk_tilt"] != -1.0 and f["conf_mean"] == pytest.approx(0.9)
    assert np.isclose(f["toy_angle_left"], 90.0)


def test_exercises_dir_is_passed_through(tmp_path, monkeypatch):
    """呼叫端給的 exercises_dir（例 Settings.exercises_dir）一路傳到外掛，不靠 GC_EXERCISES_DIR。"""
    write_plugin(tmp_path, "toy_raise", rules=toy_rules(), features=TOY_FEATURES)
    monkeypatch.delenv("GC_EXERCISES_DIR", raising=False)
    rules = load_exercise("toy_raise", tmp_path)
    pose = FramePose(0, 0.0, curl_keypoints(90.0), frame_w=192, frame_h=192)
    with pytest.raises(GCError, match="unknown exercise: toy_raise"):
        frame_features(pose, "toy_raise", 0.3)  # 沒給就找預設資料夾
    counter = RepCounter(rules)
    events = []
    for k, (t, deg) in enumerate(curl_sequence(1, 30, 40, 170, 2.0)):
        pose = FramePose(k, t, curl_keypoints(deg), frame_w=192, frame_h=192)
        feats = frame_features(pose, "toy_raise", 0.3, exercises_dir=tmp_path)
        ev = counter.update(t, *counter_feature(feats, rules), feats)
        if ev is not None:
            events.append(ev)
    row = build_rep_row(events[0], rules, "toy_raise", "side", 0.9, exercises_dir=tmp_path)
    assert row.counted and row.flags == ["toy_peak_low"]


def test_relative_exercises_dir_follows_cwd(tmp_path, monkeypatch):
    """GC_EXERCISES_DIR 是相對路徑時，換了 cwd 就載入新 cwd 底下的外掛（cache 用絕對路徑）。"""
    for name, joints in (("a", '("shoulder", "elbow")'), ("b", '("shoulder", "wrist")')):
        src = TOY_FEATURES.replace(
            '\nJOINTS = ("shoulder", "elbow", "wrist")', f"\nJOINTS = {joints}"
        )
        write_plugin(tmp_path / name / "ex", "toy_raise", rules=toy_rules(), features=src)
    monkeypatch.setenv("GC_EXERCISES_DIR", "ex")
    monkeypatch.chdir(tmp_path / "a")
    assert load_plugin("toy_raise").joints == ("shoulder", "elbow")
    monkeypatch.chdir(tmp_path / "b")
    assert load_plugin("toy_raise").joints == ("shoulder", "wrist")
