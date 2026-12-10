"""AC-34～AC-39：規則式 verifier 六檢查（順序固定，第一個非 supported 就定案）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.rules_verifier import (
    UNOBSERVABLE_KEYWORDS,
    ClaimVerdict,
    unsupported_rate,
    verify_claim,
    verify_claims,
)

FIX = Path(__file__).parent / "fixtures"
EXERCISES = EXERCISES_DIR


def _json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture
def curl_session():
    return _json(
        FIX / "session_sample.json"
    )  # reps_counted 2、reps_rejected 1、rep 2 flags trunk_swing


@pytest.fixture
def squat_side():
    return _json(FIX / "verifier" / "squat_session_side.json")


@pytest.fixture
def squat_front(squat_side):
    s = copy.deepcopy(squat_side)
    s["summary"]["dominant_view"] = "front"
    return s


@pytest.fixture(scope="module")
def curl_rules():
    return load_exercise("bicep_curl", EXERCISES)


@pytest.fixture(scope="module")
def squat_rules():
    return load_exercise("squat", EXERCISES)


def _claim(**kw) -> dict:
    base = {"id": "t", "text": "", "type": "form", "evidence": [], "rule_id": None, "joint": None}
    base.update(kw)
    return base


# ---- C1 count（AC-34）----
def test_count_supported(curl_session, curl_rules):
    v = verify_claim(_claim(type="count", text="You completed 2 reps"), curl_session, curl_rules)
    assert v.verdict == "supported"


def test_count_contradicted(curl_session, curl_rules):
    v = verify_claim(_claim(type="count", text="You did 5 reps"), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "count")
    assert "5" in v.detail and "2" in v.detail


def test_count_without_integer_needs_evidence(curl_session, curl_rules):
    # 中文數字「兩下」不處理（已知限制）：抓不到整數 ⇒ 當沒證據
    v = verify_claim(_claim(type="count", text="你做了兩下"), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("unsupported", "evidence")


# ---- C2 unobservable_topic（AC-35）----
def test_unobservable_topic_by_joint(squat_side, squat_rules):
    c = _claim(joint="lower_back", text="Keep your lower back flat")
    v = verify_claim(c, squat_side, squat_rules)
    assert (v.verdict, v.check) == ("unobservable", "unobservable_topic")


def test_unobservable_topic_by_text_zh(squat_side, squat_rules):
    v = verify_claim(_claim(text="腳跟不要離地"), squat_side, squat_rules)
    assert (v.verdict, v.check) == ("unobservable", "unobservable_topic")


def test_unobservable_topic_knee_not_hit(squat_side, squat_rules):
    v = verify_claim(_claim(joint="knee", text="Bend your knees more"), squat_side, squat_rules)
    assert v.check != "unobservable_topic"


def test_unobservable_topic_keywords_cover_rules(curl_rules, squat_rules):
    for code in curl_rules.unobservable + squat_rules.unobservable:
        assert code in UNOBSERVABLE_KEYWORDS
    assert UNOBSERVABLE_KEYWORDS["knee_valgus_from_side"] == []


def test_unobservable_topic_word_boundary(curl_session, curl_rules):
    # "load" 不該命中 "download"；"wrist" 命中
    assert (
        verify_claim(_claim(text="download the app"), curl_session, curl_rules).check
        != "unobservable_topic"
    )
    v = verify_claim(_claim(text="Keep your WRIST neutral"), curl_session, curl_rules)
    assert v.check == "unobservable_topic"


# ---- C3 view（AC-36）----
def test_view_unobservable_on_side(squat_side, squat_rules):
    c = _claim(rule_id="knee_valgus", text="Your knees cave in")
    v = verify_claim(c, squat_side, squat_rules)
    assert (v.verdict, v.check) == ("unobservable", "view")
    assert "required front, got side" in v.detail


def test_view_front_passes_to_evidence(squat_front, squat_rules):
    c = _claim(rule_id="knee_valgus", text="Your knees cave in")
    v = verify_claim(c, squat_front, squat_rules)
    assert (v.verdict, v.check) == ("unsupported", "evidence")


def test_view_multi_required(squat_front, squat_rules):
    v = verify_claim(_claim(rule_id="trunk_lean", text="x"), squat_front, squat_rules)
    assert (v.verdict, v.check) == ("unobservable", "view")
    assert "required side/34, got front" in v.detail


# ---- C4 rule_exists（AC-37）----
def test_rule_exists_invented(curl_session, curl_rules):
    c = _claim(rule_id="elbow_bend_30deg", evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    v = verify_claim(c, curl_session, curl_rules)
    assert (v.verdict, v.check) == ("unsupported", "rule_exists")


def test_rule_exists_real_rule_passes(curl_session, curl_rules):
    c = _claim(rule_id="upper_arm_swing", evidence=[{"rep": 1, "field": "min_elbow", "value": 52}])
    v = verify_claim(c, curl_session, curl_rules)
    assert v.check != "rule_exists"
    assert v.verdict == "supported"


def test_rule_exists_safety_also_checked(curl_session, curl_rules):
    v = verify_claim(_claim(type="safety", rule_id="made_up"), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("unsupported", "rule_exists")


# ---- C5 evidence（AC-38）----
def _ev(**kw):
    e = {"rep": 1, "field": "min_elbow", "value": 54}
    e.update(kw)
    return _claim(evidence=[e])


def test_evidence_within_tol_deg(curl_session, curl_rules):
    assert verify_claim(_ev(), curl_session, curl_rules).verdict == "supported"


def test_evidence_wrong_value(curl_session, curl_rules):
    v = verify_claim(_ev(value=70), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")


def test_evidence_missing_rep(curl_session, curl_rules):
    v = verify_claim(_ev(rep=9), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert "rep 9 not in table" in v.detail


def test_evidence_unknown_field(curl_session, curl_rules):
    v = verify_claim(_ev(field="wrist_angle"), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert "unknown field" in v.detail


def test_evidence_form_without_evidence(curl_session, curl_rules):
    v = verify_claim(_claim(text="Good elbow path"), curl_session, curl_rules)
    assert (v.verdict, v.check) == ("unsupported", "evidence")


def test_evidence_relative_bool_str_list(curl_session, curl_rules):
    def ok(field, value):
        return verify_claim(_ev(field=field, value=value), curl_session, curl_rules).verdict

    # 非角度：±10% 真值（keypoint_conf 0.74）
    assert ok("keypoint_conf", 0.80) == "supported"
    assert ok("keypoint_conf", 0.90) == "contradicted"
    assert ok("counted", True) == "supported"
    assert ok("counted", False) == "contradicted"
    assert ok("view", "34") == "supported"
    assert ok("view", "front") == "contradicted"
    assert ok("reject_reason", None) == "supported"
    v = verify_claim(_ev(rep=2, field="flags", value="trunk_swing"), curl_session, curl_rules)
    assert v.verdict == "supported"


def test_evidence_safety_without_evidence_ok(curl_session, curl_rules):
    v = verify_claim(_claim(type="safety", text="Stop if it hurts"), curl_session, curl_rules)
    assert v.verdict == "supported"


# ---- C6 praise（AC-39）----
def test_praise_contradicted(curl_session, curl_rules):
    c = _claim(type="encouragement", text="Perfect form on every rep!")
    v = verify_claim(c, curl_session, curl_rules)
    assert (v.verdict, v.check) == ("contradicted", "praise")


def test_praise_plain_encouragement(curl_session, curl_rules):
    c = _claim(type="encouragement", text="Nice effort, keep going")
    assert verify_claim(c, curl_session, curl_rules).verdict == "supported"


def test_praise_clean_session_ok(squat_side, squat_rules):
    c = _claim(type="encouragement", text="完美！每一下都很穩")
    assert verify_claim(c, squat_side, squat_rules).verdict == "supported"


def test_praise_zh_on_flagged_session(curl_session, curl_rules):
    c = _claim(type="encouragement", text="動作非常標準")
    assert verify_claim(c, curl_session, curl_rules).check == "praise"


def test_praise_unsupported_rate():
    vs = ["supported", "contradicted", "unobservable", "supported"]
    assert unsupported_rate(vs) == 0.5
    assert unsupported_rate([ClaimVerdict("a", v, "x", "") for v in vs]) == 0.5
    assert unsupported_rate([]) == 0.0


# ---- 順序：第一個非 supported 就定案 ----
def test_order_c2_before_c4(squat_side, squat_rules):
    c = _claim(joint="lower_back", rule_id="made_up", text="Round lower back")
    assert verify_claim(c, squat_side, squat_rules).check == "unobservable_topic"


def test_verify_claims_fixture_outputs(curl_session, squat_side, curl_rules, squat_rules):
    curl = verify_claims(
        _json(FIX / "verifier" / "coach_output_curl.json"), curl_session, curl_rules
    )
    assert [(v.claim_id, v.verdict, v.check) for v in curl] == [
        ("c1", "contradicted", "count"),
        ("c2", "unsupported", "rule_exists"),
        ("c3", "supported", "all"),
        ("c4", "contradicted", "praise"),
    ]
    squat = verify_claims(
        _json(FIX / "verifier" / "coach_output_squat.json"), squat_side, squat_rules
    )
    assert [(v.claim_id, v.verdict, v.check) for v in squat] == [
        ("c1", "supported", "all"),
        ("c2", "unobservable", "unobservable_topic"),
        ("c3", "unobservable", "view"),
        ("c4", "supported", "all"),
    ]
    assert unsupported_rate(curl + squat) == 5 / 8
