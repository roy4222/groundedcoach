"""ROY-714：彎舉的 trunk_swing、elbow_flare 每個姿勢後端各一組門檻。

校正值只寫 calibration.json，rules.json 不動（PM 12/11）。分析時依 session.model.pose
（例 mediapipe_full）換成那個後端的門檻；還沒校正前，換完的門檻和 rules.json 一樣。
"""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.analysis.frame_processor import FrameProcessor
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT, Settings
from groundedcoach.counting.calibration import (
    CALIBRATION_FILE,
    apply_backend,
    backend_key,
    load_calibration,
    rules_for_backend,
    rules_for_session,
    validate_calibration,
)
from groundedcoach.counting.rep_table import check_triggered
from groundedcoach.counting.rules import list_exercises, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import PoseSettings
from tests.test_pipeline import make_synthetic_video

EX = "bicep_curl"
PER_BACKEND = ("trunk_swing", "elbow_flare")  # 這張票分後端的兩條
BACKENDS = ("mediapipe", "movenet")
POSES = ("mediapipe_full", "mediapipe_heavy", "movenet_thunder", "movenet_lightning")


def _repo_cal() -> dict:
    return json.loads((EXERCISES_DIR / EX / CALIBRATION_FILE).read_text(encoding="utf-8"))


@pytest.fixture
def rules():
    return load_exercise(EX, EXERCISES_DIR)


def _problems(cal: dict, rules) -> list[str]:
    return validate_calibration(cal, rules, f"{EX}/{CALIBRATION_FILE}")


def _cal_with(**entries) -> dict:
    """repo 的 calibration.json，把 by_backend 換成給的（鍵＝規則 id）。"""
    cal = _repo_cal()
    for rec in cal["rules"]:
        if rec["rule_id"] in entries:
            rec["by_backend"] = entries[rec["rule_id"]]
    return cal


def _fc(rules, rule_id: str) -> dict:
    return next(fc for fc in rules.form_checks if fc["id"] == rule_id)


# ---- repo 裡的檔 ----


def test_repo_calibration_files_pass_the_check():
    """每個有 calibration.json 的動作資料夾都要和自己的 rules.json 對得上。"""
    for name in list_exercises(EXERCISES_DIR):
        r = load_exercise(name, EXERCISES_DIR)
        load_calibration(r, EXERCISES_DIR)  # 不合格就 GCError


def test_curl_record_has_one_threshold_set_per_backend(rules):
    cal = _repo_cal()
    assert not _problems(cal, rules)
    recs = {r["rule_id"]: r for r in cal["rules"]}
    assert list(recs) == [fc["id"] for fc in rules.form_checks]
    for rule_id in PER_BACKEND:
        assert recs[rule_id]["calibrated"] is None
        assert sorted(recs[rule_id]["by_backend"]) == sorted(BACKENDS)
        for entry in recs[rule_id]["by_backend"].values():
            assert entry["value_status"] in ("proposed", "calibrated")
            if entry["value_status"] == "calibrated":
                assert entry["evidence"]
    for rule_id in set(recs) - set(PER_BACKEND):  # 其他兩條不分後端
        assert "by_backend" not in recs[rule_id]


def test_rules_json_keeps_the_proposed_values(rules):
    """PM 12/11：校正值不寫進 rules.json；這張票不動 rules.json。"""
    assert {fc["id"]: (fc["value"], fc["value_status"]) for fc in rules.form_checks} == {
        "upper_arm_swing": (35, "source"),
        "trunk_swing": (10, "proposed"),
        "elbow_flare": (0.35, "proposed"),
        "eccentric_fast": (0.8, "proposed"),
    }
    assert _fc(rules, "trunk_swing")["or"] == [
        {"feature": "shoulder_shift_norm", "op": ">", "value": 0.10}
    ]


