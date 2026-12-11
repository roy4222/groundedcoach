"""ROY-642（D1g）：主 MCP server 走 HTTP 一定要 token（驗收第 2、3、7 條）。

全部真的開埠打 HTTP（子程序或 uvicorn），token 每次測試現產（不寫進 repo）。
用 `pytest -s` 跑會印出 401 與成功各一次的原始輸出（PR 證據用）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import subprocess
import sys
import threading
import time

import anyio
import httpx
import pytest
import uvicorn
from fastmcp import Client
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main
from groundedcoach.mcp import http as mcp_http
from groundedcoach.mcp.remote import MIN_TOKEN_LEN, token_verifier
from groundedcoach.mcp.settings import load_mcp_settings

# MCP 的 initialize 請求（不帶 token 時用它打 /mcp，看是不是 401）
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "roy-642-test", "version": "0"},
    },
}
HEADERS = {"Accept": "application/json, text/event-stream"}


def _settings(servers_dir, transport):
    return dataclasses.replace(load_mcp_settings(), servers_dir=servers_dir, transport=transport)


async def _list_and_call(url: str, token: str) -> tuple[list[str], dict]:
    async with Client(url, auth=token) as c:
        tools = [t.name for t in await c.list_tools()]
        result = await c.call_tool("alpha_lookup", {"key": "squat"})
        return tools, result.data


# ---- 驗收 2：python -m groundedcoach.mcp --transport http，先紅後綠 -------------------


def test_http_mode_401_without_token_then_client_with_token_lists_tools(
    servers_dir, make_server, d1g
):
    make_server(servers_dir, "alpha.py", "alpha")
    token = d1g.new_token()
    port = d1g.free_port()
    env = d1g.env(GC_MCP_TOKEN=token, GC_MCP_SERVERS_DIR=str(servers_dir))
    cmd = [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http", "--port", str(port)]
    url = f"http://127.0.0.1:{port}/mcp"
    with d1g.serving(cmd, env, port):
        no_token = httpx.post(url, json=INITIALIZE, headers=HEADERS, timeout=10)
        wrong = httpx.post(
            url,
            json=INITIALIZE,
            headers={**HEADERS, "Authorization": f"Bearer {d1g.new_token()}"},
            timeout=10,
        )
        tools, data = anyio.run(_list_and_call, url, token)

    print(f"no token    -> {no_token.status_code} {no_token.headers.get('www-authenticate')}")
    print(f"wrong token -> {wrong.status_code}")
    print(f"with token  -> tools={tools} alpha_lookup={data}")
    assert no_token.status_code == 401
    assert wrong.status_code == 401
    assert tools == ["alpha_lookup"]
    assert data == {"namespace": "alpha", "key": "squat"}


# ---- 驗收 3：沒設 GC_MCP_TOKEN 就開 HTTP → 拒絕啟動，一行錯誤 -------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_http_mode_without_token_refuses_to_start(servers_dir, make_server, d1g, host):
    make_server(servers_dir, "alpha.py", "alpha")
    port = d1g.free_port()
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http"]
        + ["--host", host, "--port", str(port)],
        cwd=d1g.repo,
        env=d1g.env(GC_MCP_SERVERS_DIR=str(servers_dir)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    print(f"rc={p.returncode} stderr={p.stderr!r}")
    assert p.returncode == 1
    lines = p.stderr.strip().splitlines()
    assert len(lines) == 1 and "GC_MCP_TOKEN" in lines[0] and "HTTP" in lines[0], p.stderr
    assert p.stdout == ""


def test_short_token_refused_without_echoing_it(servers_dir, make_server, d1g):
    make_server(servers_dir, "alpha.py", "alpha")
    short = "x" * (MIN_TOKEN_LEN - 1)
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http"]
        + ["--port", str(d1g.free_port())],
        cwd=d1g.repo,
        env=d1g.env(GC_MCP_SERVERS_DIR=str(servers_dir), GC_MCP_TOKEN=short),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == 1
    assert "太短" in p.stderr and short not in p.stderr


# ---- remote.install：token 看 transport，但不只看 "http" ------------------------------


def test_http_transport_without_token_raises_in_build_main(servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha")
    with pytest.raises(GCError, match="GC_MCP_TOKEN"):
        build_main(settings=_settings(servers_dir, "http"))


def test_token_installs_a_verifier_that_accepts_only_that_token(
    servers_dir, make_server, monkeypatch, d1g
):
    make_server(servers_dir, "alpha.py", "alpha")
    token = d1g.new_token()
    monkeypatch.setenv("GC_MCP_TOKEN", token)
    main = build_main(settings=_settings(servers_dir, "http"))

    async def check():
        return (
            await main.auth.verify_token(token),
            await main.auth.verify_token(d1g.new_token()),
        )

    good, bad = anyio.run(check)
    assert good is not None and bad is None


def test_unknown_transport_without_token_denies_every_http_request(servers_dir, make_server, d1g):
    """transport=None（不知道會不會被拿去開 HTTP）：裝誰都不認的驗證；記憶體內的 Client 照常。"""
    make_server(servers_dir, "alpha.py", "alpha")
    main = build_main(settings=_settings(servers_dir, None))
    assert main.auth is not None

    async def in_memory():
        async with Client(main) as c:
            return [t.name for t in await c.list_tools()]

    assert anyio.run(in_memory) == ["alpha_lookup"]

    # 真的開埠：任何 token 都 401
    with _uvicorn(main.http_app(path="/mcp")) as base:
        r = httpx.post(
            base + "/mcp",
            json=INITIALIZE,
            headers={**HEADERS, "Authorization": f"Bearer {d1g.new_token()}"},
            timeout=10,
        )
    assert r.status_code == 401


def test_stdio_ignores_the_token(servers_dir, make_server, monkeypatch):
    """stdio 沒有網路埠：沒設 token 能起來，設了一個不合格的也不擋。"""
    make_server(servers_dir, "alpha.py", "alpha")
    assert build_main(settings=_settings(servers_dir, "stdio")).auth is None
    monkeypatch.setenv("GC_MCP_TOKEN", "short")
    assert build_main(settings=_settings(servers_dir, "stdio")).auth is None


def test_explicit_auth_argument_is_kept(servers_dir, make_server, d1g):
    make_server(servers_dir, "alpha.py", "alpha")
    mine = token_verifier(d1g.new_token())
    main = build_main(settings=_settings(servers_dir, "http"), auth=mine)
    assert main.auth is mine


# ---- mcp.http：D1e 的 API app 掛點（install(app)＋lifespan(app)） ---------------------


@contextlib.contextmanager
def _uvicorn(app):
    """同程序的 uvicorn，但真的開埠（打的是 HTTP，不是記憶體內連線）。"""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _api_like_app() -> Starlette:
    """照 D1e create_app 的掛點介面：建 app 後呼叫 install(app)，lifespan 裡進 lifespan(app)。"""

    async def ping(request):
        return JSONResponse({"ok": True})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with mcp_http.lifespan(app):
            yield

    app = Starlette(routes=[Route("/api/ping", ping)], lifespan=lifespan)
    mcp_http.install(app)
    return app


def test_api_hook_mounts_mcp_behind_the_token(servers_dir, make_server, monkeypatch, d1g):
    make_server(servers_dir, "alpha.py", "alpha")
    token = d1g.new_token()
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    monkeypatch.setenv("GC_MCP_TOKEN", token)
    with _uvicorn(_api_like_app()) as base:
        no_token = httpx.post(base + "/mcp", json=INITIALIZE, headers=HEADERS, timeout=10)
        tools, data = anyio.run(_list_and_call, base + "/mcp", token)
        api = httpx.get(base + "/api/ping", timeout=10)
    print(f"API /mcp no token -> {no_token.status_code}; with token -> {tools} {data}")
    assert no_token.status_code == 401
    assert tools == ["alpha_lookup"] and data["key"] == "squat"
    assert api.status_code == 200


def test_api_hook_without_token_leaves_mcp_unmounted(servers_dir, make_server, monkeypatch, capsys):
    make_server(servers_dir, "alpha.py", "alpha")
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    with _uvicorn(_api_like_app()) as base:
        mcp = httpx.post(base + "/mcp", json=INITIALIZE, headers=HEADERS, timeout=10)
        api = httpx.get(base + "/api/ping", timeout=10)
    err = capsys.readouterr().err
    assert mcp.status_code == 404
    assert api.status_code == 200
    assert "GC_MCP_TOKEN not set" in err


def test_api_hook_refuses_when_a_route_already_owns_mcp(servers_dir, make_server, monkeypatch, d1g):
    """API 的端點檔先註冊、比對時先贏：有人佔了 /mcp 就不能默默蓋掉要 token 的那個。"""
    make_server(servers_dir, "alpha.py", "alpha")
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    monkeypatch.setenv("GC_MCP_TOKEN", d1g.new_token())

    async def other(request):
        return JSONResponse({"not": "mcp"})

    app = Starlette(routes=[Route("/mcp", other, methods=["POST"])])
    with pytest.raises(GCError, match="/mcp 已經被 API 的端點佔用"):
        mcp_http.install(app)


def test_api_hook_wins_over_a_catch_all_route(servers_dir, make_server, monkeypatch, d1g):
    """先註冊的萬用路由（例 /{name}）也不能把 /mcp 搶走。"""
    make_server(servers_dir, "alpha.py", "alpha")
    token = d1g.new_token()
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    monkeypatch.setenv("GC_MCP_TOKEN", token)

    async def anything(request):
        return JSONResponse({"caught": request.path_params["name"]})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with mcp_http.lifespan(app):
            yield

    app = Starlette(routes=[Route("/{name}", anything, methods=["GET", "POST"])], lifespan=lifespan)
    mcp_http.install(app)
    with _uvicorn(app) as base:
        no_token = httpx.post(base + "/mcp", json=INITIALIZE, headers=HEADERS, timeout=10)
        tools, _ = anyio.run(_list_and_call, base + "/mcp", token)
        other = httpx.get(base + "/ping", timeout=10)
    assert no_token.status_code == 401
    assert tools == ["alpha_lookup"]
    assert other.json() == {"caught": "ping"}


# ---- 真的 D1e：groundedcoach.api.app.create_app 照它的 HOOKS 載入 mcp.http ---------------
# 不跑 job、不碰報告存檔層，所以不裝存檔層的替身（存檔層不在時 create_app 只印一行警告）。


def _real_d1e_app(tmp_path):
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import ApiSettings
    from groundedcoach.config import EXERCISES_DIR

    settings = ApiSettings(runs_dir=tmp_path / "runs", exercises_dir=EXERCISES_DIR, open=True)
    return create_app(settings)


def test_real_d1e_api_mounts_mcp_behind_the_token(
    servers_dir, make_server, monkeypatch, d1g, tmp_path
):
    make_server(servers_dir, "alpha.py", "alpha")
    token = d1g.new_token()
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    monkeypatch.setenv("GC_MCP_TOKEN", token)
    with _uvicorn(_real_d1e_app(tmp_path)) as base:
        no_token = httpx.post(base + "/mcp", json=INITIALIZE, headers=HEADERS, timeout=10)
        tools, data = anyio.run(_list_and_call, base + "/mcp", token)
        health = httpx.get(base + "/api/health", timeout=30)
    print(f"D1e /mcp no token -> {no_token.status_code}; with token -> {tools} {data}")
    assert no_token.status_code == 401
    assert tools == ["alpha_lookup"] and data["key"] == "squat"
    assert health.status_code == 200
    assert health.json()["namespaces"] == {"alpha": 1}


def test_real_d1e_api_without_token_leaves_mcp_unmounted(
    servers_dir, make_server, monkeypatch, capsys, tmp_path
):
    make_server(servers_dir, "alpha.py", "alpha")
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    with _uvicorn(_real_d1e_app(tmp_path)) as base:
        mcp = httpx.post(base + "/mcp", json=INITIALIZE, headers=HEADERS, timeout=10)
        health = httpx.get(base + "/api/health", timeout=30)
    assert mcp.status_code == 404
    assert health.status_code == 200
    assert "GC_MCP_TOKEN not set" in capsys.readouterr().err


# ---- 驗收 7：不用 SSE ------------------------------------------------------------------


def test_mcp_package_does_not_use_sse(d1g):
    p = subprocess.run(
        ["grep", "-rnwiE", "sse|sse_app|SseServerTransport", "src/groundedcoach/mcp"],
        cwd=d1g.repo,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert p.returncode == 1 and p.stdout == "", p.stdout
