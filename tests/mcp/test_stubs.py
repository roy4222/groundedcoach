"""ROY-677（D1c）：命名表上缺的元件由假站補上（驗收第 1、2、5、6 條）。

全部經 D1a 的 build_main 跑真的 fastmcp mount（鎖版 4.0.3），不 mock。
合約用 tests/fixtures/contracts_mini（結構照 contracts/），複製到暫存資料夾再用。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import anyio
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from groundedcoach.contracts import load_naming_table
from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.stubs import (
    STUB_SOURCE,
    listed_names,
    names_diff,
    stubbed_names,
    table_names,
)

MINI = Path(__file__).resolve().parent.parent / "fixtures" / "contracts_mini"

# 只實作一半的真 profile server：有 get，沒有 save、沒有 resource 模板
REAL_PROFILE = """\
from fastmcp import FastMCP

NAMESPACE = "profile"
server = FastMCP("profile")


@server.tool(annotations={"readOnlyHint": True})
def get(user_id: str) -> dict:
    return {"user_id": user_id, "level": "advanced", "is_default": False}
"""


def _mini(tmp_path: Path, monkeypatch) -> Path:
    d = tmp_path / "contracts"
    shutil.copytree(MINI, d)
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d))
    return d


@pytest.fixture
def cdir(tmp_path, monkeypatch) -> Path:
    """迷你合約＋假站打開（蓋掉 tests/mcp/conftest.py 的預設 off）。"""
    d = _mini(tmp_path, monkeypatch)
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)
    monkeypatch.delenv("GC_MCP_STUB_DELAY_MS", raising=False)
    return d


@pytest.fixture
def servers(tmp_path) -> Path:
    d = tmp_path / "servers"
    d.mkdir()
    return d


def _fixture(cdir: Path, rel: str):
    return json.loads((cdir / "fixtures" / rel).read_text(encoding="utf-8"))


def _json(result) -> object:
    """工具回傳的 JSON 原文（空物件時 fastmcp client 的 .data 是 None，所以讀 content）。"""
    return json.loads(result.content[0].text)


def _by_name(components: dict) -> dict[str, dict]:
    out = {}
    for key, field in (("tools", "name"), ("resources", "uri"), ("templates", "uri_template")):
        out.update({item[field]: item for item in components[key]})
    out.update({item["name"]: item for item in components["prompts"]})
    return out


def test_conftest_defaults_stubs_off_and_on_brings_them_back(tmp_path, servers, monkeypatch):
    """conftest 讓 tests/mcp 預設 GC_MCP_STUBS=off（D1a 的測試比清單用）；打開後假元件就出現。"""
    _mini(tmp_path, monkeypatch)
    assert os.environ["GC_MCP_STUBS"] == "off"
    off = anyio.run(list_components, build_main(servers_dir=servers))
    assert stubbed_names(off) == []
    assert listed_names(off) == {
        "tools": set(),
        "resources": set(),
        "templates": set(),
        "prompts": set(),
    }

    monkeypatch.setenv("GC_MCP_STUBS", "on")
    on = anyio.run(list_components, build_main(servers_dir=servers))
    expected = sorted(name for names in table_names(load_naming_table()).values() for name in names)
    assert stubbed_names(on) == expected
    assert len(expected) == 11


def test_every_missing_name_is_stubbed(cdir, servers):
    main = build_main(servers_dir=servers)
    comp = anyio.run(list_components, main)
    table = load_naming_table()

    assert listed_names(comp) == table_names(table)  # 一個不少、一個不多；延後項目不在
    assert "judge_classify_rep" not in _by_name(comp)
    assert names_diff(comp, table).ok
    items = _by_name(comp)
    assert all(item["meta"]["stub"] is True for item in items.values())
    assert {ns: v["sources"] for ns, v in comp["namespaces"].items()} == {
        ns: [STUB_SOURCE]
        for ns in ("coach", "judge", "profile", "session", "standards", "verifier")
    }
    # 唯讀／寫入照命名表標（D1a 的守門看這個）；audit 照抄
    assert items["judge_ask_rep"]["annotations"]["readOnlyHint"] is True
    assert items["profile_save"]["annotations"]["readOnlyHint"] is False
    assert items["profile_save"]["meta"]["audit"] == "redact_args"
    assert items["profile_save"]["meta"]["owner_ticket"] == "ROY-675"
    # 沒有範例檔的標 stub_no_example，有的不標
    assert items["verifier_check_claim"]["meta"]["stub_no_example"] is True
    assert items["session_save_report"]["meta"]["stub_no_example"] is True
    assert "stub_no_example" not in items["profile_get"]["meta"]


def test_stubs_return_contract_examples(cdir, servers):
    main = build_main(servers_dir=servers)

    async def go():
        async with Client(main) as c:
            ask = await c.call_tool(
                "judge_ask_rep", {"session_id": "s1", "rep": 1, "keyframe_ids": ["rep1_bottom"]}
            )
            reps = await c.call_tool("session_get_rep_table", {"session_id": "s1"})
            claim = await c.call_tool(
                "verifier_check_claim", {"session_id": "s1", "claim_text": "x"}
            )
            profile = await c.read_resource("user://profile/demo_user")
            index = await c.read_resource("gc://standards/index")
            prompt = await c.get_prompt("coach_report", {"session_id": "s1"})
            return ask.data, reps.data, _json(claim), profile, index, prompt

    ask, reps, claim, profile, index, prompt = anyio.run(go)
    assert ask == [_fixture(cdir, "judge_result/rep1.json")]  # 單一物件的範例包成陣列
    assert reps == _fixture(cdir, "session/bicep_curl.json")["reps"]  # JSON 指標 #/reps
    assert claim == {}  # 命名表 example: null → 空物件
    assert json.loads(profile[0].text) == _fixture(cdir, "user_profile/default.json")
    assert profile[0].mime_type == "application/json"
    assert json.loads(index[0].text) == {}
    text = prompt.messages[0].content.text
    assert text.startswith("[stub] coach_report：假站提示詞，真的由 ROY-654 實作。")
    assert '"session_id": "s1"' in text


def test_half_real_server_keeps_the_list_complete(cdir, servers):
    (servers / "profile.py").write_text(REAL_PROFILE, encoding="utf-8")
    main = build_main(servers_dir=servers)
    comp = anyio.run(list_components, main)
    items = _by_name(comp)

    assert listed_names(comp) == table_names(load_naming_table())
    assert [t["name"] for t in comp["tools"]].count("profile_get") == 1  # 真的在，就不起假的
    assert items["profile_get"]["meta"]["stub"] is False
    assert items["profile_save"]["meta"]["stub"] is True
    assert items["user://profile/{user_id}"]["meta"]["stub"] is True
    assert all(isinstance(item["meta"]["stub"], bool) for item in items.values())
    assert comp["namespaces"]["profile"]["sources"] == ["profile.py", STUB_SOURCE]

    async def go():
        async with Client(main) as c:
            tools = {t.name: t for t in await c.list_tools()}
            real = await c.call_tool("profile_get", {"user_id": "demo_user"})
            return tools, real.data

    tools, real = anyio.run(go)
    assert real == {"user_id": "demo_user", "level": "advanced", "is_default": False}
    assert tools["profile_get"].meta["stub"] is False  # client 從 _meta 也看得到
    assert tools["profile_save"].meta["stub"] is True


def test_stubs_off_leaves_gaps(cdir, servers, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")
    (servers / "profile.py").write_text(REAL_PROFILE, encoding="utf-8")
    main = build_main(servers_dir=servers)
    comp = anyio.run(list_components, main)

    assert listed_names(comp) == {
        "tools": {"profile_get"},
        "resources": set(),
        "templates": set(),
        "prompts": set(),
    }
    assert "stub" not in comp["tools"][0]["meta"]  # 關掉時完全不動主 server：不補也不標
    diff = names_diff(comp, load_naming_table())
    assert not diff.ok
    assert "judge_ask_rep" in diff.missing["tools"]
    assert diff.missing["templates"] == [
        "gc://standards/rules/{exercise}",
        "user://profile/{user_id}",
    ]


def test_delay_applies_to_every_stub_call_only(cdir, servers, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", "200")
    (servers / "profile.py").write_text(REAL_PROFILE, encoding="utf-8")
    main = build_main(servers_dir=servers)
    calls = {
        "judge_ask_rep": lambda c: c.call_tool(
            "judge_ask_rep", {"session_id": "s1", "rep": 1, "keyframe_ids": []}
        ),
        "profile_save": lambda c: c.call_tool(
            "profile_save", {"user_id": "demo_user", "profile": {}}
        ),
        "user://profile/demo_user": lambda c: c.read_resource("user://profile/demo_user"),
        "coach_report": lambda c: c.get_prompt("coach_report", {"session_id": "s1"}),
        "profile_get（真的）": lambda c: c.call_tool("profile_get", {"user_id": "demo_user"}),
    }

    async def go():
        elapsed = {}
        async with Client(main) as c:
            for name, call in calls.items():
                start = time.perf_counter()
                await call(c)
                elapsed[name] = (time.perf_counter() - start) * 1000
        return elapsed

    elapsed = anyio.run(go)
    print("elapsed_ms =", {k: round(v, 1) for k, v in elapsed.items()})
    real = elapsed.pop("profile_get（真的）")
    assert all(ms >= 200 for ms in elapsed.values()), elapsed
    assert real < 200


def _snapshot(*roots: Path) -> dict[str, tuple[int, int] | None]:
    """檔案記大小與修改時間；資料夾只記在不在（裡面多了檔，資料夾的修改時間本來就會變）。"""
    return {
        str(p): (p.stat().st_size, p.stat().st_mtime_ns) if p.is_file() else None
        for root in roots
        if root.exists()
        for p in sorted(root.rglob("*"))
    }


def test_write_stubs_return_examples_and_write_nothing(cdir, servers, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.chdir(work)
    main = build_main(servers_dir=servers)
    audit = runs / "mcp_audit.jsonl"  # D1a 步驟 2 的稽核：每次呼叫寫一列，不是假站落檔
    before = _snapshot(tmp_path)
    assert str(audit) not in before

    async def go():
        async with Client(main) as c:
            saved = await c.call_tool(
                "profile_save", {"user_id": "demo_user", "profile": {"level": "advanced"}}
            )
            report = await c.call_tool(
                "session_save_report", {"user_id": "demo_user", "session_id": "s1", "report": {}}
            )
            return saved.data, _json(report)

    saved, report = anyio.run(go)
    assert saved == _fixture(cdir, "user_profile/default.json")  # 回範例，不是回傳進來的值
    assert report == {}
    after = _snapshot(tmp_path)
    after.pop(str(audit))
    assert after == before  # 稽核檔以外（含 runs、工作目錄、合約）一個檔都沒變

    text = audit.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in text.splitlines()]
    assert [(r["name"], r["ok"]) for r in rows] == [
        ("profile_save", True),
        ("session_save_report", True),
    ]  # 稽核檔正好多 2 列
    assert rows[0]["args"] == ["profile", "user_id"]  # 命名表 audit: redact_args → 只記鍵名
    assert "advanced" not in text  # profile 的值不進稽核檔


def test_bad_arguments_fail_like_a_real_tool(cdir, servers):
    main = build_main(servers_dir=servers)

    async def go():
        async with Client(main) as c:
            errors = []
            for name, args in (
                ("judge_ask_rep", {"session_id": "s1", "rep": 1}),
                ("profile_get", {"user_id": "No!"}),
            ):
                with pytest.raises(ToolError) as e:
                    await c.call_tool(name, args)
                errors.append(str(e.value))
            with pytest.raises(Exception, match="缺必填參數：session_id"):
                await c.get_prompt("coach_report", {})
            return errors

    missing_arg, bad_pattern = anyio.run(go)
    assert "judge_ask_rep 的參數不合命名表" in missing_arg
    assert "'keyframe_ids' is a required property" in missing_arg
    assert "does not match '^[a-z0-9_-]{3,64}$'" in bad_pattern


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("GC_MCP_STUBS", "maybe", "GC_MCP_STUBS 只能是 on 或 off"),
        ("GC_MCP_STUB_DELAY_MS", "fast", "GC_MCP_STUB_DELAY_MS 要是整數"),
        ("GC_MCP_STUB_DELAY_MS", "-1", "GC_MCP_STUB_DELAY_MS 不能是負的"),
    ],
)
def test_bad_settings_stop_startup(cdir, servers, monkeypatch, name, value, message):
    monkeypatch.setenv(name, value)
    with pytest.raises(GCError, match=message):
        build_main(servers_dir=servers)


def test_missing_naming_table_stops_startup(tmp_path, servers, monkeypatch):
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(tmp_path / "no-contracts"))
    with pytest.raises(GCError, match="找不到 MCP 命名表"):
        build_main(servers_dir=servers)


def test_build_main_inside_a_running_event_loop(cdir, servers):
    """build_main 是同步的；在 async 程式裡呼叫時，假站照樣補得上。"""

    async def go():
        main = build_main(servers_dir=servers)
        return await list_components(main)

    comp = anyio.run(go)
    assert listed_names(comp) == table_names(load_naming_table())