@pytest.mark.parametrize("pose", (*POSES, "fake_sine", None))
def test_until_calibrated_every_backend_uses_the_rules_json_thresholds(rules, pose):
    """還是 proposed 的後端門檻＝提案值：換後端前後判斷完全一樣。"""
    eff = rules_for_backend(rules, pose, EXERCISES_DIR)
    for got, want in zip(eff.form_checks, rules.form_checks, strict=True):
        assert got["value"] == want["value"]
        assert [a["value"] for a in got.get("or", [])] == [a["value"] for a in want.get("or", [])]


@pytest.mark.parametrize("pose", (*POSES, "fake_sine", None))
def test_squat_record_is_only_a_record_and_changes_no_threshold(pose):
    """ROY-785：徒手深蹲的 calibration.json 每條都還沒校正、沒有 by_backend，分析時的規則和 rules.json 完全一樣。"""
    squat = load_exercise("squat", EXERCISES_DIR)
    cal = load_calibration(squat, EXERCISES_DIR)
    assert cal is not None
    assert [(r["rule_id"], r["proposed_value"], r["calibrated"]) for r in cal["rules"]] == [
        (fc["id"], fc["value"], None) for fc in squat.form_checks
    ]
    assert all("by_backend" not in r for r in cal["rules"])
    assert rules_for_backend(squat, pose, EXERCISES_DIR) is squat  # 沒有可換的就原樣回傳


# ---- 後端名 → by_backend 的鍵 ----


@pytest.mark.parametrize(
    ("pose", "key"),
    [
        ("mediapipe_full", "mediapipe"),
        ("mediapipe_heavy", "mediapipe"),
        ("movenet_thunder", "movenet"),
        ("movenet_lightning", "movenet"),
        ("mediapipe", "mediapipe"),
        ("fake_sine", None),
        ("mediapipeX_full", None),
        ("", None),
        (None, None),
    ],
)
def test_backend_key(pose, key):
    assert backend_key(pose, BACKENDS) == key


def test_backend_key_prefers_exact_then_longest_prefix():
    keys = ["mediapipe", "mediapipe_full", "movenet"]
    assert backend_key("mediapipe_full", keys) == "mediapipe_full"
    assert backend_key("mediapipe_full_v2", keys) == "mediapipe_full"
    assert backend_key("mediapipe_heavy", keys) == "mediapipe"


# ---- 換門檻 ----

CALIBRATED_MP = {
    "trunk_swing": {
        "mediapipe": {
            "value": 12,
            "or": [{"feature": "shoulder_shift_norm", "value": 0.14}],
            "value_status": "calibrated",
            "evidence": "experiments/001_curl_backend_thresholds/RESULT.md（測試用）",
            "n": 24,
        },
        "movenet": {
            "value": 10,
            "or": [{"feature": "shoulder_shift_norm", "value": 0.18}],
            "value_status": "calibrated",
            "evidence": "測試用",
            "n": 20,
        },
    },
    "elbow_flare": {
        "mediapipe": {
            "value": 0.30,
            "value_status": "calibrated",
            "evidence": "測試用",
            "n": 31,
        },
        "movenet": {"value": 0.35, "value_status": "proposed", "evidence": None},
    },
}


def test_apply_backend_swaps_only_that_backends_thresholds(rules):
    cal = _cal_with(**CALIBRATED_MP)
    assert not _problems(cal, rules)
    before = copy.deepcopy(rules.form_checks)
    mp = apply_backend(rules, cal, "mediapipe_full")
    mn = apply_backend(rules, cal, "movenet_thunder")
    assert rules.form_checks == before  # 傳進來的那份不動
    assert (_fc(mp, "trunk_swing")["value"], _fc(mp, "trunk_swing")["or"][0]["value"]) == (12, 0.14)
    assert (_fc(mn, "trunk_swing")["value"], _fc(mn, "trunk_swing")["or"][0]["value"]) == (10, 0.18)
    assert _fc(mp, "elbow_flare")["value"] == 0.30
    assert _fc(mn, "elbow_flare")["value"] == 0.35
    assert _fc(mp, "elbow_flare")["value_status"] == "calibrated"
    assert _fc(mn, "elbow_flare")["value_status"] == "proposed"
    # 其他欄位照 rules.json；不分後端的兩條原樣
    assert _fc(mp, "trunk_swing")["or"][0]["feature"] == "shoulder_shift_norm"
    assert _fc(mp, "trunk_swing")["message"] == _fc(rules, "trunk_swing")["message"]
    for rule_id in ("upper_arm_swing", "eccentric_fast"):
        assert _fc(mp, rule_id) == _fc(rules, rule_id)
    # 沒有這個後端的門檻（假後端）⇒ rules.json
    assert apply_backend(rules, cal, "fake_sine") is rules
    assert apply_backend(rules, None, "mediapipe_full") is rules


