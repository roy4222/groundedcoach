"""ROY-791：evidence 的值、下數由語言模型寫，什麼型別都可能。型別對不上 ⇒ C5 判 contradicted，不能當掉。

之前：flags（表上是清單）引用數字 ⇒ c5_evidence._close 的 sorted(said) 丟 TypeError，整個工作失敗。
同類的還有：表上是數字、引用清單或物件（float() 丟 TypeError）；清單混了不能比大小的型別（sorted 丟
TypeError）；超大整數（float() 丟 OverflowError）；下數是清單或物件、欄位是期中欄（查表丟 TypeError）。
經 MCP 的那條（verifier_check_claim）在 tests/mcp/test_verifier_server.py。

ROY-797（#131 審查找到、改動前就有）：
- 數據列缺欄：引用期中 18 欄之一，但那一下的數據列沒有這一欄（12/13 真後端第 1 下就少 10 欄）⇒
  c5_evidence 查表丟 KeyError，經 MCP 變 ToolError，整個工作失敗。改成 contradicted（unknown field）。
- evidence 不是 list（數字、bool…）⇒ for 迴圈丟 TypeError。改成 contradicted（malformed evidence）。
  經 MCP 不會走到（_objects 先擋），程序內直接呼叫 verify_claim／check_claim 會。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.rules_verifier import check_claim, verify_claim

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


# ---- ROY-797：數據列缺欄 ----
# 12/13 真後端那一場，第 1 下的數據列少了這 10 個期中欄
MISSING_1213 = [
    "exercise",
    "t_start",
    "t_end",
    "min_elbow",
    "max_elbow",
    "shoulder_rise",
    "body_line_deg",
    "min_knee",
    "keypoint_conf",
    "view_confidence",
]


@pytest.fixture(scope="module")
def session_1213() -> dict:
    return json.loads((FIX / "coach" / "side_curl_1213.json").read_text(encoding="utf-8"))[
        "session"
    ]


def _both(claim: dict, session: dict, rules) -> list:
    """同一句，程序內兩個入口都問一次：C1–Cn（verify_claim）、報告一句的完整裁定（check_claim）。"""
    return [
        verify_claim(claim, session, rules, judge_results=JUDGE),
        check_claim(claim, session, rules, JUDGE),
    ]


@pytest.mark.parametrize("field", MISSING_1213)
def test_midterm_field_missing_from_the_real_backend_row_is_contradicted(
    session_1213, rules, field
):
    assert field not in session_1213["reps"][0]  # 夾具就是那一場：第 1 下沒有這欄
    for v in _both(_claim(1, field, 58.0), session_1213, rules):
        print(f"rep 1 {field} -> {v.verdict} {v.check} ({v.detail})")
        assert (v.verdict, v.check) == ("contradicted", "evidence")
        assert v.detail == f"unknown field {field!r} in rep 1"


def test_field_missing_only_from_that_rep_is_contradicted(session, rules):
    """同一場其他下有這欄，只有被引用的那一下沒有：照那一下判，不借別下的值。"""
    s = json.loads(json.dumps(session))
    del s["reps"][1]["min_elbow"]
    assert "min_elbow" in s["reps"][0]
    for v in _both(_claim(2, "min_elbow", 58.0), s, rules):
        assert (v.verdict, v.check) == ("contradicted", "evidence")
        assert v.detail == "unknown field 'min_elbow' in rep 2"
    for v in _both(_claim(1, "min_elbow", s["reps"][0]["min_elbow"]), s, rules):
        assert v.verdict == "supported", v.detail


def test_field_the_real_backend_row_has_is_still_checked(session_1213, rules):
    row = session_1213["reps"][0]
    for v in _both(_claim(1, "trunk_swing_deg", row["trunk_swing_deg"]), session_1213, rules):
        assert v.verdict == "supported", v.detail
    wrong = row["trunk_swing_deg"] + 30
    for v in _both(_claim(1, "trunk_swing_deg", wrong), session_1213, rules):
        assert (v.verdict, v.check) == ("contradicted", "evidence")
        assert v.detail.startswith("rep 1 trunk_swing_deg: claimed")


# ---- ROY-797：evidence 不是 list ----
GOOD_EV = {"rep": 2, "field": "min_elbow", "value": 58}
NOT_A_LIST = [
    5,
    3.0,
    True,
    0,
    False,
    "",
    "rep 2 min_elbow 58",
    {},
    GOOD_EV,
    (GOOD_EV,),  # 格式要是清單（和經 MCP 的 _objects 一樣）
]


@pytest.mark.parametrize("evidence", NOT_A_LIST, ids=_id)
def test_evidence_that_is_not_a_list_is_contradicted(session, rules, evidence):
    claim = {**_claim(2, "min_elbow", 58), "evidence": evidence}
    for v in _both(claim, session, rules):
        print(f"evidence={evidence!r} -> {v.verdict} {v.check} ({v.detail})")
        assert (v.verdict, v.check) == ("contradicted", "evidence")
        assert v.detail == f"malformed evidence {evidence!r}"


@pytest.mark.parametrize("evidence", [None, []], ids=_id)
def test_no_evidence_is_still_unsupported(session, rules, evidence):
    """沒有證據（None、空清單）不是格式錯：form 句照舊判 unsupported。"""
    claim = {**_claim(2, "min_elbow", 58), "evidence": evidence}
    for v in _both(claim, session, rules):
        assert (v.verdict, v.check) == ("unsupported", "evidence"), v.detail
    del claim["evidence"]
    for v in _both(claim, session, rules):
        assert (v.verdict, v.check) == ("unsupported", "evidence"), v.detail
