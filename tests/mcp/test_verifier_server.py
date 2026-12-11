"""ROY-683（D6b4）步驟 2：經主 MCP server 查核一句話（verifier_check_claim、verifier_rewrite）。

全部經 MCP（fastmcp Client 連 build_main() 或期中的 server），不直接呼叫 verify_claim。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import anyio
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp_server.server import mcp as midterm_mcp

FIX = Path(__file__).parent.parent / "fixtures"
SQUAT_ID = "fixture-squat-side-0001"  # 側拍深蹲（dominant_view side）
CURL_ID = "sample-bicep-0001"
KNEE_CLAIM = {
    "session_id": SQUAT_ID,
    "claim_text": "Your knees caved in on rep 1 (膝蓋內夾); keep them pushed out.",
    "claim_type": "form",
    "evidence": [{"rep": 1, "field": "min_knee", "value": 92}],
}
OLD_CASES = [  # 期中 tests/test_mcp_server.py:136-158
    {"session_id": CURL_ID, "claim_text": "You did 5 reps", "claim_type": "count"},
    {
        "session_id": CURL_ID,
        "claim_text": "Rep 1 elbow reached 54 degrees",
        "claim_type": "form",
        "evidence": [{"rep": 1, "field": "min_elbow", "value": 54}],
    },
]
MIDTERM_KEYS = {"claim_id", "verdict", "check", "detail", "reason", "checks"}


@pytest.fixture(autouse=True)
def runs(tmp_path, monkeypatch):
    sessions = tmp_path / "runs" / "sessions"
    sessions.mkdir(parents=True)
    shutil.copy(FIX / "verifier" / "squat_session_side.json", sessions / f"{SQUAT_ID}.json")
    shutil.copy(FIX / "mcp" / "runs" / "sessions" / f"{CURL_ID}.json", sessions)
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    monkeypatch.delenv("GC_XCHECK_HIGH", raising=False)
    monkeypatch.delenv("GC_XCHECK_LOW", raising=False)
    return tmp_path / "runs"


def _call(server, name: str, args: dict) -> dict:
    async def go():
        async with Client(server) as c:
            return (await c.call_tool(name, args)).data

    return anyio.run(go)


def _new(args: dict) -> dict:
    return _call(build_main(), "verifier_check_claim", args)


def _old(args: dict) -> dict:
    return _call(midterm_mcp, "check_claim", args)


def _show(label: str, out: dict) -> None:
    print(label, "=>", json.dumps(out, ensure_ascii=False))


# ---- 驗收 7：先紅：期中的工具經 MCP 查「膝蓋內夾」不是 unobservable ----
def test_midterm_tool_misses_knee_valgus_on_side_view():
    out = _old(KNEE_CLAIM)
    _show("midterm check_claim(knee valgus, side squat)", out)
    assert out["verdict"] != "unobservable"
    assert out["verdict"] == "supported"  # rule_id 寫死成 None，C3／C4 都沒機會跑


# ---- 驗收 8：後綠 ----
def test_new_tool_knee_valgus_on_side_view_is_unobservable():
    out = _new({**KNEE_CLAIM, "rule_id": "knee_valgus", "joint": "knee"})
    _show("verifier_check_claim(rule_id=knee_valgus)", out)
    assert (out["verdict"], out["check"], out["status"]) == ("unobservable", "view", "needs_action")
    assert out["reason_code"] == "view_unobservable"
    assert "required front, got side" in out["detail"]


def test_new_tool_invented_rule_is_unsupported():
    out = _new(
        {**KNEE_CLAIM, "claim_text": "Keep your elbow at 170 degrees", "rule_id": "elbow_170"}
    )
    _show("verifier_check_claim(rule_id=elbow_170)", out)
    assert (out["verdict"], out["check"]) == ("unsupported", "rule_exists")
    assert out["reason_code"] == "rule_exists_unsupported"


# ---- required_view：沒有 rule_id 時看句子的；有 rule_id 時以規則檔為準 ----
def test_required_view_without_rule_id():
    out = _new({**KNEE_CLAIM, "required_view": ["front"]})
    assert (out["verdict"], out["check"]) == ("unobservable", "view")
    assert _new({**KNEE_CLAIM, "required_view": "front"})["check"] == "view"
    assert _new({**KNEE_CLAIM, "required_view": ["side"]})["verdict"] == "supported"


def test_rule_file_wins_over_required_view():
    # depth_shallow 要 side／34，這一場是 side：句子亂給 front 也照規則檔
    args = {
        **KNEE_CLAIM,
        "rule_id": "depth_shallow",
        "required_view": ["front"],
        "claim_text": "Rep 1 was a bit shallow",
        "evidence": [{"rep": 1, "field": "min_knee", "value": 92}],
    }
    out = _new(args)
    assert out["check"] != "view"
    out = _new({**KNEE_CLAIM, "rule_id": "knee_valgus", "required_view": ["side"]})
    assert (out["verdict"], out["check"]) == ("unobservable", "view")


# ---- 驗收 9：舊行為保留 ----
@pytest.mark.parametrize("args", OLD_CASES, ids=["count_5", "min_elbow_54"])
def test_old_cases_same_on_new_tool(args):
    old, new = _old(args), _new(args)
    _show("midterm", old)
    _show("new", new)
    assert (new["verdict"], new["check"]) == (old["verdict"], old["check"])
    assert MIDTERM_KEYS | {"status"} <= set(new)
    assert set(old) <= set(new)


def test_old_case_values():
    bad, ok = (_new(a) for a in OLD_CASES)
    assert (bad["verdict"], bad["check"], bad["status"]) == (
        "contradicted",
        "count",
        "needs_action",
    )
    assert (ok["verdict"], ok["status"], ok["reason_code"]) == ("supported", "verified", None)
    assert bad["reason"] == bad["detail"] and bad["checks"] == ["count"]


# ---- 驗收 10：唯讀、不是假站、命名表 MATCH ----
def test_components_are_real_and_read_only(monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "on")
    comp = anyio.run(list_components, build_main())
    tool = next(t for t in comp["tools"] if t["name"] == "verifier_check_claim")
    prompt = next(p for p in comp["prompts"] if p["name"] == "verifier_rewrite")
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["meta"].get("stub") is False and prompt["meta"].get("stub") is False
    assert comp["namespaces"]["verifier"]["sources"] == ["verifier.py"]


def _run(args: list[str], **env) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args],
        cwd=REPO_ROOT,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_names_check_match():
    p = _run(["scripts/mcp_names_check.py"], GC_MCP_STUBS="on")
    print(p.stdout.strip().splitlines()[-1])
    assert p.returncode == 0 and "names: MATCH" in p.stdout


def test_list_shows_verifier_as_real():
    p = _run(["-m", "groundedcoach.mcp", "--list"], GC_MCP_STUBS="on")
    assert p.returncode == 0, p.stderr
    comp = json.loads(p.stdout)
    mine = [t for t in comp["tools"] + comp["prompts"] if t["namespace"] == "verifier"]
    print([(t["name"], t["meta"]) for t in mine])
    assert sorted(t["name"] for t in mine) == ["verifier_check_claim", "verifier_rewrite"]
    assert all(t["meta"].get("stub") is False for t in mine)


def test_bad_thresholds_stop_the_server():
    p = _run(["-m", "groundedcoach.mcp", "--list"], GC_XCHECK_HIGH="0.2", GC_XCHECK_LOW="0.5")
    print(p.stderr.strip())
    assert p.returncode == 1
    assert len(p.stderr.strip().splitlines()) == 1
    assert "GC_XCHECK_HIGH (0.2) must not be below GC_XCHECK_LOW (0.5)" in p.stderr


# ---- 驗收 11：改寫的提示詞 ----
def test_rewrite_prompt():
    facts = ["rep 1 trunk_swing_deg 7.2 (threshold 10)", "torso_swing: none, 0.80"]
    args = {
        "claim_text": "Your torso swung on rep 1.",
        "reason_code": "rule_model_disagree",
        "allowed_facts": json.dumps(facts),
    }

    async def go():
        async with Client(build_main()) as c:
            prompts = {p.name: p for p in await c.list_prompts()}
            got = await c.get_prompt("verifier_rewrite", args)
            return prompts["verifier_rewrite"], got.messages[0].content.text

    p, text = anyio.run(go)
    print(text)
    assert {a.name: a.required for a in p.arguments} == {
        "claim_text": True,
        "reason_code": True,
        "allowed_facts": False,
        "session_id": False,
    }
    assert "Your torso swung on rep 1." in text
    assert "rule_model_disagree" in text and "規則和決策模型對不上" in text
    assert (
        "- rep 1 trunk_swing_deg 7.2 (threshold 10)" in text and "- torso_swing: none, 0.80" in text
    )


def test_rewrite_prompt_plain_facts_and_session():
    async def go():
        async with Client(build_main()) as c:
            got = await c.get_prompt(
                "verifier_rewrite",
                {
                    "claim_text": "x",
                    "reason_code": "count_contradicted",
                    "allowed_facts": "reps_counted 2",
                    "session_id": CURL_ID,
                },
            )
            return got.messages[0].content.text

    text = anyio.run(go)
    assert "reps_counted 2" in text and f"Session: {CURL_ID}" in text
    assert "次數和 summary 的 reps_counted 不同" in text


def test_bad_session_files_give_one_line(runs):
    (runs / "sessions" / "broken.json").write_text("{not json", encoding="utf-8")
    (runs / "sessions" / "empty.json").write_text("[]", encoding="utf-8")

    async def go():
        out = []
        async with Client(build_main()) as c:
            for sid in ("broken", "empty"):
                with pytest.raises(ToolError) as e:
                    await c.call_tool("verifier_check_claim", {**KNEE_CLAIM, "session_id": sid})
                out.append(str(e.value))
        return out

    broken, empty = anyio.run(go)
    assert broken == "session broken is not valid JSON"
    assert empty == "session empty has no exercise or summary"
    assert str(runs) not in broken + empty


# ---- 驗收 12：已知會被擋；之後的呼叫仍正常 ----
@pytest.mark.parametrize(
    ("args", "msg"),
    [
        ({**KNEE_CLAIM, "session_id": "no-such-session"}, "session not found: no-such-session"),
        ({**KNEE_CLAIM, "session_id": "../etc/passwd"}, "session not found: ../etc/passwd"),
        (
            {**KNEE_CLAIM, "evidence": "rep 1 min_knee 92"},
            "evidence must be a list of objects, got str",
        ),
        ({**KNEE_CLAIM, "evidence": {"rep": 1}}, "evidence must be a list of objects, got dict"),
        ({**KNEE_CLAIM, "evidence": [1, 2]}, "evidence must be a list of objects, got list"),
        ({**KNEE_CLAIM, "required_view": 3}, "required_view must be a string or a list of strings"),
    ],
    ids=[
        "unknown_session",
        "path_traversal",
        "evidence_str",
        "evidence_dict",
        "evidence_items",
        "bad_view",
    ],
)
def test_known_blocked_then_next_call_works(args, msg):
    async def go():
        async with Client(build_main()) as c:
            with pytest.raises(ToolError) as e:
                await c.call_tool("verifier_check_claim", args)
            after = (await c.call_tool("verifier_check_claim", OLD_CASES[0])).data
            return str(e.value), after

    err, after = anyio.run(go)
    print(err)
    assert msg in err and "\n" not in err
    assert after["check"] == "count"
