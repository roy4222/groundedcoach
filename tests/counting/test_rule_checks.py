"""ROY-687 D2d 步驟 2：規則逐條判定（rule_checks）。

驗收對照：4 先紅後綠（關節出鏡 ⇒ unobservable）、5「或」條件留得下證據、
6 沒觸發的也有紀錄、7 分不出在不在畫面內的後端行為不變。
「紅」的那一次：`GC_INFRAME_MIN_RATIO=0`（把關關掉）跑 test_hips_out_of_frame_make_trunk_swing_unobservable。
"""

from __future__ import annotations

import json

import pytest

from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.counting import rule_checks
from groundedcoach.counting.rep_table import check_triggered
from groundedcoach.counting.rule_checks import RuleCheck, evaluate
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import REP_ROW_FIELDS
from tests.fixtures.counting.d2d_poses import curls, run_frames, sequence
from tests.test_pipeline import make_synthetic_video

MIDTERM = REP_ROW_FIELDS[:18]
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "fake_curl_session.json"


@pytest.fixture(scope="module")
def curl_rules():
    return load_exercise("bicep_curl", Settings().exercises_dir)


def _check(rules, rule_id: str) -> dict:
    return next(c for c in rules.form_checks if c["id"] == rule_id)


def _by_id(row: dict) -> dict[str, dict]:
    return {c["rule_id"]: c for c in row["rule_checks"]}


# ---------------------------------------------------------------- 4. 關節出鏡 ⇒ unobservable


def test_hips_out_of_frame_make_trunk_swing_unobservable():
    """近拍：髖點在畫面外（y > 1）、可信度照樣 0.9、位置亂跳 ⇒ 軀幹傾角亂跳。

    把關打開：每一下的 trunk_swing 是 unobservable／joint_out_of_frame，flags 裡沒有它。
    """
    res = run_frames(sequence(curls(5, close=True, jitter=0.2), close=True))
    reps = res.session["reps"]
    assert sum(r["counted"] for r in reps) == 5
    for r in reps:
        trunk = _by_id(r)["trunk_swing"]
        assert (trunk["status"], trunk["reason"]) == ("unobservable", "joint_out_of_frame"), r
        assert trunk["value"] is None and trunk["triggered_by"] is None
        assert "trunk_swing" not in r["flags"]
        assert "shoulder_shift_norm" not in r  # 看不到的規則不放頂層證據值


def test_gate_off_reproduces_the_false_trunk_swing(monkeypatch):
    """同一支合成序列，把關關掉（GC_INFRAME_MIN_RATIO=0）⇒ 身體晃動規則每一下都誤觸發（12/10 的錯）。"""
    monkeypatch.setenv("GC_INFRAME_MIN_RATIO", "0")
    reps = run_frames(sequence(curls(5, close=True, jitter=0.2), close=True)).session["reps"]
    assert all("trunk_swing" in r["flags"] for r in reps)
    assert all(r["trunk_swing_deg"] > 10 for r in reps)  # 傾角亂跳，擺幅 > 門檻 10 度


def test_ratio_uses_in_frame_not_confidence():
    """可信度一樣高（0.9），只差在不在畫面內：在畫面內的那支照常判定。"""
    reps = run_frames(sequence(curls(3, jitter=0.2))).session["reps"]
    for r in reps:
        assert _by_id(r)["trunk_swing"]["status"] == "flagged"
        assert "trunk_swing" in r["flags"]


# ---------------------------------------------------------------- 5.「或」條件留得下證據


def test_or_condition_records_the_condition_that_fired(curl_rules):
    check = _check(curl_rules, "trunk_swing")
    feats = {"trunk_swing_deg": 7.0, "shoulder_shift_norm": 0.12}
    rc = evaluate(check, feats, "34", {"shoulder": 1.0, "hip": 1.0})
    assert rc == RuleCheck(
        rule_id="trunk_swing",
        status="flagged",
        reason=None,
        feature="shoulder_shift_norm",
        op=">",
        threshold=0.10,
        value=0.12,
        triggered_by="or:shoulder_shift_norm",
    )
    # 數據列頂層的證據值：主要條件和 or 條件的特徵都放，值和 rule_checks 用的一樣
    ev = rule_checks.evidence_values(curl_rules.form_checks, [rc], feats)
    assert ev == {"trunk_swing_deg": 7.0, "shoulder_shift_norm": 0.12}


def test_primary_condition_records_primary(curl_rules):
    rc = evaluate(_check(curl_rules, "trunk_swing"), {"trunk_swing_deg": 12.5}, "side", {})
    assert (rc.status, rc.triggered_by, rc.feature, rc.threshold, rc.value) == (
        "flagged",
        "primary",
        "trunk_swing_deg",
        10.0,
        12.5,
    )


