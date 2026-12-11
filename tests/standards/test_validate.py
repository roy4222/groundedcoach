"""D4 格式檢查：rules.json、questions.json 缺什麼、錯什麼，訊息都要指出是哪一條。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from groundedcoach.standards.validate import validate_questions, validate_rules

FIX = Path(__file__).parent / "fixtures" / "exercises" / "fixture_curl"
RULES_AT = "fixture_curl/rules.json"
QUESTIONS_AT = "fixture_curl/questions.json"
RULE_IDS = {"upper_arm_swing", "trunk_swing"}


def _rules() -> dict[str, Any]:
    return json.loads((FIX / "rules.json").read_text(encoding="utf-8"))


def _questions() -> dict[str, Any]:
    return json.loads((FIX / "questions.json").read_text(encoding="utf-8"))


# ---- rules.json ----


def test_fixture_rules_are_valid():
    assert validate_rules(_rules(), RULES_AT, "fixture_curl") == []


def test_rule_without_source_is_rejected_and_named():
    data = _rules()
    del data["form_checks"][1]["source"]
    assert validate_rules(data, RULES_AT, "fixture_curl") == [
        "fixture_curl/rules.json: form_checks[1](trunk_swing): missing source"
    ]


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "feature",
        "op",
        "value",
        "value_status",
        "source",
        "source_read_at",
        "applicable_views",
        "required_view",
        "required_joints",
        "message",
    ],
)
def test_rule_missing_field_is_named(field):
    data = _rules()
    del data["form_checks"][0][field]
    problems = validate_rules(data, RULES_AT, "fixture_curl")
    assert "form_checks[0]" in problems[0] and f"missing {field}" in problems[0], problems


@pytest.mark.parametrize(
    ("field", "bad", "expected"),
    [
        ("source", "", "source must be an http(s) URL"),
        ("source", "arxiv.org/abs/2006.11718", "source must be an http(s) URL"),
        ("source", "ftp://example.org/x", "source must be an http(s) URL"),
        ("source", None, "source must be an http(s) URL"),
        ("source_read_at", "2026/10/29", "source_read_at must be a date YYYY-MM-DD"),
        ("source_read_at", "2026-13-01", "source_read_at must be a date YYYY-MM-DD"),
        ("source_read_at", 20261029, "source_read_at must be a date YYYY-MM-DD"),
        ("value_status", "guess", "value_status 'guess' not in"),
        ("value", "35", "value must be a number"),
        ("value", True, "value must be a number"),
        ("op", "=>", "op '=>' not in"),
        ("feature", "", "feature must be a non-empty string"),
        ("applicable_views", [], "applicable_views must be a non-empty list"),
        ("applicable_views", ["back"], "applicable_views has unknown view 'back'"),
        ("applicable_views", ["side", "side"], "applicable_views has duplicates"),
        ("required_view", ["front"], "required_view must equal applicable_views"),
        ("required_joints", [], "required_joints must be a non-empty list"),
        ("required_joints", ["shoulder", "toe"], "required_joints has unknown joint 'toe'"),
        ("message", {"zh": "上臂"}, "message must have non-empty zh and en"),
        ("message", "上臂晃動", "message must have non-empty zh and en"),
        ("id", "Upper Arm", "id must match"),
    ],
)
def test_rule_bad_value_is_named(field, bad, expected):
    data = _rules()
    data["form_checks"][0][field] = bad
    if field == "applicable_views":  # 讓 required_view 跟著改，只看 applicable_views 這一條訊息
        data["form_checks"][0]["required_view"] = bad
    problems = validate_rules(data, RULES_AT, "fixture_curl")
    assert any(p.startswith(f"{RULES_AT}: form_checks[0](") and expected in p for p in problems), (
        problems
    )


def test_required_view_order_does_not_matter():
    data = _rules()
    data["form_checks"][0]["required_view"] = ["34", "side"]
    assert validate_rules(data, RULES_AT, "fixture_curl") == []


def test_duplicate_rule_id_is_named():
    data = _rules()
    data["form_checks"][1]["id"] = "upper_arm_swing"
    assert validate_rules(data, RULES_AT, "fixture_curl") == [
        "fixture_curl/rules.json: form_checks[1](upper_arm_swing): duplicate id 'upper_arm_swing'"
    ]


def test_exercise_must_match_folder():
    data = _rules()
    data["exercise"] = "squat"
    assert validate_rules(data, RULES_AT, "fixture_curl") == [
        "fixture_curl/rules.json: exercise 'squat' does not match folder 'fixture_curl'"
    ]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ([], "top level must be an object"),
        ({"exercise": "fixture_curl", "rules_version": "1"}, "missing form_checks"),
        (
            {"exercise": "fixture_curl", "rules_version": "1", "form_checks": {}},
            "form_checks must be a list",
        ),
        (
            {"exercise": "fixture_curl", "rules_version": 1, "form_checks": []},
            "rules_version must be a string",
        ),
        (
            {"exercise": "fixture_curl", "rules_version": "1", "form_checks": ["x"]},
            "form_checks[0](?) must be an object",
        ),
    ],
)
def test_rules_top_level_problems(data, expected):
    problems = validate_rules(data, RULES_AT, "fixture_curl")
    assert any(expected in p for p in problems), problems


# ---- questions.json ----


def test_fixture_questions_are_valid():
    assert validate_questions(_questions(), QUESTIONS_AT, "fixture_curl", RULE_IDS) == []


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "type",
        "instructions",
        "criteria",
        "maps_to_rule",
        "source",
        "source_read_at",
        "applicable_views",
    ],
)
def test_question_missing_field_is_named(field):
    data = _questions()
    del data["questions"][1][field]
    problems = validate_questions(data, QUESTIONS_AT, "fixture_curl", RULE_IDS)
    assert "questions[1]" in problems[0] and f"missing {field}" in problems[0], problems


@pytest.mark.parametrize(
    ("index", "field", "bad", "expected"),
    [
        (0, "type", "yes_no", "type 'yes_no' not in"),
        (0, "instructions", "", "instructions must be a non-empty string"),
        (0, "criteria", {"true": "x", "maybe": "y"}, "criteria for noul must be null or"),
        (0, "criteria", {"true": 1}, "criteria for noul must be null or"),
        (1, "criteria", {"none": None}, "criteria for choice must be an object with at least 2"),
        (1, "criteria", ["none", "large"], "criteria for choice must be an object with at least 2"),
        (1, "criteria", {"None": None, "large": None}, "choice option 'None' must match"),
        (
            1,
            "criteria",
            {"none": 3, "large": None},
            "choice option 'none' must be a string or null",
        ),
        (
            2,
            "criteria",
            {"low": None, "high": None},
            "criteria for score must be a list of at least 2",
        ),
        (2, "criteria", ["only one"], "criteria for score must be a list of at least 2"),
        (2, "criteria", ["low", ""], "criteria for score must be a list of at least 2"),
        (1, "maps_to_rule", "nope", "maps_to_rule 'nope' is not a rule id in rules.json"),
        (1, "maps_to_rule", 3, "maps_to_rule must be a rule id string or null"),
        (1, "source", "", "source must be an http(s) URL"),
        (1, "source_read_at", "yesterday", "source_read_at must be a date YYYY-MM-DD"),
        (1, "applicable_views", ["unknown"], "applicable_views has unknown view 'unknown'"),
        (1, "id", "Arm-Visible", "id must match"),
    ],
)
def test_question_bad_value_is_named(index, field, bad, expected):
    data = _questions()
    data["questions"][index][field] = bad
    problems = validate_questions(data, QUESTIONS_AT, "fixture_curl", RULE_IDS)
    assert any(
        p.startswith(f"{QUESTIONS_AT}: questions[{index}](") and expected in p for p in problems
    ), problems


def test_question_without_source_is_rejected_and_named():
    data = _questions()
    del data["questions"][0]["source"]
    assert validate_questions(data, QUESTIONS_AT, "fixture_curl", RULE_IDS) == [
        "fixture_curl/questions.json: questions[0](arm_visible): missing source"
    ]


def test_duplicate_question_id_is_named():
    data = _questions()
    data["questions"][2]["id"] = "arm_visible"
    assert validate_questions(data, QUESTIONS_AT, "fixture_curl", RULE_IDS) == [
        "fixture_curl/questions.json: questions[2](arm_visible): duplicate id 'arm_visible'"
    ]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ([], "top level must be an object"),
        ({"exercise": "fixture_curl", "questions_version": "1"}, "missing questions"),
        (
            {"exercise": "other", "questions_version": "1", "questions": []},
            "exercise 'other' does not match folder 'fixture_curl'",
        ),
        (
            {"exercise": "fixture_curl", "questions_version": "1", "questions": {}},
            "questions must be a list",
        ),
    ],
)
def test_questions_top_level_problems(data, expected):
    problems = validate_questions(data, QUESTIONS_AT, "fixture_curl", RULE_IDS)
    assert any(expected in p for p in problems), problems
