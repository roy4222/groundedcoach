"""tests/mcp 共用：在暫存資料夾寫子 server 檔，給 build_main(servers_dir=…) 掃。

ROY-677（D1c）：假站預設開（GC_MCP_STUBS 沒設＝on），build_main() 會把命名表上缺的元件都補上。
這個資料夾的測試多半在比「掛了哪些元件」，所以測試時預設關掉；要看假站的測試自己設 on
（或 delenv）。打開後假元件會出現，由 tests/mcp/test_stubs.py 的
test_conftest_defaults_stubs_off_and_on_brings_them_back 確認。
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import os
import secrets
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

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


# ---- ROY-642（D1g）：HTTP 要 token、別台的子 server、健康檢查共用 ----------------------


@pytest.fixture(autouse=True)
def _no_mcp_token_or_remotes(monkeypatch):
    """本機 .env 或 shell 裡的 GC_MCP_TOKEN、GC_MCP_REMOTE_* 不能漏進測試（要的測試自己設）。"""
    for key in list(os.environ):
        if key == "GC_MCP_TOKEN" or key.startswith("GC_MCP_REMOTE_"):
            monkeypatch.delenv(key)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def new_token() -> str:
    """測試用的隨機 token（每次不同，不寫進 repo）。"""
    return secrets.token_urlsafe(32)


def subprocess_env(tmp_path: Path, **extra: str) -> dict:
    """子程序的環境：不讀本機 .env、不帶外面的 token 與別台設定，執行產物寫到暫存資料夾。"""
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "GC_MCP_TOKEN" and not k.startswith("GC_MCP_REMOTE_")
    }
    env.update(
        GC_ENV_FILE=str(tmp_path / "no-such.env"),
        GC_RUNS_DIR=str(tmp_path / "runs"),
        GC_MCP_STUBS="off",
    )
    env.update(extra)
    return env


@contextlib.contextmanager
def serving(cmd: list[str], env: dict, port: int, *, cwd: Path = REPO_ROOT):
    """開子程序並等到埠接得通；結束時只停這個子程序（記下的 PID）。"""
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            if proc.poll() is not None:
                err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
                raise AssertionError(f"子程序結束了（rc={proc.returncode}）：{err}")
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if time.monotonic() > deadline:
                raise AssertionError(f"埠 {port} 60 秒內沒起來")
            time.sleep(0.2)
        yield proc
    finally:
        stop(proc)


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    if proc.stderr is not None:
        proc.stderr.close()


# 別台子 server 的替身：一般的 FastMCP、自己的 token；lookup 回它收到的 Authorization 的 sha256
DEMO_BACKEND = """\
import hashlib, os, sys
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from fastmcp.server.dependencies import get_http_headers

token = os.environ["DEMO_BACKEND_TOKEN"]
server = FastMCP("demo-backend", auth=StaticTokenVerifier({token: {"client_id": "demo", "scopes": []}}))


@server.tool(annotations={"readOnlyHint": True})
def lookup(key: str) -> dict:
    auth = get_http_headers(include={"authorization"}).get("authorization", "")
    return {"key": key, "served_by": "demo-backend", "auth_sha256": hashlib.sha256(auth.encode()).hexdigest()}


server.run(transport="http", host="127.0.0.1", port=int(sys.argv[1]), show_banner=False)
"""


@dataclass
class Backend:
    url: str
    token: str
    proc: subprocess.Popen

    def auth_sha256(self) -> str:
        return hashlib.sha256(f"Bearer {self.token}".encode()).hexdigest()


@pytest.fixture
def demo_backend(tmp_path):
    """在本機另一個埠跑別台子 server 的替身；測試可以 stop(backend.proc) 模擬斷線。"""
    script = tmp_path / "demo_backend.py"
    script.write_text(DEMO_BACKEND, encoding="utf-8")
    port = free_port()
    token = new_token()
    env = subprocess_env(tmp_path, DEMO_BACKEND_TOKEN=token)
    with serving([sys.executable, str(script), str(port)], env, port, cwd=tmp_path) as proc:
        yield Backend(url=f"http://127.0.0.1:{port}/mcp", token=token, proc=proc)


@pytest.fixture
def d1g(tmp_path):
    """D1g 測試的工具箱（--import-mode=importlib 下測試檔不能 import conftest）。

    d1g.free_port()、d1g.new_token()、d1g.env(**extra)、d1g.serving(cmd, env, port)、
    d1g.stop(proc)、d1g.repo（repo 根）。
    """
    return SimpleNamespace(
        free_port=free_port,
        new_token=new_token,
        env=functools.partial(subprocess_env, tmp_path),
        serving=serving,
        stop=stop,
        repo=REPO_ROOT,
    )
