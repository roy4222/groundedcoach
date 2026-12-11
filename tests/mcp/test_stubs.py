"""ROY-677（D1c）：命名表上缺的元件由假站補上（驗收第 1、2、5、6 條）。

全部經 D1a 的 build_main 跑真的 fastmcp mount（鎖版 4.0.3），不 mock。
命名表與範例檔用 repo 的正本（contracts/），預期值從命名表算，不寫死；
正本還沒有的情況（單一物件包成陣列、範例壞了改用同名備援）直接測 stub_payload。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import anyio
import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from groundedcoach import contracts
from groundedcoach.contracts import NamingEntry, load_naming_table
from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.stubs import (
    STUB_SOURCE,
    build_stub_servers,
    listed_names,
    names_diff,
    stub_payload,
    stubbed_names,
    table_names,
)

# 只實作一半的真 profile server：有 get，沒有 save、get_policy、resource 模板
REAL_PROFILE = """\
from fastmcp import FastMCP

NAMESPACE = "profile"
server = FastMCP("profile")


@server.tool(annotations={"readOnlyHint": True})
def get(user_id: str) -> dict:
    return {"user_id": user_id, "level": "advanced", "is_default": False}
"""


@pytest.fixture
def stubs_on(monkeypatch) -> list[NamingEntry]:
    """repo 的命名表＋假站打開（蓋掉 tests/mcp/conftest.py 的預設 off）；回命名表。"""
    monkeypatch.delenv("GC_CONTRACTS_DIR", raising=False)
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)
    monkeypatch.delenv("GC_MCP_STUB_DELAY_MS", raising=False)
    return load_naming_table()


@pytest.fixture
def servers(tmp_path) -> Path:
    d = tmp_path / "servers"
    d.mkdir()
    return d


def _entry(table: list[NamingEntry], mounted: str) -> NamingEntry:
    return next(e for e in table if e.mounted == mounted)


def _json(result) -> object:
    """工具回傳的 JSON 原文（空物件時 fastmcp client 的 .data 是 None，所以讀 content）。"""
    return json.loads(result.content[0].text)


def _by_name(components: dict) -> dict[str, dict]:
    out = {}
    for key, field in (("tools", "name"), ("resources", "uri"), ("templates", "uri_template")):
        out.update({item[field]: item for item in components[key]})
    out.update({item["name"]: item for item in components["prompts"]})
    return out


def _all(names: dict[str, set[str]]) -> list[str]:
    return sorted(n for group in names.values() for n in group)


def test_conftest_defaults_stubs_off_and_on_brings_them_back(servers, monkeypatch):
    """conftest 讓 tests/mcp 預設 GC_MCP_STUBS=off（D1a 的測試比清單用）；打開後假元件就出現。"""
    monkeypatch.delenv("GC_CONTRACTS_DIR", raising=False)
    assert os.environ["GC_MCP_STUBS"] == "off"
    off = anyio.run(list_components, build_main(servers_dir=servers))
    assert stubbed_names(off) == []
    assert _all(listed_names(off)) == []

    monkeypatch.setenv("GC_MCP_STUBS", "on")
    on = anyio.run(list_components, build_main(servers_dir=servers))
    expected = _all(table_names(load_naming_table()))
    assert stubbed_names(on) == expected
    assert len(expected) > 0


def test_every_missing_name_is_stubbed(stubs_on, servers):
    table = stubs_on
    comp = anyio.run(list_components, build_main(servers_dir=servers))
    items = _by_name(comp)

    assert listed_names(comp) == table_names(table)  # 一個不少、一個不多
    assert names_diff(comp, table).ok
    assert not set(_all(table_names(table, deferred=True))) & set(items)  # 延後項目不起假站
    assert all(item["meta"]["stub"] is True for item in items.values())
    assert {ns: v["sources"] for ns, v in comp["namespaces"].items()} == {
        e.namespace: [STUB_SOURCE] for e in table if not e.deferred
    }
    # 唯讀／寫入照命名表標（D1a 的守門看這個）；audit、負責票照抄
    for e in table:
        if e.kind == "tool" and not e.deferred:
            assert items[e.mounted]["annotations"]["readOnlyHint"] is e.read_only, e.mounted
    # 每個元件：負責票、audit 照抄；用了哪份範例（或沒有範例）和 stub_payload 一致
    for e in table:
        if e.deferred:
            continue
        meta = items[e.mounted]["meta"]
        assert meta["owner_ticket"] == e.owner_ticket, e.mounted
        assert meta.get("audit") == e.audit, e.mounted
        if e.kind != "prompt":
            payload = stub_payload(e)
            assert meta.get("stub_example") == payload.example, e.mounted
            assert meta.get("stub_no_example", False) is (payload.example is None), e.mounted


def test_stubs_return_contract_examples(stubs_on, servers):
    table = stubs_on
    main = build_main(servers_dir=servers)

    async def go():
        async with Client(main) as c:
            reps = await c.call_tool("session_get_rep_table", {"session_id": "s1"})
            keyframes = await c.call_tool("vision_get_keyframes", {"session_id": "s1"})
            claim = await c.call_tool(
                "verifier_check_claim", {"session_id": "s1", "claim_text": "x"}
            )
            profile = await c.read_resource("user://profile/demo_user")
            prompt = await c.get_prompt(
                "coach_report", {"session_id": "s1", "user_id": "demo_user"}
            )
            metas = [reps.meta, keyframes.meta, claim.meta, profile[0].meta, prompt.meta]
            return reps.data, keyframes.data, _json(claim), profile, prompt, metas

    reps, keyframes, claim, profile, prompt, metas = anyio.run(go)
    # 回應本身也標 stub（D1d 從這裡填 mcp_call 事件的 stub；ROY-727）
    assert [(m or {}).get("stub") for m in metas] == [True] * 5
    assert reps == contracts.load_example(_entry(table, "session_get_rep_table").example)
    assert keyframes == contracts.load_example(_entry(table, "vision_get_keyframes").example)
    assert claim == stub_payload(_entry(table, "verifier_check_claim")).data
    template = _entry(table, "user://profile/{user_id}")
    assert json.loads(profile[0].text) == stub_payload(template).data
    assert profile[0].mime_type == "application/json"
    text = prompt.messages[0].content.text
    owner = _entry(table, "coach_report").owner_ticket
    assert text.startswith(f"[stub] coach_report：假站提示詞，真的由 {owner} 實作。")
    assert '"session_id": "s1"' in text


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _tool(mounted: str, local: str, returns: str | None, example: str | None) -> NamingEntry:
    return NamingEntry(
        namespace=mounted.split("_")[0],
        kind="tool",
        mounted=mounted,
        local=local,
        description="",
        params=(),
        returns=returns,
        example=example,
        read_only=True,
        audit=None,
        owner_ticket="ROY-0",
        deferred=False,
        source="t.json",
    )


def test_null_example_returns_empty_object_and_is_flagged(tmp_path):
    """命名表 example: null、也沒有同名範例檔 → 回空物件，清單標 stub_no_example。"""
    entry = _tool("verifier_check_claim", "check_claim", None, None)
    main = FastMCP("t")
    for namespace, server in build_stub_servers([entry], contracts_dir=tmp_path).items():
        main.mount(server, namespace=namespace)

    async def go():
        async with Client(main) as c:
            tools = {t.name: t for t in await c.list_tools()}
            return tools, _json(await c.call_tool("verifier_check_claim", {}))

    tools, data = anyio.run(go)
    assert data == {}
    assert tools["verifier_check_claim"].meta["stub_no_example"] is True


def test_stub_payload_wraps_single_example_for_array_returns(tmp_path):
    one = {"rep": 1, "question_id": "trunk_swing"}
    _write(tmp_path / "fixtures/judge_result/rep1.json", one)
    entry = _tool("judge_ask_rep", "ask_rep", "judge_result[]", "contracts/fixtures/judge_result/")
    payload = stub_payload(entry, contracts_dir=tmp_path)
    assert payload.data == [one]
    assert payload.example == "contracts/fixtures/judge_result/"


def test_stub_payload_keeps_error_when_falling_back_to_same_name(tmp_path):
    """命名表的範例壞了、改用同名備援：回備援資料，但壞掉的原因照樣帶著（--all-stubs 判 FAIL）。"""
    _write(tmp_path / "fixtures/user_profile/default.json", {"user_id": "demo_user"})
    _write(tmp_path / "fixtures/profile_get/default.json", {"user_id": "fallback"})
    entry = _tool(
        "profile_get", "get", "user_profile", "contracts/fixtures/user_profile/default.json#/nope"
    )
    payload = stub_payload(entry, contracts_dir=tmp_path)
    assert payload.data == {"user_id": "fallback"}
    assert payload.example == "contracts/fixtures/profile_get/"
    assert "JSON 指標 /nope 找不到值" in payload.error


def test_half_real_server_keeps_the_list_complete(stubs_on, servers):
    (servers / "profile.py").write_text(REAL_PROFILE, encoding="utf-8")
    main = build_main(servers_dir=servers)
    comp = anyio.run(list_components, main)
    items = _by_name(comp)

    assert listed_names(comp) == table_names(stubs_on)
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
            fake = await c.call_tool("profile_save", {"user_id": "demo_user", "profile": {}})
            return tools, real.data, real.meta, fake.meta

    tools, real, real_meta, fake_meta = anyio.run(go)
    assert real == {"user_id": "demo_user", "level": "advanced", "is_default": False}
    assert "stub" not in (real_meta or {}) and fake_meta["stub"] is True  # 真的回應不標
    assert tools["profile_get"].meta["stub"] is False  # client 從 _meta 也看得到
    assert tools["profile_save"].meta["stub"] is True


def test_stubs_off_leaves_gaps(stubs_on, servers, monkeypatch):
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
    diff = names_diff(comp, stubs_on)
    assert not diff.ok
    expected = table_names(stubs_on)
    assert diff.missing["tools"] == sorted(expected["tools"] - {"profile_get"})
    assert diff.missing["templates"] == sorted(expected["templates"])
    assert diff.missing["prompts"] == sorted(expected["prompts"])


def test_delay_applies_to_every_stub_call_only(stubs_on, servers, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", "200")
    (servers / "profile.py").write_text(REAL_PROFILE, encoding="utf-8")
    main = build_main(servers_dir=servers)
    calls = {
        "judge_ask_rep": lambda c: c.call_tool(
            "judge_ask_rep",
            {"session_id": "s1", "exercise": "bicep_curl", "rep": 1, "keyframe_ids": []},
        ),
        "profile_save": lambda c: c.call_tool(
            "profile_save", {"user_id": "demo_user", "profile": {}}
        ),
        "user://profile/demo_user": lambda c: c.read_resource("user://profile/demo_user"),
        "coach_report": lambda c: c.get_prompt(
            "coach_report", {"session_id": "s1", "user_id": "demo_user"}
        ),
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


def _write_tool(namespace: str, local: str, params: list[dict], example: str, **extra) -> dict:
    return {
        "namespace": namespace,
        "tools": [
            {
                "local_name": local,
                "mounted_name": f"{namespace}_{local}",
                "params": params,
                "returns": None,
                "read_only": False,
                "example": example,
                "owner_ticket": "ROY-0",
                "verified": False,
                "deferred": False,
                **extra,
            }
        ],
        "resources": [],
        "prompts": [],
    }


_USER = {"name": "user_id", "type": "string", "required": True, "pattern": "^[a-z0-9_-]{3,64}$"}


def test_write_stubs_return_examples_and_write_nothing(servers, tmp_path, monkeypatch):
    """寫入類假工具回範例、不落檔；合約用暫存的迷你命名表，所以合約資料夾也在快照裡。"""
    cdir = tmp_path / "contracts"
    profile_example = {"user_id": "demo_user", "level": "beginner", "is_default": True}
    report_example = {"session_id": "s1", "summary": "示範報告"}
    _write(cdir / "fixtures/user_profile/default.json", profile_example)
    _write(cdir / "fixtures/report/demo.json", report_example)
    profile = {"name": "profile", "type": "object", "required": True}
    _write(
        cdir / "mcp/profile.json",
        _write_tool(
            "profile",
            "save",
            [_USER, profile],
            "contracts/fixtures/user_profile/",
            audit="redact_args",
        ),
    )
    report = {"name": "report", "type": "object", "required": True}
    _write(
        cdir / "mcp/session.json",
        _write_tool("session", "save_report", [_USER, report], "contracts/fixtures/report/"),
    )
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(cdir))
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)
    monkeypatch.delenv("GC_MCP_STUB_DELAY_MS", raising=False)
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
            stored = await c.call_tool(
                "session_save_report",
                {"user_id": "demo_user", "report": {"session_id": "s9", "summary": "傳進來的"}},
            )
            return _json(saved), _json(stored)

    saved, stored = anyio.run(go)
    assert saved == profile_example  # 回範例，不是回傳進來的值
    assert stored == report_example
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


def test_bad_arguments_fail_like_a_real_tool(stubs_on, servers):
    main = build_main(servers_dir=servers)

    async def go():
        async with Client(main) as c:
            errors = []
            for name, args in (
                ("judge_ask_rep", {"session_id": "s1", "exercise": "bicep_curl", "rep": 1}),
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
def test_bad_settings_stop_startup(stubs_on, servers, monkeypatch, name, value, message):
    monkeypatch.setenv(name, value)
    with pytest.raises(GCError, match=message):
        build_main(servers_dir=servers)


def test_missing_naming_table_stops_startup(tmp_path, servers, monkeypatch):
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(tmp_path / "no-contracts"))
    with pytest.raises(GCError, match="找不到 MCP 命名表"):
        build_main(servers_dir=servers)


def test_build_main_inside_a_running_event_loop(stubs_on, servers):
    """build_main 是同步的；在 async 程式裡呼叫時，假站照樣補得上。"""

    async def go():
        main = build_main(servers_dir=servers)
        return await list_components(main)

    comp = anyio.run(go)
    assert listed_names(comp) == table_names(stubs_on)
