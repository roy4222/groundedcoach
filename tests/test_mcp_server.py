"""AC-26～AC-29：官方 SDK client 經 stdio 連真的 server 子程序。"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from groundedcoach.errors import GCError
from groundedcoach.mcp_server.audit import assert_readonly_toolnames
from groundedcoach.schema import REP_ROW_FIELDS

FIX = Path(__file__).parent / "fixtures"
SESSION_ID = "sample-bicep-0001"


@pytest.fixture
def runs_dir(tmp_path):
    dst = tmp_path / "runs"
    shutil.copytree(FIX / "mcp" / "runs", dst, ignore=shutil.ignore_patterns("mcp_audit.jsonl"))
    return dst


def _run(runs_dir, coro_fn):
    env = os.environ.copy()
    env["GC_RUNS_DIR"] = str(runs_dir)
    env["GC_EXERCISES_DIR"] = str(FIX / "mcp" / "exercises")
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "groundedcoach.mcp_server"], env=env
    )

    async def main():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                return await coro_fn(s)

    return anyio.run(main)


def _text(res):
    return res.content[0].text


def test_list_tools_and_templates(runs_dir):
    async def go(s):
        tools = await s.list_tools()
        tpl = await s.list_resource_templates()
        return sorted(t.name for t in tools.tools), [t.uri_template for t in tpl.resource_templates]

    names, templates = _run(runs_dir, go)
    assert names == ["check_claim", "get_rep_table", "get_session"]
    assert templates == ["rules://{exercise}"]
    assert_readonly_toolnames(names)


def test_tools_return_fixture_and_survive_error(runs_dir):
    expected = json.loads((FIX / "session_sample.json").read_text(encoding="utf-8"))

    async def go(s):
        sess = await s.call_tool("get_session", {"session_id": SESSION_ID})
        reps = await s.call_tool("get_rep_table", {"session_id": SESSION_ID})
        claim = await s.call_tool(
            "check_claim",
            {"session_id": SESSION_ID, "claim_text": "You did 5 reps", "claim_type": "count"},
        )
        bad = await s.call_tool("get_session", {"session_id": "nope"})
        after = await s.call_tool("get_rep_table", {"session_id": SESSION_ID})
        return sess, reps, claim, bad, after

    sess, reps, claim, bad, after = _run(runs_dir, go)
    assert json.loads(_text(sess)) == expected
    rows = json.loads(_text(reps))
    assert len(rows) == 3
    # 期中的範例檔：前 18 欄相同，D13、D2d 起新增的欄可以沒有
    assert all(tuple(r)[:18] == REP_ROW_FIELDS[:18] for r in rows)
    assert all(set(r) <= set(REP_ROW_FIELDS) for r in rows)
    c = json.loads(_text(claim))
    assert c["verdict"] in ("supported", "contradicted", "unsupported", "unobservable")
    assert bad.is_error and "session not found: nope" in _text(bad)
    assert not after.is_error


def test_resource(runs_dir):
    async def go(s):
        ok = await s.read_resource("rules://bicep_curl")
        try:
            await s.read_resource("rules://nope")
            err = None
        except Exception as e:  # noqa: BLE001 - SDK 的錯誤型別不固定，只看訊息
            err = str(e)
        again = await s.read_resource("rules://bicep_curl")
        return ok, err, again

    ok, err, again = _run(runs_dir, go)
    rules = json.loads(ok.contents[0].text)
    assert "counter" in rules and "form_checks" in rules
    assert err is not None and "unknown exercise: nope" in err
    assert again.contents[0].text == ok.contents[0].text


def test_audit_readonly(runs_dir):
    sess_dir = runs_dir / "sessions"
    before = {p.name: p.stat().st_mtime_ns for p in sess_dir.iterdir()}

    async def go(s):
        await s.call_tool("get_session", {"session_id": SESSION_ID})
        await s.call_tool("get_rep_table", {"session_id": SESSION_ID})
        await s.call_tool(
            "check_claim", {"session_id": SESSION_ID, "claim_text": "x", "claim_type": "form"}
        )
        await s.read_resource("rules://bicep_curl")

    _run(runs_dir, go)
    rows = [
        json.loads(line)
        for line in (runs_dir / "mcp_audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 4
    for r in rows:
        assert set(r) == {"ts", "kind", "name", "args", "ok", "ms"}
    assert {p.name: p.stat().st_mtime_ns for p in sess_dir.iterdir()} == before


def test_audit_readonly_names_guard():
    assert_readonly_toolnames(["get_session"])
    with pytest.raises(GCError):
        assert_readonly_toolnames(["get_session", "write_session"])


def test_check_claim_real(runs_dir):
    async def go(s):
        bad = await s.call_tool(
            "check_claim",
            {"session_id": SESSION_ID, "claim_text": "You did 5 reps", "claim_type": "count"},
        )
        ok = await s.call_tool(
            "check_claim",
            {
                "session_id": SESSION_ID,
                "claim_text": "Rep 1 elbow reached 54 degrees",
                "claim_type": "form",
                "evidence": [{"rep": 1, "field": "min_elbow", "value": 54}],
            },
        )
        return bad, ok

    bad, ok = _run(runs_dir, go)
    c = json.loads(_text(bad))
    print("check_claim(count 5) =>", json.dumps(c, ensure_ascii=False))
    assert c["verdict"] == "contradicted" and c["check"] == "count"
    assert c["reason"] != "verifier_stub"
    assert json.loads(_text(ok))["verdict"] == "supported"