def test_same_rep_is_judged_with_each_backends_threshold(rules):
    """同一組每下特徵：MediaPipe 門檻 0.30 觸發 elbow_flare，MoveNet 0.35 不觸發。"""
    cal = _cal_with(**CALIBRATED_MP)
    feats = {"elbow_hip_dx_norm_max": 0.32, "trunk_swing_deg": 4.0, "shoulder_shift_norm": 0.16}
    mp = apply_backend(rules, cal, "mediapipe_full")
    mn = apply_backend(rules, cal, "movenet_thunder")
    assert check_triggered(_fc(mp, "elbow_flare"), feats)
    assert not check_triggered(_fc(mn, "elbow_flare"), feats)
    # trunk_swing 走 or 那支：MediaPipe 0.14 觸發，MoveNet 0.18 不觸發
    assert check_triggered(_fc(mp, "trunk_swing"), feats)
    assert not check_triggered(_fc(mn, "trunk_swing"), feats)
    assert check_triggered(_fc(rules, "trunk_swing"), feats)  # rules.json 的 0.10 會觸發


# ---- 不合格的紀錄要擋 ----


def _mp(**over) -> dict:
    entry = {"value": 0.3, "value_status": "proposed", "evidence": None}
    entry.update(over)
    return entry


def _trunk(**over) -> dict:
    entry = {
        "value": 10,
        "or": [{"feature": "shoulder_shift_norm", "value": 0.1}],
        "value_status": "proposed",
        "evidence": None,
    }
    entry.update(over)
    return entry


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda c: c.update(rules_version="0.0.9"), "rules_version"),
        (lambda c: c.update(exercise="squat"), "exercise"),
        (lambda c: c["rules"].reverse(), "rule_ids"),
        (lambda c: c["rules"].pop(), "rule_ids"),
        (lambda c: c.update(rules={}), "rules must be a list"),
        # 校正值寫進 rules.json（proposed_value 對不上）
        (lambda c: c["rules"][2].update(proposed_value=0.30), "proposed_value"),
        (lambda c: c["rules"][0].update(calibrated={"value": "35"}), "calibrated must be null"),
        (lambda c: c["rules"][2].update(by_backend={}), "non-empty object"),
        (lambda c: c["rules"][2].update(by_backend={"MediaPipe": _mp()}), "must match"),
        # 審查建議 a：鍵打錯字（對不到任何後端）要報錯，不能默默用回 rules.json 的門檻
        (
            lambda c: c["rules"][2].update(by_backend={"mediapip": _mp(value=0.5)}),
            "not a known pose backend",
        ),
        (
            lambda c: c["rules"][2].update(by_backend={"mediapipe_ful": _mp(value=0.5)}),
            "not a known pose backend",
        ),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": 0.3}), "must be an object"),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(value="0.3")}), "finite"),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(value=True)}), "finite"),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(value=math.nan)}), "finite"),
        (
            lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(value_status="source")}),
            "value_status",
        ),
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": _mp(value_status="calibrated")}
            ),
            "evidence is required",
        ),
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": _mp(value_status="calibrated", evidence=" ")}
            ),
            "evidence is required",
        ),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(evidence=3)}), "evidence"),
        # PM 12/11：分母不到 20 不標 calibrated
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": _mp(value_status="calibrated", evidence="e", n=8)}
            ),
            "n must be an integer >= 20",
        ),
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": _mp(value_status="calibrated", evidence="e")}
            ),
            "n must be an integer >= 20",
        ),
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": _mp(value_status="calibrated", evidence="e", n=20.0)}
            ),
            "n must be an integer >= 20",
        ),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(n=-1)}), "non-negative"),
        (lambda c: c["rules"][2].update(by_backend={"mediapipe": _mp(n=True)}), "non-negative"),
        (
            lambda c: c["rules"][2].update(
                by_backend={"mediapipe": {**_mp(), "or": [{"feature": "x", "value": 1}]}}
            ),
            "no or-conditions",
        ),
        (lambda c: c["rules"][1].update(by_backend={"mediapipe": _mp()}), "must list 1"),
        (
            lambda c: c["rules"][1].update(by_backend={"mediapipe": {**_trunk(), "or": []}}),
            "must list 1",
        ),
        (
            lambda c: c["rules"][1].update(
                by_backend={"mediapipe": _trunk(**{"or": [{"feature": "x", "value": 0.1}]})}
            ),
            "or[0].feature",
        ),
        (
            lambda c: c["rules"][1].update(
                by_backend={"mediapipe": _trunk(**{"or": [{"feature": "shoulder_shift_norm"}]})}
            ),
            "or[0].value",
        ),
    ],
)
def test_bad_records_are_rejected(rules, mutate, needle):
    cal = _repo_cal()
    mutate(cal)
    problems = _problems(cal, rules)
    assert problems and any(needle in p for p in problems), problems


