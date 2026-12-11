"""ROY-677（D1c）：scripts/mcp_names_check.py 和 names_diff（驗收第 2、3、5 條）。

比的是名字，不是數量：同樣件數、名字差一個字也要紅。命名表從檔案讀，不寫死。
腳本測試用子程序跑（照平常啟動的方式建主 server），命名表用 repo 正本（contracts/mcp）的複本，
要弄壞的測試只改複本。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.contracts import NamingEntry, load_naming_table
from groundedcoach.mcp.stubs import names_diff

SCRIPT = REPO_ROOT / "scripts" / "mcp_names_check.py"


def _entry(kind: str, mounted: str, *, deferred: bool = False, read_only=None) -> NamingEntry:
    return NamingEntry(
        namespace=mounted.split("_")[0],
        kind=kind,
        mounted=mounted,
        local=mounted,
        description="",
        params=(),
        returns=None,
        example=None,
        read_only=read_only,
        audit=None,
        owner_ticket=None,
        deferred=deferred,
        source="t.json",
    )


def _components(tools=(), resources=(), templates=(), prompts=(), hints=None) -> dict:
    hints = hints or {}
    return {
        "tools": [
            {"name": n, "annotations": {"readOnlyHint": hints[n]} if n in hints else {}}
            for n in tools
        ],
        "resources": [{"uri": u} for u in resources],
        "templates": [{"uri_template": u} for u in templates],
        "prompts": [{"name": n} for n in prompts],
    }


# ---- names_diff -------------------------------------------------------------------------


def test_same_count_different_name_is_a_mismatch():
    table = [_entry("tool", "judge_ask_rep"), _entry("prompt", "coach_report")]
    diff = names_diff(_components(tools=["judge_ask_rap"], prompts=["coach_report"]), table)
    assert not diff.ok
    assert diff.missing["tools"] == ["judge_ask_rep"]
    assert diff.extra["tools"] == ["judge_ask_rap"]
    assert diff.missing["prompts"] == diff.extra["prompts"] == []


def test_deferred_items_are_ignored_on_both_sides():
    table = [_entry("tool", "judge_ask_rep"), _entry("tool", "judge_classify_rep", deferred=True)]
    assert names_diff(_components(tools=["judge_ask_rep"]), table).ok
    assert names_diff(_components(tools=["judge_ask_rep", "judge_classify_rep"]), table).ok


def test_kind_matters_template_vs_resource():
    table = [_entry("template", "gc://standards/rules/{exercise}")]
    diff = names_diff(_components(resources=["gc://standards/rules/{exercise}"]), table)
    assert diff.missing["templates"] == ["gc://standards/rules/{exercise}"]
    assert diff.extra["resources"] == ["gc://standards/rules/{exercise}"]


def test_missing_read_only_hint_is_reported():
    table = [_entry("tool", "profile_save", read_only=False)]
    diff = names_diff(_components(tools=["profile_save"]), table)
    assert diff.read_only == ["profile_save：命名表 read_only=False，server 沒標 readOnlyHint"]


def test_read_only_hint_must_match_table():
    table = [_entry("tool", "profile_save", read_only=False)]
    diff = names_diff(_components(tools=["profile_save"], hints={"profile_save": True}), table)
    assert not diff.ok
    assert diff.read_only == ["profile_save：命名表 read_only=False，server 標 readOnlyHint=True"]


# ---- scripts/mcp_names_check.py ---------------------------------------------------------


@pytest.fixture
def env(tmp_path) -> dict:
    cdir = tmp_path / "contracts"
    shutil.copytree(REPO_ROOT / "contracts" / "mcp", cdir / "mcp")
    servers = tmp_path / "servers"
    servers.mkdir()
    e = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GC_MCP_STUBS", "GC_MCP_STUB_DELAY_MS", "GC_CONTRACTS_DIR")
    }
    e.update(
        GC_CONTRACTS_DIR=str(cdir),
        GC_MCP_SERVERS_DIR=str(servers),
        GC_RUNS_DIR=str(tmp_path / "runs"),
        GC_ENV_FILE=str(tmp_path / "no-such.env"),  # 不讀本機 .env
    )
    return e


def _check(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO_ROOT,
    )


def _judge(env: dict) -> Path:
    return Path(env["GC_CONTRACTS_DIR"]) / "mcp" / "judge.json"


def test_script_match_with_all_stubs(env):
    r = _check(env)
    print(r.stdout)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.rstrip().endswith("names: MATCH")
    table = load_naming_table(contracts_dir=env["GC_CONTRACTS_DIR"])
    n, deferred = sum(not e.deferred for e in table), sum(e.deferred for e in table)
    assert f"命名表：{n} 個名字要比（延後 {deferred} 個不比）；假站頂著 {n} 個" in r.stdout
    assert "  stub  judge_ask_rep" in r.stdout


def test_script_red_then_green_when_table_name_changes(env):
    """改命名表的掛載後名字一個字：假站照本地名掛，掛出來的名字對不上 → 紅；改回 → 綠。"""
    path = _judge(env)
    original = path.read_text(encoding="utf-8")
    doc = json.loads(original)
    doc["tools"][0]["mounted_name"] = "judge_ask_rap"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    red = _check(env)
    print(red.stdout)
    assert red.returncode == 1
    assert "missing tool: judge_ask_rap（命名表有，server 沒有）" in red.stdout
    assert "extra   tool: judge_ask_rep（server 有，命名表沒有）" in red.stdout
    assert "names: MISMATCH（少 1、多 1、唯讀標示不符 0）" in red.stdout

    path.write_text(original, encoding="utf-8")
    green = _check(env)
    assert green.returncode == 0, green.stdout + green.stderr
    assert "names: MATCH" in green.stdout


def test_script_red_when_stubs_off(env):
    red = _check({**env, "GC_MCP_STUBS": "off"})
    assert red.returncode == 1
    assert "missing tool: judge_ask_rep" in red.stdout
    assert "missing resource 模板: user://profile/{user_id}" in red.stdout
    assert "missing prompt: coach_report" in red.stdout


def test_script_red_for_off_table_name_and_wrong_read_only(env):
    (Path(env["GC_MCP_SERVERS_DIR"]) / "profile.py").write_text(
        "from fastmcp import FastMCP\n"
        'NAMESPACE = "profile"\n'
        'server = FastMCP("profile")\n\n'
        '@server.tool(annotations={"readOnlyHint": True})\n'
        "def save(user_id: str, profile: dict) -> dict:\n"
        "    return profile\n\n"
        '@server.tool(annotations={"readOnlyHint": True})\n'
        "def delete(user_id: str) -> dict:\n"
        "    return {}\n",
        encoding="utf-8",
    )
    red = _check(env)
    print(red.stdout)
    assert red.returncode == 1
    assert "extra   tool: profile_delete（server 有，命名表沒有）" in red.stdout
    assert (
        "read_only: profile_save：命名表 read_only=False，server 標 readOnlyHint=True" in red.stdout
    )


def test_script_startup_failure_exits_1(env):
    r = _check({**env, "GC_MCP_STUBS": "maybe"})
    assert r.returncode == 1
    assert "GCError: GC_MCP_STUBS 只能是 on 或 off" in r.stderr


def test_repo_naming_table_matches_fastmcp_mount_rule(env):
    """repo 的正本（C1g）：假站照本地名掛上後，掛出來的名字和命名表的掛載後名字一字不差。"""
    e = {k: v for k, v in env.items() if k != "GC_CONTRACTS_DIR"}
    r = _check(e)
    print(r.stdout)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "names: MATCH" in r.stdout
