"""tests/mcp 共用：在暫存資料夾寫子 server 檔，給 build_main(servers_dir=…) 掃。

ROY-677（D1c）：假站預設開（GC_MCP_STUBS 沒設＝on），build_main() 會把命名表上缺的元件都補上。
這個資料夾的測試多半在比「掛了哪些元件」，所以測試時預設關掉；要看假站的測試自己設 on
（或 delenv）。打開後假元件會出現，由 tests/mcp/test_stubs.py 的
test_conftest_defaults_stubs_off_and_on_brings_them_back 確認。
"""

from __future__ import annotations

from pathlib import Path

import pytest

# 一個子 server 檔＝NAMESPACE＋server；四種元件各一個（驗收第 1 條的最小掛載範例）。
SERVER_TEMPLATE = """\
from fastmcp import FastMCP

NAMESPACE = "__NS__"
server = FastMCP("__NS__")


@server.tool(annotations={"readOnlyHint": True})
def lookup(key: str) -> dict:
    return {"namespace": NAMESPACE, "key": key}


@server.resource("source://catalog")
def catalog() -> str:
    return '["a", "b"]'


@server.resource("gc://rules/{exercise}")
def rules(exercise: str) -> str:
    return "rules for " + exercise


@server.prompt()
def decision_question(topic: str) -> str:
    return "Decide about " + topic
"""


@pytest.fixture(autouse=True)
def _stubs_off_by_default(monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")


def write_server(servers_dir: Path, filename: str, namespace: str, *, extra: str = "") -> Path:
    """在 servers_dir 寫一個子 server 檔；extra 會接在檔尾（加元件用）。"""
    servers_dir.mkdir(parents=True, exist_ok=True)
    path = servers_dir / filename
    path.write_text(SERVER_TEMPLATE.replace("__NS__", namespace) + extra, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _isolated_runs_dir(tmp_path, monkeypatch):
    """裝了稽核後每次呼叫都寫 runs/mcp_audit.jsonl：測試（含子程序）一律寫到暫存資料夾。"""
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))


@pytest.fixture
def servers_dir(tmp_path) -> Path:
    d = tmp_path / "servers"
    d.mkdir()
    return d


@pytest.fixture
def make_server():
    """用法：make_server(servers_dir, "alpha.py", "alpha")。"""
    return write_server


@pytest.fixture(autouse=True)
def _stubs_off_by_default(monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")