def test_small_sample_may_change_the_value_but_stays_proposed(rules):
    """PM 12/11：只有 8 下，門檻可以改，但狀態維持 proposed（n 可記可不記）。"""
    cal = _repo_cal()
    cal["rules"][2]["by_backend"]["mediapipe"] = _mp(value=0.30, n=8, evidence="8 下，樣本不足")
    assert not _problems(cal, rules)
    eff = apply_backend(rules, cal, "mediapipe_full")
    assert (_fc(eff, "elbow_flare")["value"], _fc(eff, "elbow_flare")["value_status"]) == (
        0.30,
        "proposed",
    )


def test_source_rule_cannot_be_split_per_backend(rules):
    """upper_arm_swing 的 35 度是論文給的（source）：不分後端，免得被改標成 proposed。"""
    cal = _repo_cal()
    cal["rules"][0]["by_backend"] = {"mediapipe": {**_mp(), "value": 35}}
    assert any("comes from the source" in p for p in _problems(cal, rules))


def test_rules_json_or_conditions_must_be_objects(rules):
    """rules.json 的 or 有非物件時要回問題，不能等到換門檻才 ValueError。"""
    broken = copy.deepcopy(rules)
    _fc(broken, "trunk_swing")["or"].append(None)
    problems = _problems(_repo_cal(), broken)
    assert any("must be an object" in p for p in problems), problems


def test_top_level_must_be_an_object(rules):
    assert _problems([], rules) == [f"{EX}/{CALIBRATION_FILE}: top level must be an object"]


def _copy_exercise(root: Path, cal: dict | str | None) -> Path:
    d = root / EX
    d.mkdir(parents=True)
    shutil.copy(EXERCISES_DIR / EX / "rules.json", d / "rules.json")
    shutil.copy(EXERCISES_DIR / EX / "features.py", d / "features.py")
    if cal is not None:
        text = cal if isinstance(cal, str) else json.dumps(cal, ensure_ascii=False)
        (d / CALIBRATION_FILE).write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    "session",
    [{}, {"model": None}, {"model": {"pose": 123}}, None],
    ids=["no_model", "model_null", "pose_not_str", "not_a_dict"],
)
def test_rules_for_session_odd_sessions_use_rules_json(tmp_path, rules, session):
    cal = _repo_cal()
    cal["rules"][1]["by_backend"]["mediapipe"]["value"] = 15
    root = _copy_exercise(tmp_path, cal)
    assert rules_for_session(rules, session, root) is rules
    swapped = rules_for_session(rules, {"model": {"pose": "mediapipe_full"}}, root)
    assert _fc(swapped, "trunk_swing")["value"] == 15


