"""ROY-791：evidence 的值、下數由語言模型寫，什麼型別都可能。型別對不上 ⇒ C5 判 contradicted，不能當掉。

之前：flags（表上是清單）引用數字 ⇒ c5_evidence._close 的 sorted(said) 丟 TypeError，整個工作失敗。
同類的還有：表上是數字、引用清單或物件（float() 丟 TypeError）；清單混了不能比大小的型別（sorted 丟
TypeError）；超大整數（float() 丟 OverflowError）；下數是清單或物件、欄位是期中欄（查表丟 TypeError）。
經 MCP 的那條（verifier_check_claim）在 tests/mcp/test_verifier_server.py。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.rules_verifier import verify_claim

FIX = Path(__file__).parent.parent / "fixtures"
# 第 2 下：flags ["trunk_swing"]、min_elbow 58.0、shoulder_rise 0.03、side "right"、counted true、
# body_line_deg null、reject_reason null；下面再補 metrics.rom_deg 120.9 和一題決策模型的結果
JUDGE = [
    {
        "rep": 2,
        "question_id": "torso_swing",
        "choice": "none",
        "probabilities": {"none": 0.8, "slight": 0.15, "large": 0.05},
    }
]
FIELDS = [
    "flags",
    "visible_joints",
    "min_elbow",
    "shoulder_rise",
    "side",
    "counted",
    "body_line_deg",
    "reject_reason",
    "metrics.rom_deg",
    "judge.torso_swing",
    "judge.torso_swing.large",
]
VALUES = [
    None,
    True,
    0,
    3,
    3.0,
    1e308,
    10**400,  # float() 轉不了
    float("nan"),
    "",
    "trunk_swing",
    [],
    ["trunk_swing"],
    [3],
    [1, "a"],  # 混型別，sorted 排不了
    [None, "a"],
    [{"a": 1}, {"b": 2}],  # dict 之間不能比大小
    [[1], ["a"]],
    {},
    {"trunk_swing": 1},  # 以前 sorted(dict) 排的是鍵，會被當成對上
]
# 只有這幾個對得上表；其他全部 contradicted
SUPPORTED = [
    ("flags", "trunk_swing"),
    ("flags", ["trunk_swing"]),
    ("counted", True),
    ("body_line_deg", None),
    ("reject_reason", None),
]
REPS = [2.0, "2", None, True, 99, [2], [[2]], {"rep": 2}, {}]


def _id(v) -> str:
    return f"{type(v).__name__}:{v!r:.20}"


@pytest.fixture(scope="module")
def session() -> dict:
    s = json.loads((FIX / "session_sample.json").read_text(encoding="utf-8"))
    for r in s["reps"]:
        r["metrics"] = {"rom_deg": 120.9}
    return s


@pytest.fixture(scope="module")
def rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _claim(rep, field, value) -> dict:
    return {
        "id": "t",
        "text": "",
        "type": "form",
        "evidence": [{"rep": rep, "field": field, "value": value}],
        "rule_id": None,
        "joint": None,
    }


def _verify(session, rules, rep, field, value):
    return verify_claim(_claim(rep, field, value), session, rules, judge_results=JUDGE)


def _should_pass(field, value) -> bool:
    return any(f == field and type(v) is type(value) and v == value for f, v in SUPPORTED)


# ---- 票上的那一句：flags 引用數字 ----
@pytest.mark.parametrize("value", [3.0, 3], ids=_id)
def test_flags_cited_as_a_number_is_contradicted_not_a_crash(session, rules, value):
    v = _verify(session, rules, 2, "flags", value)
    print(f"flags={value!r} -> {v.verdict} {v.check} ({v.detail})")
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert v.detail == f"rep 2 flags: claimed {value!r}, table ['trunk_swing']"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("flags", [1, "a"]),
        ("visible_joints", [{"a": 1}, {"b": 2}]),
        ("flags", {"trunk_swing": 1}),
        ("min_elbow", [58]),
        ("min_elbow", {"x": 58}),
        ("min_elbow", 10**400),
        ("metrics.rom_deg", 10**400),
        ("judge.torso_swing", 10**400),
        ("side", {"a": 1}),
    ],
    ids=_id,
)
def test_wrong_type_is_contradicted(session, rules, field, value):
    v = _verify(session, rules, 2, field, value)
    print(f"{field}={value!r:.30} -> {v.verdict} {v.check} ({v.detail:.80})")
    assert (v.verdict, v.check) == ("contradicted", "evidence")


@pytest.mark.parametrize("rep", [[2], {"rep": 2}], ids=_id)
def test_rep_that_cannot_be_a_key_is_contradicted(session, rules, rep):
    v = _verify(session, rules, rep, "flags", 3.0)
    print(f"rep={rep!r} -> {v.verdict} {v.check} ({v.detail})")
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert v.detail == f"rep {rep} not in table"


def test_right_values_still_supported(session, rules):
    for field, value in [
        ("flags", "trunk_swing"),
        ("flags", ["trunk_swing"]),
        ("min_elbow", 58),
        ("min_elbow", 60.5),  # 角度欄容許 ±5
        ("metrics.rom_deg", 120.9),
        ("judge.torso_swing", 0.8),
        ("judge.torso_swing", "none"),
        ("judge.torso_swing.large", 0.05),
    ]:
        v = _verify(session, rules, 2, field, value)
        assert v.verdict == "supported", (field, value, v.detail)


# ---- 型別掃一遍：不丟例外；只有對得上表的才 supported，其他都是 C5 判 contradicted ----
@pytest.mark.parametrize("value", VALUES, ids=_id)
@pytest.mark.parametrize("field", FIELDS)
def test_every_type_combination_gets_a_verdict(session, rules, field, value):
    v = _verify(session, rules, 2, field, value)
    if _should_pass(field, value):
        assert v.verdict == "supported", v.detail
    else:
        assert (v.verdict, v.check) == ("contradicted", "evidence"), v.detail


@pytest.mark.parametrize("rep", REPS, ids=_id)
@pytest.mark.parametrize("field", FIELDS)
def test_every_rep_type_gets_a_verdict(session, rules, field, rep):
    v = _verify(session, rules, rep, field, 3.0)
    assert (v.verdict, v.check) == ("contradicted", "evidence"), v.detail