def test_ok_records_primary_value(curl_rules):
    rc = evaluate(
        _check(curl_rules, "trunk_swing"),
        {"trunk_swing_deg": 6.81234, "shoulder_shift_norm": 0.05},
        "side",
        {},
    )
    assert (rc.status, rc.reason, rc.triggered_by, rc.value) == ("ok", None, None, 6.812)


def test_value_missing_is_low_confidence(curl_rules):
    rc = evaluate(_check(curl_rules, "upper_arm_swing"), {"upper_arm_range_deg": None}, "34", {})
    assert (rc.status, rc.reason, rc.value) == ("unobservable", "low_confidence", None)


def test_time_series_feature_same_as_midterm():
    """時間序列特徵：連續成立超過 min_duration_sec 才觸發（期中 check_triggered 的判法）。"""
    check = {
        "id": "r", "feature": "r", "op": ">", "value": 1.0, "min_duration_sec": 0.2,
        "required_joints": [], "required_view": ["side"],
    }  # fmt: skip
    long_run = [(i * 0.1, 2.0 if 2 <= i <= 6 else 0.5) for i in range(10)]
    short_run = [(i * 0.1, 2.0 if i == 3 else 0.5) for i in range(10)]
    hit = evaluate(check, {"r": long_run}, "side", {})
    assert (hit.status, hit.value, hit.triggered_by) == ("flagged", 2.0, "primary")
    miss = evaluate(check, {"r": short_run}, "side", {})
    # ok 的數字是「持續夠久的極值」：只有一幀的 2.0 不算，數字不會越過門檻
    assert (miss.status, miss.value) == ("ok", 0.5)


def test_time_series_value_agrees_with_decision():
    """隨機序列：記下的數字越過門檻 ⇔ 判成 flagged（期中的持續時間判法）。"""
    import random

    rng = random.Random(687)
    for op in (">", "<", ">=", "<="):
        check = {
            "id": "r", "feature": "r", "op": op, "value": 1.0, "min_duration_sec": 0.2,
            "required_joints": [], "required_view": ["side"],
        }  # fmt: skip
        for _ in range(200):
            ser = [
                (i / 30, None if rng.random() < 0.05 else rng.choice([0.5, 1.0, 1.5]))
                for i in range(rng.randint(5, 60))
            ]
            rc = evaluate(check, {"r": ser}, "side", {})
            if rc.status == "unobservable":
                continue
            crosses = rule_checks.OPS[op](rc.value, 1.0)
            assert crosses == (rc.status == "flagged"), (op, ser, rc)
            assert rc.status == ("flagged" if check_triggered(check, {"r": ser}) else "ok")


def test_infinite_values_are_not_written():
    """深蹲的比值遇到除以 0 會有 inf：判定照舊，記下的數字是 None（JSON 沒有 Infinity）。"""
    check = {
        "id": "hip_rise_first", "feature": "r", "op": ">", "value": 1.5, "min_duration_sec": 0.2,
        "required_joints": [], "required_view": ["side"],
    }  # fmt: skip
    ser = [(i / 30, float("inf") if i >= 3 else 0.5) for i in range(30)]
    rc = evaluate(check, {"r": ser}, "side", {})
    assert (rc.status, rc.value) == ("flagged", None)
    ev = rule_checks.evidence_values([check], [rc], {"r": ser})
    assert json.dumps(ev, allow_nan=False) == '{"r": null}'
    scalar = {**check, "min_duration_sec": 0.0}
    assert evaluate(scalar, {"r": float("inf")}, "side", {}).value is None


def test_numpy_numbers_count_as_values(curl_rules):
    """外掛回 numpy 的數字型別（float32、int64）也照常判（期中直接拿來比大小）。"""
    import numpy as np

    check = _check(curl_rules, "upper_arm_swing")
    for v in (np.float32(40.0), np.int64(40), np.float64(40.0)):
        rc = evaluate(check, {"upper_arm_range_deg": v}, "side", {})
        assert (rc.status, rc.value) == ("flagged", 40.0)


# ---------------------------------------------------------------- 6. 沒觸發的也有紀錄


def test_every_form_check_has_one_entry_per_rep(curl_rules):
    reps = run_frames(sequence(curls(3))).session["reps"]
    ids = [c["id"] for c in curl_rules.form_checks]
    for r in reps:
        assert [c["rule_id"] for c in r["rule_checks"]] == ids  # 筆數、順序都同規則檔
        assert r["view"] == "34"
        flare = _by_id(r)["elbow_flare"]  # 只有正面看得到
        assert (flare["status"], flare["reason"]) == ("unobservable", "view_not_supported")
        assert "elbow_hip_dx_norm_max" not in r
        for c in r["rule_checks"]:
            assert set(c) == {
                "rule_id", "status", "reason", "feature", "op", "threshold", "value",
                "triggered_by",
            }  # fmt: skip
            assert (c["status"] == "unobservable") == (c["reason"] is not None)
            assert (c["status"] == "flagged") == (c["triggered_by"] is not None)
        # status 是 flagged 的才進 flags；退件原因不在 rule_checks
        assert [c["rule_id"] for c in r["rule_checks"] if c["status"] == "flagged"] == [
            f for f in r["flags"] if f != r["reject_reason"]
        ]


