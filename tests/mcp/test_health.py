"""ROY-642（D1g）：scripts/mcp_health.py 逐 namespace 看誰在（驗收第 5 條）。

每個測試在暫存資料夾放一份小命名表（GC_CONTRACTS_DIR）：
  alpha  本機子 server（conftest 的範本，四種元件各一）＋一個 deferred 的 alpha_later（沒實作）
  beta   命名表有、沒有子 server：D1c 假站打開時是 stub，關掉時是 missing
  demo   不在命名表，GC_MCP_REMOTE_DEMO 指到本機另一個埠（conftest 的 demo_backend）
用 `pytest -s` 跑會印出健康檢查紅、綠各一次的原始輸出（PR 證據用）。
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = "scripts/mcp_health.py"


def _entry(ns: str, local: str, *, deferred: bool = False, read_only: bool = True) -> dict:
    return {
        "local_name": local,
        "mounted_name": f"{ns}_{local}",
        "description": "",
        "params": [{"name": "key", "type": "string", "required": True, "description": ""}],
        "returns": None,
        "read_only": read_only,
        "example": None,
        "owner_ticket": "ROY-642",
        "verified": False,
        "deferred": deferred,
    }


def _resource(local: str, mounted: str) -> dict:
    return {
        "local_uri": local,
        "mounted_uri": mounted,
        "template": "{" in local,
        "description": "",
        "returns": None,
        "example": None,
        "owner_ticket": "ROY-642",
        "verified": False,
        "deferred": False,
    }


TABLE = {
    "alpha": {
        "namespace": "alpha",
        "description": "",
        "tools": [_entry("alpha", "lookup"), _entry("alpha", "later", deferred=True)],
        "resources": [
            _resource("source://catalog", "source://alpha/catalog"),
            _resource("gc://rules/{exercise}", "gc://alpha/rules/{exercise}"),
        ],
        "prompts": [
            {
                **_entry("alpha", "decision_question"),
                "params": [
                    {"name": "topic", "type": "string", "required": True, "description": ""}
                ],
            }
        ],
    },
    "beta": {
        "namespace": "beta",
        "description": "",
        "tools": [_entry("beta", "lookup")],
        "resources": [],
        "prompts": [],
    },
}
for doc in TABLE.values():  # prompt 沒有 returns、read_only、example
    for p in doc["prompts"]:
        for key in ("returns", "read_only", "example"):
            p.pop(key)


@pytest.fixture
def contracts_dir(tmp_path) -> Path:
    mdir = tmp_path / "contracts" / "mcp"
    mdir.mkdir(parents=True)
    for ns, doc in TABLE.items():
        (mdir / f"{ns}.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return mdir.parent


@pytest.fixture
def health(servers_dir, make_server, contracts_dir, d1g):
    """health(*args, **env) → CompletedProcess；alpha.py 已放好，D1c 假站預設打開。"""
    make_server(servers_dir, "alpha.py", "alpha")

    def run(*args: str, **env: str) -> subprocess.CompletedProcess:
        full = d1g.env(
            GC_MCP_SERVERS_DIR=str(servers_dir),
            GC_CONTRACTS_DIR=str(contracts_dir),
            GC_MCP_STUBS="on",
        )
        full.update(env)
        p = subprocess.run(
            [sys.executable, SCRIPT, *args],
            cwd=d1g.repo,
            env=full,
            capture_output=True,
            text=True,
            timeout=120,
        )
        print(f"$ mcp_health.py {' '.join(args)}\n{p.stdout}{p.stderr}rc={p.returncode}\n")
        return p

    return run


def _status(stdout: str) -> dict[str, str]:
    """文字輸出 → {namespace: status}（最後一行是總結）。"""
    return {line.split()[0]: line.split()[1] for line in stdout.strip().splitlines()[:-1]}


def _remote(backend, token: str | None = None) -> dict:
    return {"GC_MCP_REMOTE_DEMO": backend.url, "GC_MCP_REMOTE_DEMO_TOKEN": token or backend.token}


# ---- 驗收 5：全部在線 → 0；遠端關掉 → 非 0，指出 demo 不在 ----------------------------


def test_all_online_is_green_then_killing_the_remote_turns_it_red(health, demo_backend, d1g):
    green = health(**_remote(demo_backend))
    assert green.returncode == 0, green.stdout + green.stderr
    assert _status(green.stdout) == {"alpha": "real", "demo": "remote", "beta": "stub"}
    assert green.stdout.strip().splitlines()[-1].startswith("mcp_health: OK")

    d1g.stop(demo_backend.proc)  # 只停 fixture 自己開的那個 PID

    red = health(**_remote(demo_backend))
    assert red.returncode == 1
    assert _status(red.stdout)["demo"] == "down"
    demo_line = next(line for line in red.stdout.splitlines() if line.startswith("demo "))
    assert demo_backend.url in demo_line
    assert red.stdout.strip().splitlines()[-1] == "mcp_health: FAIL (down: demo)"


def test_wrong_backend_token_is_reported_down_not_silently_dropped(health, demo_backend, d1g):
    """proxy 被後端擋（401）時主 server 的清單只是少了 demo_lookup；健康檢查要說出來。"""
    p = health(**_remote(demo_backend, token=d1g.new_token()))
    assert p.returncode == 1
    demo_line = next(line for line in p.stdout.splitlines() if line.startswith("demo "))
    assert " down " in demo_line and "401" in demo_line


def test_remote_that_accepts_but_never_answers_is_down_without_hanging(health, d1g):
    """接了連線卻不回話的那台：10 秒內判 down，不會卡在建主 server、列清單。"""
    with socket.socket() as hung:
        hung.bind(("127.0.0.1", 0))
        hung.listen(8)  # 不 accept：連線會建立，但永遠沒有回應
        url = f"http://127.0.0.1:{hung.getsockname()[1]}/mcp"
        t0 = time.monotonic()
        p = health(GC_MCP_REMOTE_DEMO=url, GC_MCP_REMOTE_DEMO_TOKEN=d1g.new_token())
        elapsed = time.monotonic() - t0
    assert p.returncode == 1
    assert _status(p.stdout)["demo"] == "down"
    assert "no answer in 10s" in p.stdout
    assert elapsed < 40, elapsed


def test_unreachable_remote_clashing_with_a_local_file_is_a_setup_error(health, d1g):
    """連不上的那台雖然不掛，和本機檔撞名照樣要報（真的啟動會被擋），不能只報 down。"""
    p = health(
        GC_MCP_REMOTE_ALPHA=f"http://127.0.0.1:{d1g.free_port()}/mcp",
        GC_MCP_REMOTE_ALPHA_TOKEN=d1g.new_token(),
    )
    assert p.returncode == 1
    assert p.stdout == ""
    assert "已經由本機的 alpha.py 掛上" in p.stderr


# ---- --require-real：有 stub 就非 0；deferred 不算 -------------------------------------


def test_require_real_fails_on_stubs_but_ignores_deferred(health, servers_dir, make_server):
    assert health().returncode == 0
    strict = health("--require-real")
    assert strict.returncode == 1
    assert strict.stdout.strip().splitlines()[-1] == "mcp_health: FAIL (stub: beta)"

    make_server(servers_dir, "beta.py", "beta")  # beta 有真的了；alpha_later 是 deferred，不算缺
    strict = health("--require-real")
    assert strict.returncode == 0, strict.stdout
    assert _status(strict.stdout) == {"alpha": "real", "beta": "real"}
    assert "alpha_later" not in strict.stdout


def test_missing_names_fail_when_stubs_are_off(health):
    p = health(GC_MCP_STUBS="off")
    assert p.returncode == 1
    assert _status(p.stdout) == {"alpha": "real", "beta": "missing"}
    assert "missing 1: beta_lookup" in p.stdout


def test_json_output(health, demo_backend):
    p = health("--json", **_remote(demo_backend))
    assert p.returncode == 0
    doc = json.loads(p.stdout)  # stdout 只有 JSON
    by_ns = {n["namespace"]: n for n in doc["namespaces"]}
    assert doc["ok"] is True and doc["require_real"] is False
    assert by_ns["demo"]["status"] == "remote"
    assert by_ns["demo"]["counts"]["tools"] == 1
    assert by_ns["demo"]["sources"] == [f"remote {demo_backend.url}"]
    assert by_ns["beta"]["stubbed"] == ["beta_lookup"]
    assert by_ns["alpha"]["counts"] == {"tools": 1, "resources": 1, "templates": 1, "prompts": 1}


def test_broken_setup_is_one_line_and_nonzero(health):
    p = health(GC_MCP_REMOTE_DEMO="http://127.0.0.1:9/mcp")  # 沒給後端 token
    assert p.returncode == 1
    assert p.stdout == ""
    lines = p.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("mcp_health: FAIL: GCError")
    assert "GC_MCP_REMOTE_DEMO_TOKEN" in lines[0]
