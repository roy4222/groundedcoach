"""D14b 設定：環境變數、哪幾條算重大（標準的 severity 欄優先，沒有才用 cue_defaults.json）、模組層級插槽。"""

from __future__ import annotations

import json

import pytest

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.standards.loader import list_exercises, load_standards
from groundedcoach.stream.engine import cue_policy
from groundedcoach.stream.engine.cue_policy import (
    DEFAULTS_PATH,
    CuePolicy,
    CueSettings,
    load_cue_settings,
    major_rules,
)
from tests.stream_cues.toy import toy_rules_doc


def test_settings_defaults_when_env_empty():
    assert load_cue_settings({}) == CueSettings(max_cues_per_set=3, min_hits=2, max_lag_sec=1.5)


def test_settings_from_env():
    env = {
        "GC_LIVE_MAX_CUES_PER_SET": "2",
        "GC_LIVE_CUE_MIN_HITS": "3",
        "GC_LIVE_CUE_MAX_LAG_SEC": "0.8",
    }
    assert load_cue_settings(env) == CueSettings(max_cues_per_set=2, min_hits=3, max_lag_sec=0.8)


@pytest.mark.parametrize(
    "name,raw",
    [
        ("GC_LIVE_MAX_CUES_PER_SET", "0"),
        ("GC_LIVE_MAX_CUES_PER_SET", "4"),  # C1f：一組最多 3 則
        ("GC_LIVE_MAX_CUES_PER_SET", "2.5"),
        ("GC_LIVE_CUE_MIN_HITS", "1"),  # C1f：reps 至少 2 個
        ("GC_LIVE_CUE_MIN_HITS", "two"),
        ("GC_LIVE_CUE_MAX_LAG_SEC", "-1"),
        ("GC_LIVE_CUE_MAX_LAG_SEC", "inf"),
    ],
)
def test_settings_bad_values_raise(name, raw):
    with pytest.raises(GCError, match=name):
        load_cue_settings({name: raw})


def test_severity_field_in_standards_wins():
    assert major_rules("toy", toy_rules_doc()) == (
        "rule_a",
        "rule_b",
        "rule_c",
        "rule_d",
        "rule_front",
    )


def test_bicep_curl_defaults_from_cue_defaults_json():
    """標準目前沒有 severity 欄 → 用 cue_defaults.json：上臂晃動、身體擺動（期中的兩條）。"""
    doc = load_standards("bicep_curl", EXERCISES_DIR).rules_doc()
    assert all("severity" not in r and "severity" not in r["extra"] for r in doc["rules"])
    assert major_rules("bicep_curl", doc) == ("upper_arm_swing", "trunk_swing")


def test_exercise_missing_from_defaults_has_no_major_rules():
    doc = {**toy_rules_doc(), "exercise": "plank"}
    for r in doc["rules"]:
        r["extra"] = {}
    assert major_rules("plank", doc) == ()


def test_cue_defaults_only_cites_existing_rule_ids():
    """cue_defaults.json 只放規則編號（不放門檻）；每個編號都要在那個動作的標準裡。"""
    data = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    known = set(list_exercises(EXERCISES_DIR))
    for exercise, ids in data["major"].items():
        assert exercise in known, exercise
        rule_ids = {r.rule_id for r in load_standards(exercise, EXERCISES_DIR).rules}
        assert ids and all(isinstance(i, str) for i in ids)
        assert set(ids) <= rule_ids, (exercise, set(ids) - rule_ids)


def test_cue_defaults_units_cover_major_rule_features():
    """重大規則用到的特徵（含 or 條件）都要有單位，而且是 C1 合約的 Unit；不然提示送不出去。"""
    schema = json.loads((REPO_ROOT / "contracts/schema/session.schema.json").read_text("utf-8"))
    meta = schema["$defs"]["Session"]["properties"]["metrics_meta"]["items"]
    contract_units = set(meta["properties"]["unit"]["enum"])
    data = json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))
    assert set(data["units"].values()) <= contract_units
    for exercise, ids in data["major"].items():
        for r in load_standards(exercise, EXERCISES_DIR).rules:
            if r.rule_id in ids:
                feats = [r.feature, *(a["feature"] for a in r.extra.get("or", []))]
                assert all(f in data["units"] for f in feats), (exercise, r.rule_id, feats)


def test_policy_reads_env_when_settings_not_given(monkeypatch):
    monkeypatch.setenv("GC_LIVE_MAX_CUES_PER_SET", "1")
    assert CuePolicy("toy", toy_rules_doc()).settings.max_cues_per_set == 1


def test_module_level_slot_for_d14a(monkeypatch):
    """D14a 票面寫的插槽 `cue_policy.on_rep(row)`：模組層級，第一下時照 row 的動作建策略。"""
    for k in ("GC_LIVE_MAX_CUES_PER_SET", "GC_LIVE_CUE_MIN_HITS", "GC_LIVE_CUE_MAX_LAG_SEC"):
        monkeypatch.delenv(k, raising=False)
    cue_policy.on_set_end()  # 清掉別的測試留下的
    base = {"exercise": "bicep_curl", "side": "right", "counted": True, "view": "side",
            "visible_joints": ["right_shoulder", "right_elbow", "right_wrist", "right_hip"],
            "flags": ["trunk_swing"], "trunk_swing_deg": 14.2}  # fmt: skip
    rows = [{**base, "rep": i, "t_start": 2.0 * i, "t_end": 2.0 * i + 2} for i in (1, 2, 3)]
    out = [cue_policy.on_rep(r) for r in rows]
    assert [len(o) for o in out] == [0, 1, 0]
    assert out[1][0]["rule_id"] == "trunk_swing"
    assert (out[1][0]["threshold"], out[1][0]["value"], out[1][0]["unit"]) == (10, 14.2, "deg")
    assert cue_policy.on_set_end() == {
        "cues_suppressed": [{"rule_id": "trunk_swing", "reason": "duplicate", "reps": [3]}]
    }
    assert cue_policy.on_set_end() == {"cues_suppressed": []}