def test_load_calibration_missing_file_means_rules_json(tmp_path, rules):
    root = _copy_exercise(tmp_path, None)
    assert load_calibration(rules, root) is None
    assert rules_for_backend(rules, "mediapipe_full", root) is rules


def test_load_calibration_bad_file_is_a_one_line_gcerror(tmp_path, rules):
    root = _copy_exercise(tmp_path / "a", "{not json")
    with pytest.raises(GCError, match=r"invalid calibration file bicep_curl/calibration\.json"):
        load_calibration(rules, root)
    (root / EX / CALIBRATION_FILE).write_bytes('{"exercise": "彎舉"}'.encode("cp950"))
    with pytest.raises(GCError, match="not UTF-8"):
        load_calibration(rules, root)
    cal = _repo_cal()
    cal["rules_version"] = "9.9.9"
    root = _copy_exercise(tmp_path / "b", cal)
    with pytest.raises(GCError, match="rules_version '9.9.9'") as e:
        load_calibration(rules, root)
    assert str(tmp_path) not in str(e.value)  # 訊息不帶主機路徑


# ---- 接上分析流程 ----


@pytest.fixture
def synthetic(tmp_path) -> Path:
    return make_synthetic_video(tmp_path / "synthetic.mp4")


def _analyze(video: Path, tmp_path: Path, exercises_dir: Path):
    s = Settings(
        data_dir=tmp_path,
        runs_dir=tmp_path / "runs",
        pose_model="fake",
        exercises_dir=exercises_dir,
    )
    return analyze_video(video, EX, settings=s)


def test_analyze_video_uses_the_backends_thresholds(synthetic, tmp_path):
    """同一支片、同一個假後端：calibration.json 給假後端門檻前後，旗標跟著門檻變。"""
    plain = _analyze(synthetic, tmp_path, _copy_exercise(tmp_path / "plain", _repo_cal()))
    assert plain.session["model"]["pose"] == "fake_sine"
    trunk = [["trunk_swing" in r.flags] for r in plain.rows]
    assert trunk == [[False]] * 5  # 假姿勢軀幹不動：不觸發
    # 假後端的 trunk_swing 門檻設成 -1（任何擺幅都觸發），只動 calibration.json
    entry = _trunk(value=-1, **{"or": [{"feature": "shoulder_shift_norm", "value": -1}]})
    cal = _repo_cal()
    cal["rules"][1]["by_backend"]["fake"] = entry
    tuned = _analyze(synthetic, tmp_path, _copy_exercise(tmp_path / "tuned", cal))
    assert [["trunk_swing" in r.flags] for r in tuned.rows] == [[True]] * 5
    # 只多了 trunk_swing：其他旗標和每下的數值都一樣
    assert [[f for f in r.flags if f != "trunk_swing"] for r in tuned.rows] == [
        r.flags for r in plain.rows
    ]
    assert [r.trunk_swing_deg for r in tuned.rows] == [r.trunk_swing_deg for r in plain.rows]
    # 別的後端的門檻不影響假後端
    cal["rules"][1]["by_backend"].pop("fake")
    cal["rules"][1]["by_backend"]["mediapipe"] = entry
    other = _analyze(synthetic, tmp_path, _copy_exercise(tmp_path / "other", cal))
    assert [r.flags for r in other.rows] == [r.flags for r in plain.rows]


def test_analyze_video_stops_on_a_bad_calibration_file(synthetic, tmp_path):
    cal = _repo_cal()
    cal["rules"][2]["proposed_value"] = 0.30
    with pytest.raises(GCError, match="proposed_value"):
        _analyze(synthetic, tmp_path, _copy_exercise(tmp_path / "bad", cal))


