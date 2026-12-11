"""D6a（ROY-654）coach 子 server：只放 Prompt，掛載後的名字照命名表，結果帶 prompt_ref。

用套件自己的子 server 資料夾建主 server（和正式啟動一樣），經 fastmcp.Client 走 MCP 協定。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import McpError

from groundedcoach.mcp.main import build_main, list_components
from groundedcoach.mcp.settings import SERVERS_DIR, McpSettings

ROOT = Path(__file__).resolve().parents[2]
NAMING = ROOT / "contracts/mcp/coach.json"
ARGS = {"session_id": "demo-bicep-0001", "user_id": "demo_novice"}


@pytest.fixture(autouse=True)
def runs_in_tmp(monkeypatch, tmp_path):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))  # 主 server 的稽核檔寫到暫存資料夾


def main_server():
    return build_main(settings=McpSettings(servers_dir=SERVERS_DIR))


def get_prompt(name: str, args: dict):
    async def run():
        async with Client(main_server()) as c:
            return await c.get_prompt(name, args)

    return asyncio.run(run())


def test_coach_namespace_has_only_the_prompts_in_the_naming_table():
    table = json.loads(NAMING.read_text(encoding="utf-8"))
    comps = asyncio.run(list_components(main_server()))
    coach = {
        kind: sorted(
            (item.get("name") or item.get("uri") or item.get("uri_template"))
            for item in comps[kind]
            if item["namespace"] == "coach"
        )
        for kind in ("tools", "resources", "templates", "prompts")
    }
    assert coach == {
        "tools": [],
        "resources": [],
        "templates": [],
        "prompts": sorted(p["mounted_name"] for p in table["prompts"]),
    }
    real = {p["name"]: p["meta"] for p in comps["prompts"] if p["namespace"] == "coach"}
    for name, meta in real.items():
        assert meta.get("stub") in (None, False), f"{name} 還是假站"

    async def versions():
        async with Client(main_server()) as c:
            return {
                p.name: (p.meta or {}).get("fastmcp", {}).get("version")
                for p in await c.list_prompts()
            }

    got = asyncio.run(versions())
    assert {k: got[k] for k in real} == {"coach_report": "1", "coach_next_tip": "1"}


@pytest.mark.parametrize("name", ["coach_report", "coach_next_tip"])
def test_prompt_params_follow_the_naming_table(name):
    table = json.loads(NAMING.read_text(encoding="utf-8"))
    entry = next(p for p in table["prompts"] if p["mounted_name"] == name)

    async def run():
        async with Client(main_server()) as c:
            return next(p for p in await c.list_prompts() if p.name == name)

    prompt = asyncio.run(run())
    got = {a.name: bool(a.required) for a in prompt.arguments or []}
    assert got == {p["name"]: p["required"] for p in entry["params"]}


@pytest.mark.parametrize(
    ("name", "ref"), [("coach_report", "coach_report_v1"), ("coach_next_tip", "coach_next_tip_v1")]
)
def test_prompt_text_and_prompt_ref(name, ref):
    result = get_prompt(name, ARGS)
    (msg,) = result.messages
    text = msg.content.text
    assert result.meta["prompt_ref"] == ref
    assert "Use only numbers that appear in that item's facts" in text
    assert "rest_sec" in text
    assert "Write in English." in text
    # 提示詞不帶使用者資料
    assert ARGS["user_id"] not in text and ARGS["session_id"] not in text


def test_lang_zh_changes_only_the_language_line():
    en = get_prompt("coach_report", ARGS).messages[0].content.text
    zh = get_prompt("coach_report", {**ARGS, "lang": "zh"}).messages[0].content.text
    assert "Traditional Chinese as used in Taiwan" in zh
    assert en.replace("Write in English.", "") == zh.replace(
        "Write in Traditional Chinese as used in Taiwan (繁體中文).", ""
    )


def test_unknown_lang_is_an_error():
    with pytest.raises(McpError):
        get_prompt("coach_report", {**ARGS, "lang": "fr"})
