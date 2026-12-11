"""X5 彎舉題庫（ROY-608）的出題約定：D4 格式檢查之外，題目內容要守的幾條。

約定寫在 docs/standards/bicep_curl.md。D4 的格式檢查在 test_loader.py 的
test_repo_exercise_files_pass_the_format_check，這裡不重複。
"""

from __future__ import annotations

import re

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.standards.loader import load_standards

STD = load_standards("bicep_curl", EXERCISES_DIR)
RULES = {r.rule_id: r for r in STD.rules}
CANNOT_TELL = "cannot_tell"
# 帶位置或順序意思的選項代號（a／b、option_1、first、left…）：模型可能照位置選，換順序就變答案
POSITIONAL = re.compile(
    r"^(?:[a-e]|\d+|opt(?:ion)?_?\d+|first|second|third|fourth|last|left|right)$"
)
# 靜態關鍵幀看不出來、交給規則算的（票的「不做什麼」）：下放速度
RULE_ONLY = {"eccentric_fast"}


def _visibility(q) -> bool:
    """可見性題：是非題、不對到規則（PM 12/11 定，ROY-606 judge.models.is_visibility 同一個認法）。"""
    return q.type == "noul" and q.maps_to_rule is None


def test_bank_exists_and_has_the_six_questions():
    assert STD.questions_version is not None
    assert [q.question_id for q in STD.questions] == [
        "whole_body_in_frame",
        "arm_visible",
        "upper_arm_swing",
        "torso_swing",
        "top_range",
        "elbow_flare",
    ]


def test_exactly_one_visibility_question_and_it_covers_every_view():
    """Form Judge 把每一題可見性題都當閘門：多一題就多一個讓整下不可判的理由。"""
    vis = [q for q in STD.questions if _visibility(q)]
    assert [q.question_id for q in vis] == ["arm_visible"]
    assert set(vis[0].applicable_views) == {"front", "side", "34"}


@pytest.mark.parametrize(
    "q", [q for q in STD.questions if q.type == "choice"], ids=lambda q: q.question_id
)
def test_every_choice_question_has_cannot_tell_and_no_positional_options(q):
    assert CANNOT_TELL in q.criteria, q.question_id
    assert not [o for o in q.criteria if POSITIONAL.match(o)], q.question_id
    assert all(isinstance(v, str) and v.strip() for v in q.criteria.values()), q.question_id


def test_no_score_questions():
    """等級題沒有「看不出來」可選，這個題庫不用。"""
    assert not [q.question_id for q in STD.questions if q.type == "score"]


def test_every_rule_visible_in_still_frames_has_one_question():
    mapped = [q.maps_to_rule for q in STD.questions if q.maps_to_rule is not None]
    assert len(mapped) == len(set(mapped)), "一條規則只對一題"
    assert set(mapped) == set(RULES) - RULE_ONLY


@pytest.mark.parametrize(
    "q", [q for q in STD.questions if q.maps_to_rule], ids=lambda q: q.question_id
)
def test_question_is_only_asked_where_its_rule_applies(q):
    """規則在這個角度不適用，模型的答案就沒有東西可以對照。"""
    rule = RULES[q.maps_to_rule]
    assert set(q.applicable_views) <= set(rule.applicable_views), q.question_id


def test_every_question_cites_a_source_read_on_a_date():
    for q in STD.questions:
        assert q.source.url.startswith("https://"), q.question_id
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", q.source.read_at), q.question_id