def _gc(tmp_path: Path, exercises_dir: Path, video: Path):
    env = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "GC_DEBUG")}
    env.update(
        GC_RUNS_DIR=str(tmp_path / "runs"),
        GC_POSE_MODEL="fake",
        GC_ENV_FILE="/nonexistent",
        GC_EXERCISES_DIR=str(exercises_dir),
    )
    return subprocess.run(
        [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video), "--exercise", EX],
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_cli_bad_calibration_file_is_a_usage_error(synthetic, tmp_path):
    """gc analyze：校正紀錄不合格 ⇒ 一行錯誤、結束碼 2（和規則檔壞掉一樣），不出 traceback。"""
    cal = _repo_cal()
    cal["rules"][1]["by_backend"]["movenet"]["value_status"] = "calibrated"  # 沒附 evidence
    p = _gc(tmp_path, _copy_exercise(tmp_path / "bad", cal), synthetic)
    assert p.returncode == 2, p.stderr
    err = [ln for ln in p.stderr.splitlines() if ln.strip() and "onnxruntime" not in ln]
    assert len(err) == 1 and "evidence is required" in err[0], p.stderr
    assert "Traceback" not in p.stderr
    good = _gc(tmp_path, _copy_exercise(tmp_path / "good", _repo_cal()), synthetic)
    assert good.returncode == 0, good.stderr
    assert good.stdout.startswith("reps_counted=5 ")


def test_frame_processor_uses_the_backends_thresholds(tmp_path):
    """上傳和即時共用 FrameProcessor（ROY-684）：換門檻在它裡面，即時模式也吃得到。"""
    cal = _repo_cal()
    cal["rules"][2]["by_backend"]["fake"] = _mp(value=0.2)
    root = _copy_exercise(tmp_path, cal)
    rules = load_exercise(EX, root)
    backend = make_backend("fake", settings=PoseSettings(base=Settings(), backend="fake"))
    try:
        proc = FrameProcessor(EX, rules, backend, exercises_dir=root)
    finally:
        backend.close()
    assert _fc(proc.rules, "elbow_flare")["value"] == 0.2
    assert _fc(rules, "elbow_flare")["value"] == 0.35  # 傳進來的那份不動


# ---- 審查第 1 輪必修 1：X2（已合併）寫回的檔要讀得進來 ----


def test_calibrated_and_by_backend_can_coexist_and_by_backend_wins(rules):
    """X2 只換 calibrated、保留 by_backend；兩者並存合法，分析時以 by_backend 為準。"""
    cal = _repo_cal()
    cal["rules"][2]["calibrated"] = {"value": 0.4, "value_status": "calibrated", "method": "X2"}
    assert not _problems(cal, rules)
    eff = apply_backend(rules, cal, "mediapipe_full")
    assert _fc(eff, "elbow_flare")["value"] == 0.35  # by_backend 的值，不是 calibrated 的 0.4
    assert apply_backend(rules, cal, "fake_sine") is rules  # 沒有這個後端 ⇒ rules.json，不吃 0.4


def _x2_run():
    """已合併的 X2 腳本（experiments/X2_rule_baseline/run.py），和它自己的測試一樣用路徑載入。"""
    import importlib.util

    name = "x2_run_for_calibration_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, REPO_ROOT / "experiments" / "X2_rule_baseline" / "run.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclass 要從 sys.modules 找得到模組
    spec.loader.exec_module(mod)
    return mod


