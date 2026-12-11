"""X5 彎舉題庫（ROY-608）的出題約定：D4 格式檢查之外，題目內容要守的幾條。

約定寫在 docs/standards/bicep_curl.md。D4 的格式檢查在 test_loader.py 的
test_repo_exercise_files_pass_the_format_check，這裡不重複。
"""

from __future__ import annotations

import json
import re

import anyio
import pytest
from fastmcp import Client

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.mcp import build_main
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


# ---- 經主 MCP server 的 judge_ask_rep（ROY-606，假模型）問真題庫 ----

SESSION_FIXTURE = REPO_ROOT / "contracts" / "fixtures" / "session" / "bicep_curl.json"


def _ask_rep(tmp_path, monkeypatch, answers: dict) -> dict[str, dict]:
    """C1 的 session 範例（3/4 側面）第 2 下，用真的 bicep_curl 題庫問；回 {題號: 結果}。"""
    runs = tmp_path / "runs"
    session = json.loads(SESSION_FIXTURE.read_text("utf-8"))
    for k in session["keyframes"]:
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9")
    (runs / "sessions").mkdir()
    (runs / "sessions" / f"{session['session_id']}.json").write_text(json.dumps(session), "utf-8")
    script = tmp_path / "fake.json"
    script.write_text(json.dumps({"answers": answers}), "utf-8")
    for name in (
        "GC_JUDGE_PROVIDER",
        "GC_JUDGE_YES_MIN",
        "GC_JUDGE_NO_MAX",
        "GC_JUDGE_VISIBLE_MIN",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("GC_EXERCISES_DIR", raising=False)  # 真題庫
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(script))
    args = {
        "session_id": session["session_id"],
        "exercise": "bicep_curl",
        "rep": 2,
        "keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top"],
    }

    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool("judge_ask_rep", args, raise_on_error=False)

    res = anyio.run(go)
    assert not res.is_error, res.content[0].text
    return {r["question_id"]: r for r in res.structured_content["result"]}


def test_close_up_with_head_and_feet_cut_off_is_still_judged(tmp_path, monkeypatch):
    """PM 12/11：頭腳入鏡是單選、不對到規則，只是拍攝提醒，不擋判斷。"""
    cut_off = {"in_frame": 0.03, "cut_off": 0.95, "cannot_tell": 0.02}
    r = _ask_rep(tmp_path, monkeypatch, {"whole_body_in_frame": cut_off})
    assert r["whole_body_in_frame"]["kind"] == "form"
    assert r["whole_body_in_frame"]["verdict"] == "cut_off"
    assert r["arm_visible"]["kind"] == "visibility"
    assert r["upper_arm_swing"]["judgeable"] and r["torso_swing"]["judgeable"]
    assert r["elbow_flare"]["reason"] == "view_not_supported"  # 3/4 側面不問手肘外飄


def test_hidden_arm_makes_the_whole_rep_unjudgeable(tmp_path, monkeypatch):
    r = _ask_rep(tmp_path, monkeypatch, {"arm_visible": {"true": 0.2, "false": 0.8}})
    asked_form = [
        q for q, x in r.items() if x["kind"] == "form" and x["reason"] != "view_not_supported"
    ]
    assert asked_form and all(r[q]["reason"] == "not_visible" for q in asked_form)
