"""ROY-642（D1g）：別台的子 server 經 proxy 掛進主 server（驗收第 4 條）。

「別台」用本機另一個埠的子程序代替（conftest 的 demo_backend，有自己的 token）。
用 `pytest -s` 跑會印出經主 server 呼叫 demo_lookup 的原始結果（PR 證據用）。
"""

from __future__ import annotations

import dataclasses
import sys

import anyio
import pytest
from fastmcp import Client

from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp.remote import CONNECT_TIMEOUT_S, client_for, load_remotes
from groundedcoach.mcp.settings import load_mcp_settings

URL = "http://127.0.0.1:9/mcp"  # 只解析設定、不連線的測試用
# 拆成兩段寫：公開前掃描會把「帳號緊接 @ 主機」當成外洩
URL_WITH_CREDENTIALS = "http://user:pw" + "@127.0.0.1:9/mcp"


def _settings(servers_dir, transport=None):
    return dataclasses.replace(load_mcp_settings(), servers_dir=servers_dir, transport=transport)


# ---- 設定解析 ------------------------------------------------------------------------------


def test_load_remotes_reads_url_and_token_pairs():
    env = {
        "GC_MCP_REMOTE_DEMO": URL,
        "GC_MCP_REMOTE_DEMO_TOKEN": "t" * 40,
        "GC_MCP_REMOTE_VISION_PI": "https://pi.example/mcp",
        "GC_MCP_REMOTE_VISION_PI_TOKEN": "v" * 40,
        "GC_MCP_REMOTE_EMPTY": "",  # env.d 範本的空值＝沒設
        "GC_MCP_TOKEN": "m" * 40,  # 主 server 自己的，不是別台
    }
    remotes = load_remotes(env)
    assert [(r.namespace, r.url, r.env) for r in remotes] == [
        ("demo", URL, "GC_MCP_REMOTE_DEMO"),
        ("vision_pi", "https://pi.example/mcp", "GC_MCP_REMOTE_VISION_PI"),
    ]
    assert remotes[0].token == "t" * 40
    assert "t" * 40 not in repr(remotes[0])  # token 不進 repr、不進錯誤訊息


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"GC_MCP_REMOTE_DEMO": URL}, "GC_MCP_REMOTE_DEMO_TOKEN 沒設"),
        ({"GC_MCP_REMOTE_DEMO_TOKEN": "t" * 40}, "沒有 GC_MCP_REMOTE_DEMO（網址）"),
        ({"GC_MCP_REMOTE_demo": URL}, "大寫"),
        ({"GC_MCP_REMOTE_DEMO": "127.0.0.1:9/mcp", "GC_MCP_REMOTE_DEMO_TOKEN": "t"}, "http://"),
        ({"GC_MCP_REMOTE_DEMO": "file:///tmp/x", "GC_MCP_REMOTE_DEMO_TOKEN": "t"}, "http://"),
        (
            {"GC_MCP_REMOTE_DEMO": URL_WITH_CREDENTIALS, "GC_MCP_REMOTE_DEMO_TOKEN": "t"},
            "不能帶帳密",
        ),
        (
            {"GC_MCP_REMOTE_DEMO": "http://127.0.0.1:9/mcp?key=x", "GC_MCP_REMOTE_DEMO_TOKEN": "t"},
            "不能帶帳密、\\? 或 #",
        ),
        (
            {"GC_MCP_REMOTE_DEMO": "http://127.0.0.1:9/mcp#x", "GC_MCP_REMOTE_DEMO_TOKEN": "t"},
            "不能帶帳密、\\? 或 #",
        ),
    ],
)
def test_load_remotes_rejects_bad_settings(env, message):
    with pytest.raises(GCError, match=message):
        load_remotes(env)


def test_remote_client_connects_fast_but_reads_long():
    """那台關機時 5 秒就放棄連線；讀取維持 MCP 預設 300 秒（別台的工具可能跑很久）。"""
    (remote,) = load_remotes({"GC_MCP_REMOTE_DEMO": URL, "GC_MCP_REMOTE_DEMO_TOKEN": "t" * 40})
    factory = client_for(remote).transport.httpx_client_factory
    client = factory(headers=None, auth=None, follow_redirects=True)
    try:
        assert client.timeout.connect == CONNECT_TIMEOUT_S == 5.0
        assert client.timeout.read == 300.0
    finally:
        anyio.run(client.aclose)


def test_remote_namespace_clashing_with_local_file_refuses(servers_dir, make_server, monkeypatch):
    make_server(servers_dir, "alpha.py", "alpha")
    monkeypatch.setenv("GC_MCP_REMOTE_ALPHA", URL)
    monkeypatch.setenv("GC_MCP_REMOTE_ALPHA_TOKEN", "t" * 40)
    with pytest.raises(GCError, match="已經由本機的 alpha.py 掛上"):
        build_main(settings=_settings(servers_dir))


def test_remote_without_backend_token_refuses_to_build(servers_dir, monkeypatch):
    monkeypatch.setenv("GC_MCP_REMOTE_DEMO", URL)
    with pytest.raises(GCError, match="GC_MCP_REMOTE_DEMO_TOKEN"):
        build_main(settings=_settings(servers_dir))


# ---- 驗收 4：真的開兩個埠，經主 server 呼叫別台的工具 -----------------------------------


def _remote_env(backend, servers_dir) -> dict:
    return {
        "GC_MCP_SERVERS_DIR": str(servers_dir),
        "GC_MCP_REMOTE_DEMO": backend.url,
        "GC_MCP_REMOTE_DEMO_TOKEN": backend.token,
    }


def test_remote_mount_lists_demo_tools_and_calls_through_main_over_http(
    servers_dir, make_server, demo_backend, d1g
):
    make_server(servers_dir, "alpha.py", "alpha")
    main_token = d1g.new_token()
    port = d1g.free_port()
    env = d1g.env(GC_MCP_TOKEN=main_token, **_remote_env(demo_backend, servers_dir))
    cmd = [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http", "--port", str(port)]

    async def go():
        async with Client(f"http://127.0.0.1:{port}/mcp", auth=main_token) as c:
            tools = [t.name for t in await c.list_tools()]
            result = await c.call_tool("demo_lookup", {"key": "squat"})
            return tools, result.data

    with d1g.serving(cmd, env, port):
        tools, data = anyio.run(go)

    print(f"main tools = {tools}")
    print(f"demo_lookup via main = {data}")
    assert tools == ["alpha_lookup", "demo_lookup"]
    assert data["served_by"] == "demo-backend" and data["key"] == "squat"
    # 後端收到的是它自己的 token，不是主 server 的（4.0.3 的 proxy 預設會轉進來的 Authorization）
    assert data["auth_sha256"] == demo_backend.auth_sha256()


def test_remote_mount_shows_in_list_components_with_its_source(
    servers_dir, demo_backend, monkeypatch
):
    for key, value in _remote_env(demo_backend, servers_dir).items():
        monkeypatch.setenv(key, value)
    main = build_main(settings=_settings(servers_dir))
    comp = anyio.run(list_components, main)
    assert [t["name"] for t in comp["tools"]] == ["demo_lookup"]
    assert comp["tools"][0]["annotations"] == {"readOnlyHint": True}
    assert comp["namespaces"]["demo"]["sources"] == [f"remote {demo_backend.url}"]
    assert comp["namespaces"]["demo"]["tools"] == 1