def test_x2_write_calibration_output_still_loads(tmp_path):
    """彎舉資料夾的副本上跑 X2 的 write_calibration（elbow_flare、trunk_swing 都校到），
    再用 load_calibration 讀：不能拋錯，分析時仍用 by_backend 的門檻。"""
    run = _x2_run()
    root = _copy_exercise(tmp_path, _repo_cal())
    rules = load_exercise(EX, root)
    knobs = [
        {"key": "elbow_flare", "after": 0.4, "calibrated": True, "n_train_reps": 12},
        {"key": "trunk_swing", "after": 12, "calibrated": True, "n_train_reps": 14},
        {
            "key": "trunk_swing.or[0]",
            "after": 0.1,
            "calibrated": False,
            "n_train_reps": 3,
            "skipped": "only 3 train reps have this feature (< 10)",
        },
    ]
    path = root / EX / CALIBRATION_FILE
    run.write_calibration(path, EX, rules, run.calibration_records(rules, knobs))
    written = json.loads(path.read_text(encoding="utf-8"))
    by_id = {r["rule_id"]: r for r in written["rules"]}
    for rule_id in PER_BACKEND:  # 前提：X2 真的寫了 calibrated，也保留了 by_backend
        assert by_id[rule_id]["calibrated"] is not None and "by_backend" in by_id[rule_id]
    loaded = load_calibration(rules, root)  # 不拋錯
    assert loaded == written
    eff = rules_for_backend(rules, "mediapipe_full", root)
    assert _fc(eff, "elbow_flare")["value"] == 0.35
    assert _fc(eff, "trunk_swing")["value"] == 10


# ---- 審查第 1 輪必修 2：上傳流程的查核（60 Verify）用同一個後端的門檻 ----


def _verify_rules(monkeypatch, root: Path, session: dict):
    import importlib
    from types import SimpleNamespace

    monkeypatch.setenv("GC_EXERCISES_DIR", str(root))
    station = importlib.import_module("groundedcoach.agents.stations.60_verify")
    return station._rules(SimpleNamespace(data={}, exercise=EX), session)


def test_verify_station_uses_the_sessions_backend_thresholds(tmp_path, monkeypatch):
    """mediapipe 的 trunk_swing 改 15（proposed 可改值）；某一下 12 度沒觸發、句子放 did_well。
    查核用 rules.json 的 10 會判 contradicted；用後端的 15 才和計次的旗標一致。"""
    from groundedcoach.verifier.checks import CheckContext
    from groundedcoach.verifier.checks import c7_threshold as c7

    cal = _repo_cal()
    cal["rules"][1]["by_backend"]["mediapipe"]["value"] = 15
    root = _copy_exercise(tmp_path, cal)
    session = {
        "exercise": EX,
        "model": {"pose": "mediapipe_full", "onnx": None, "threads": 1},
        "reps": [{"rep": 1, "trunk_swing_deg": 12.0, "shoulder_shift_norm": 0.02, "flags": []}],
    }
    claim = {
        "type": "form",
        "rule_id": "trunk_swing",
        "section": "did_well",
        "evidence": [{"rep": 1, "field": "trunk_swing_deg", "value": 12.0}],
    }
    rules = _verify_rules(monkeypatch, root, session)
    assert _fc(rules, "trunk_swing")["value"] == 15
    assert c7.run(claim, CheckContext(session=session, rules=rules)) is None
    plain = load_exercise(EX, root)  # 修之前 60 Verify 用的
    got = c7.run(claim, CheckContext(session=session, rules=plain))
    assert got is not None and got[0] == "contradicted"
    # session 沒有 model（舊資料）或後端沒列：用 rules.json
    assert _fc(_verify_rules(monkeypatch, root, {"exercise": EX}), "trunk_swing")["value"] == 10


def test_verify_station_bad_calibration_file_fails_with_fixed_message(tmp_path, monkeypatch):
    from groundedcoach.agents.base import StationError

    cal = _repo_cal()
    cal["rules"][1]["by_backend"]["movenet"]["value_status"] = "calibrated"  # 沒附 evidence
    root = _copy_exercise(tmp_path, cal)
    with pytest.raises(StationError) as e:
        _verify_rules(monkeypatch, root, {"exercise": EX, "model": {"pose": "movenet_thunder"}})
    assert e.value.code == "unknown_exercise" and str(tmp_path) not in str(e.value)