def test_top_level_evidence_matches_rule_checks():
    """PM 12/11：看得到的規則，每個條件用到的特徵都在數據列頂層，值和 rule_checks 的一樣。"""
    reps = run_frames(sequence(curls(3))).session["reps"]
    for r in reps:
        assert list(r)[: len(REP_ROW_FIELDS)] == list(REP_ROW_FIELDS)
        extra = {k: v for k, v in r.items() if k not in REP_ROW_FIELDS}
        assert set(extra) == {"upper_arm_range_deg", "shoulder_shift_norm", "eccentric_sec"}
        assert all(v is None or isinstance(v, float) for v in extra.values())
        for c in r["rule_checks"]:
            if c["status"] != "unobservable":
                assert r[c["feature"]] == c["value"]


def test_inframe_min_ratio_env(monkeypatch):
    monkeypatch.setenv("GC_INFRAME_MIN_RATIO", "1.5")
    with pytest.raises(GCError, match="GC_INFRAME_MIN_RATIO"):
        rule_checks.inframe_min_ratio()
    monkeypatch.delenv("GC_INFRAME_MIN_RATIO")
    assert rule_checks.inframe_min_ratio() == 0.8


# ---------------------------------------------------------------- 7. 分不出在不在畫面內 ⇒ 行為不變


def test_backend_without_in_frame_keeps_midterm_flags():
    """in_frame 是 None（MoveNet、假後端）⇒ 不把關：髖點在哪都照期中判，身體晃動照樣觸發。"""
    reps = run_frames(
        sequence(curls(3, close=True, jitter=0.2), close=True), in_frame_known=False
    ).session["reps"]
    assert all(_by_id(r)["trunk_swing"]["status"] == "flagged" for r in reps)


def test_fake_backend_midterm_fields_and_flags_unchanged(tmp_path):
    """假後端跑合成影片：期中 18 欄（含 flags）和 D0 的基準檔逐欄相同。"""
    video = make_synthetic_video(tmp_path / "synth13.mp4", seconds=13.0)
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(video, "bicep_curl", settings=settings)
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    got = [{k: r[k] for k in MIDTERM} for r in res.session["reps"]]
    assert got == golden["reps"]
    assert [r["flags"] for r in got] == [r["flags"] for r in golden["reps"]]


# ---------------------------------------------------------------- 和 C1 合約對一次


def test_d2d_session_fits_contract():
    """D2d 產的三個新鍵（framing、set_bounds、每下的 rule_checks）與頂層證據值都合合約。

    存檔那一站補的鍵（schema_version 等）與 D13 的 metrics 用合約允許的最小值補上。
    """
    import jsonschema

    from tests.analysis.test_frame_processor import CONTRACT_SESSION, PERSIST_FILLS
    from tests.fixtures.counting.d2d_poses import bend_rep, hold

    s = run_frames(
        sequence(bend_rep(), hold(0.5), curls(3, close=True, jitter=0.2), hold(0.5))
    ).session
    assert s["framing"]["hint_code"] == "move_camera_back" and s["set_bounds"] is not None
    assert any(r["reject_reason"] == "outside_set" for r in s["reps"])
    fills = {k: v for k, v in PERSIST_FILLS.items() if k not in s}
    filled = {**s, **fills, "reps": [{**r, "metrics": {}} for r in s["reps"]]}
    root = json.loads(CONTRACT_SESSION.read_text(encoding="utf-8"))
    errors = [
        f"{list(e.absolute_path)}: {e.message}"
        for e in jsonschema.Draft202012Validator(root).iter_errors(filled)
    ]
    assert errors == []


def test_status_and_reason_codes_match_contract():
    """rule_checks 的 status、reason 代碼和 C1 合約的 enum 一樣（後端的常數不能自己長出新值）。"""
    from tests.analysis.test_frame_processor import CONTRACT_SESSION

    root = json.loads(CONTRACT_SESSION.read_text(encoding="utf-8"))
    props = root["$defs"]["rep_row"]["properties"]["rule_checks"]["items"]["properties"]
    assert tuple(props["status"]["enum"]) == rule_checks.STATUSES
    reason_enum = next(a["enum"] for a in props["reason"]["anyOf"] if "enum" in a)
    assert tuple(reason_enum) == rule_checks.REASONS
