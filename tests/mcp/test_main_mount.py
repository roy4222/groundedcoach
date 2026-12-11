"""ROY-663 步驟 1：子 server 自動掛載成一個 MCP 入口（驗收第 1～5 條）。

全部跑真的 fastmcp mount（鎖版 fastmcp 4.0.3＋mcp 2.2.0），不 mock。
用 `pytest -s` 跑會印出四種清單與四次呼叫的原始結果（PR 證據用）。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import types
from importlib.metadata import version
from pathlib import Path

import anyio
import pytest
from fastmcp import Client

import groundedcoach
from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.mcp import main as main_mod
from groundedcoach.mcp.settings import McpSettings, load_mcp_settings

SRC = Path(groundedcoach.__file__).resolve().parent.parent  # <repo>/src
REPO = SRC.parent
PACKAGE_SERVERS_DIR = SRC / "groundedcoach" / "mcp" / "servers"


def _components(main) -> dict:
    return anyio.run(list_components, main)


def _names(comp: dict) -> tuple[list, list, list, list]:
    return (
        [t["name"] for t in comp["tools"]],
        [r["uri"] for r in comp["resources"]],
        [t["uri_template"] for t in comp["templates"]],
        [p["name"] for p in comp["prompts"]],
    )


def _env(servers_dir: Path) -> dict:
    env = os.environ.copy()
    env["GC_MCP_SERVERS_DIR"] = str(servers_dir)
    env["GC_ENV_FILE"] = str(servers_dir / "no-such.env")  # 不讀本機 .env
    return env


def test_locked_versions():
    """在 mcp 2.3.0 跑的結果不算證據：先確認這個環境真的是鎖版。"""
    assert version("fastmcp") == "4.0.3"
    assert version("mcp") == "2.2.0"


# ---- 驗收 1：最小掛載範例（四種元件各列一次、各呼叫一次） -------------------------


def test_demo_mount_lists_and_calls(servers_dir, make_server):
    make_server(servers_dir, "demo.py", "demo")
    main = build_main(servers_dir=servers_dir)

    async def go():
        async with Client(main) as c:
            lists = {
                "tools": [t.name for t in await c.list_tools()],
                "resources": [str(r.uri) for r in await c.list_resources()],
                "templates": [t.uri_template for t in await c.list_resource_templates()],
                "prompts": [p.name for p in await c.list_prompts()],
            }
            tool = await c.call_tool("demo_lookup", {"key": "squat"})
            res = await c.read_resource("source://demo/catalog")
            tpl = await c.read_resource("gc://demo/rules/bicep_curl")
            prompt = await c.get_prompt("demo_decision_question", {"topic": "depth"})
            calls = {
                "demo_lookup": tool.data,
                "source://demo/catalog": res[0].text,
                "gc://demo/rules/bicep_curl": tpl[0].text,
                "demo_decision_question": prompt.messages[0].content.text,
            }
            return lists, calls

    lists, calls = anyio.run(go)
    print("lists =", json.dumps(lists, ensure_ascii=False))
    print("calls =", json.dumps(calls, ensure_ascii=False))
    assert lists == {
        "tools": ["demo_lookup"],
        "resources": ["source://demo/catalog"],
        "templates": ["gc://demo/rules/{exercise}"],
        "prompts": ["demo_decision_question"],
    }
    assert calls == {
        "demo_lookup": {"namespace": "demo", "key": "squat"},
        "source://demo/catalog": '["a", "b"]',
        "gc://demo/rules/bicep_curl": "rules for bicep_curl",
        "demo_decision_question": "Decide about depth",
    }


# ---- 驗收 2：掃資料夾；加一個檔就多一組，不改程式 ---------------------------------


def test_two_files_then_third_adds_a_group(servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha")
    make_server(servers_dir, "beta.py", "beta")
    main = build_main(servers_dir=servers_dir)
    comp = _components(main)
    tools, resources, templates, prompts = _names(comp)
    assert sorted(tools) == ["alpha_lookup", "beta_lookup"]
    assert sorted(resources) == ["source://alpha/catalog", "source://beta/catalog"]
    assert sorted(templates) == ["gc://alpha/rules/{exercise}", "gc://beta/rules/{exercise}"]
    assert sorted(prompts) == ["alpha_decision_question", "beta_decision_question"]
    assert [m.namespace for m in main_mod.get_state(main).mounts] == ["alpha", "beta"]
    assert {t["name"]: t["namespace"] for t in comp["tools"]} == {
        "alpha_lookup": "alpha",
        "beta_lookup": "beta",
    }
    assert comp["namespaces"]["alpha"] == {
        "sources": ["alpha.py"],
        "tools": 1,
        "resources": 1,
        "templates": 1,
        "prompts": 1,
    }

    make_server(servers_dir, "gamma.py", "gamma")
    main3 = build_main(servers_dir=servers_dir)
    comp3 = _components(main3)
    assert sorted(comp3["namespaces"]) == ["alpha", "beta", "gamma"]
    assert sorted(_names(comp3)[0]) == ["alpha_lookup", "beta_lookup", "gamma_lookup"]

    async def call_gamma():
        async with Client(main3) as c:
            return (await c.call_tool("gamma_lookup", {"key": "k"})).data

    assert anyio.run(call_gamma) == {"namespace": "gamma", "key": "k"}


def test_mount_order_follows_file_name_not_namespace(servers_dir, make_server):
    make_server(servers_dir, "a_file.py", "zeta")
    make_server(servers_dir, "b_file.py", "alpha")
    main = build_main(servers_dir=servers_dir)
    assert [(m.source, m.namespace) for m in main_mod.get_state(main).mounts] == [
        ("a_file.py", "zeta"),
        ("b_file.py", "alpha"),
    ]


def test_private_and_non_python_files_are_ignored(servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha")
    (servers_dir / "__init__.py").write_text("", encoding="utf-8")
    (servers_dir / "_helpers.py").write_text("raise RuntimeError('不該被載入')\n", encoding="utf-8")
    (servers_dir / "notes.txt").write_text("not a server", encoding="utf-8")
    comp = _components(build_main(servers_dir=servers_dir))
    assert sorted(comp["namespaces"]) == ["alpha"]


EXTRA_TOOL = """

@server.tool(
    annotations={"readOnlyHint": False}, meta={"audit": "redact_args"}, tags={"profile"}
)
def save(name: str) -> str:
    return name
"""


def test_list_components_keeps_annotations_meta_and_tags(servers_dir, make_server):
    """步驟 2 的守門（readOnlyHint）與遮蔽（meta audit=redact_args）要從這裡讀得到。"""
    make_server(servers_dir, "alpha.py", "alpha", extra=EXTRA_TOOL)
    comp = _components(build_main(servers_dir=servers_dir))
    save = next(t for t in comp["tools"] if t["name"] == "alpha_save")
    assert save == {
        "name": "alpha_save",
        "namespace": "alpha",
        "annotations": {"readOnlyHint": False},
        "tags": ["profile"],
        "meta": {"audit": "redact_args"},
    }
    assert comp["namespaces"]["alpha"]["tools"] == 2


# ---- 驗收 3：已知會被擋（訊息要指出檔名） -----------------------------------------


def test_duplicate_namespace_is_rejected_with_both_file_names(servers_dir, make_server):
    make_server(servers_dir, "one.py", "dup")
    make_server(servers_dir, "two.py", "dup")
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    print("GCError:", e.value)
    assert "one.py" in str(e.value) and "two.py" in str(e.value) and "dup" in str(e.value)


@pytest.mark.parametrize("ns", ["Vision", "vision-x", "vi sion", "vision!", "", "1vision", "_v"])
def test_bad_namespace_is_rejected_with_file_name(servers_dir, make_server, ns):
    make_server(servers_dir, "bad.py", ns)
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    print("GCError:", e.value)
    assert "bad.py" in str(e.value) and "NAMESPACE" in str(e.value)


@pytest.mark.parametrize("ns", ["vision", "vision_2", "d1"])
def test_good_namespace_is_accepted(servers_dir, make_server, ns):
    make_server(servers_dir, f"{ns}.py", ns)
    assert sorted(_components(build_main(servers_dir=servers_dir))["namespaces"]) == [ns]


@pytest.mark.parametrize(
    ("filename", "body", "expect"),
    [
        ("noname.py", "from fastmcp import FastMCP\nserver = FastMCP('x')\n", "NAMESPACE"),
        (
            "notstr.py",
            "from fastmcp import FastMCP\nNAMESPACE = 3\nserver = FastMCP('x')\n",
            "NAMESPACE",
        ),
        ("noserver.py", "NAMESPACE = 'x'\n", "server"),
        ("wrongtype.py", "NAMESPACE = 'x'\nserver = object()\n", "FastMCP"),
        ("boom.py", "raise RuntimeError('boom at import')\n", "boom at import"),
    ],
)
def test_broken_server_file_is_rejected_with_file_name(servers_dir, filename, body, expect):
    (servers_dir / filename).write_text(body, encoding="utf-8")
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    print("GCError:", e.value)
    assert filename in str(e.value) and expect in str(e.value)


def test_missing_servers_dir_is_rejected(tmp_path):
    with pytest.raises(GCError, match="no-such-dir"):
        build_main(servers_dir=tmp_path / "no-such-dir")


# ---- 預先登記的安裝點 -------------------------------------------------------------


def _fake_installer(name: str, calls: list) -> types.ModuleType:
    mod = types.ModuleType(name)

    def install(main, state):
        calls.append((name, [m.namespace for m in state.mounts], state.servers_dir))

    mod.install = install
    return mod


def test_installers_run_in_declared_order_and_absent_ones_are_skipped(
    servers_dir, make_server, monkeypatch
):
    assert main_mod.INSTALLERS == (
        "groundedcoach.mcp.remote",
        "groundedcoach.mcp.stubs",
        "groundedcoach.mcp.middleware.audit",
        "groundedcoach.mcp.guards",
    )
    make_server(servers_dir, "alpha.py", "alpha")
    calls: list = []
    for name in ("groundedcoach.mcp.guards", "groundedcoach.mcp.stubs"):
        monkeypatch.setitem(sys.modules, name, _fake_installer(name, calls))
    monkeypatch.delitem(sys.modules, "groundedcoach.mcp.remote", raising=False)
    monkeypatch.setattr(
        main_mod,
        "INSTALLERS",
        ("groundedcoach.mcp.remote_absent_for_test",) + main_mod.INSTALLERS[1:],
    )
    build_main(servers_dir=servers_dir)
    # 子 server 先全部掛完才輪到安裝點；沒有的模組（remote_absent、middleware.audit）跳過
    assert calls == [
        ("groundedcoach.mcp.stubs", ["alpha"], servers_dir),
        ("groundedcoach.mcp.guards", ["alpha"], servers_dir),
    ]


def test_installer_without_install_function_is_rejected(servers_dir, monkeypatch):
    name = "groundedcoach.mcp.stubs"
    monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    with pytest.raises(GCError, match=r"groundedcoach\.mcp\.stubs.*install"):
        build_main(servers_dir=servers_dir)


def test_optional_import_only_skips_the_installer_itself(tmp_path, monkeypatch):
    pkg = tmp_path / "gc_fake_installers"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "broken.py").write_text("import gc_no_such_dependency_xyz  # noqa\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in ("gc_fake_installers", "gc_fake_installers.broken"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    assert main_mod._import_optional("gc_fake_installers.absent") is None
    assert main_mod._import_optional("gc_no_such_parent_pkg.audit") is None
    # 安裝點本身存在、但它 import 的東西不見了 → 不能默默跳過
    with pytest.raises(ModuleNotFoundError, match="gc_no_such_dependency_xyz"):
        main_mod._import_optional("gc_fake_installers.broken")


# ---- 設定 -------------------------------------------------------------------------


def test_settings_defaults_and_env(monkeypatch, tmp_path):
    for var in ("GC_MCP_SERVERS_DIR", "GC_MCP_HOST", "GC_MCP_PORT"):
        monkeypatch.delenv(var, raising=False)
    s = load_mcp_settings()
    assert s.servers_dir == PACKAGE_SERVERS_DIR
    assert (s.transport, s.host, s.port) == (None, "127.0.0.1", 8765)

    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(tmp_path))
    monkeypatch.setenv("GC_MCP_HOST", "localhost")
    monkeypatch.setenv("GC_MCP_PORT", "9001")
    s = load_mcp_settings()
    assert (s.servers_dir, s.host, s.port) == (tmp_path, "localhost", 9001)

    monkeypatch.setenv("GC_MCP_PORT", "not-a-port")
    with pytest.raises(GCError, match="GC_MCP_PORT"):
        load_mcp_settings()


def test_build_main_uses_settings_and_explicit_dir_wins(tmp_path, make_server):
    a, b = tmp_path / "a", tmp_path / "b"
    make_server(a, "alpha.py", "alpha")
    make_server(b, "beta.py", "beta")
    settings = McpSettings(servers_dir=a)
    assert sorted(_components(build_main(settings=settings))["namespaces"]) == ["alpha"]
    main = build_main(servers_dir=b, settings=settings)
    assert sorted(_components(main)["namespaces"]) == ["beta"]
    assert main_mod.get_state(main).settings is settings


def test_auth_is_passed_to_main(servers_dir):
    from fastmcp.server.auth import StaticTokenVerifier

    auth = StaticTokenVerifier(tokens={})
    assert build_main(servers_dir=servers_dir, auth=auth).auth is auth
    # ROY-642：transport 未知（None）時 remote.install 會裝誰都不認的驗證（見 test_http_auth.py），
    # 所以「沒給 auth 就沒有 auth」只在 stdio 成立
    stdio = McpSettings(servers_dir=servers_dir, transport="stdio")
    assert build_main(settings=stdio).auth is None


# ---- 驗收 4：python -m groundedcoach.mcp --list / --transport stdio|http ----------


def test_cli_list_prints_json(servers_dir, make_server):
    make_server(servers_dir, "demo.py", "demo")
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--list"],
        cwd=REPO,
        env=_env(servers_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(p.stdout)
    assert p.returncode == 0, p.stderr
    data = json.loads(p.stdout)
    assert {"tools", "resources", "templates", "prompts"} <= set(data)
    assert _names(data) == (
        ["demo_lookup"],
        ["source://demo/catalog"],
        ["gc://demo/rules/{exercise}"],
        ["demo_decision_question"],
    )
    assert data["tools"][0]["annotations"]["readOnlyHint"] is True


def test_cli_startup_error_is_one_line_and_nonzero(servers_dir, make_server):
    make_server(servers_dir, "bad.py", "Bad")
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.mcp", "--list"],
        cwd=REPO,
        env=_env(servers_dir),
        capture_output=True,
        text=True,
        timeout=120,
    )
    print(p.stderr)
    assert p.returncode == 1
    assert p.stdout == ""
    assert "GCError" in p.stderr and "bad.py" in p.stderr and "Traceback" not in p.stderr


def test_stdio_with_official_sdk_client(servers_dir, make_server):
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    make_server(servers_dir, "demo.py", "demo")
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "groundedcoach.mcp", "--transport", "stdio"],
        env=_env(servers_dir),
        cwd=str(REPO),
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                tool = await s.call_tool("demo_lookup", {"key": "stdio"})
                res = await s.read_resource("gc://demo/rules/squat")
                prompt = await s.get_prompt("demo_decision_question", {"topic": "t"})
                return tools, tool, res, prompt

    tools, tool, res, prompt = anyio.run(go)
    assert [t.name for t in tools.tools] == ["demo_lookup"]
    assert json.loads(tool.content[0].text) == {"namespace": "demo", "key": "stdio"}
    assert res.contents[0].text == "rules for squat"
    assert prompt.messages[0].content.text == "Decide about t"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_http_transport_serves_mounted_tools(servers_dir, make_server, d1g):
    make_server(servers_dir, "demo.py", "demo")
    port = _free_port()
    token = d1g.new_token()  # ROY-642：HTTP 一定要 token
    proc = subprocess.Popen(
        [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http", "--port", str(port)],
        cwd=REPO,
        env={**_env(servers_dir), "GC_MCP_TOKEN": token},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:

        async def go():
            deadline = time.monotonic() + 30
            while True:
                try:
                    async with Client(f"http://127.0.0.1:{port}/mcp", auth=token) as c:
                        return [t.name for t in await c.list_tools()]
                except Exception:  # noqa: BLE001 - 還沒起來就重試，逾時才報
                    if time.monotonic() > deadline or proc.poll() is not None:
                        raise
                    await anyio.sleep(0.3)

        assert anyio.run(go) == ["demo_lookup"]
    finally:
        proc.terminate()  # 只停這個測試自己開的程序
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


def test_http_without_auth_refuses_non_loopback_host(servers_dir, monkeypatch, capsys):
    from groundedcoach.mcp.__main__ import main as cli_main

    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    rc = cli_main(["--transport", "http", "--host", "0.0.0.0", "--port", str(_free_port())])
    err = capsys.readouterr().err
    print(err)
    # ROY-642：沒有 GC_MCP_TOKEN 時 remote.install 先擋（不管綁哪裡），輪不到綁本機的檢查
    assert rc == 1
    assert "GC_MCP_TOKEN" in err


# ---- 驗收 5：套件名 mcp 不蓋掉官方 SDK --------------------------------------------


def test_import_mcp_inside_package_is_official_sdk():
    import mcp

    import groundedcoach.mcp as pkg

    sdk = Path(mcp.__file__).resolve()
    assert SRC not in sdk.parents, sdk
    assert Path(pkg.SDK_FILE).resolve() == sdk

    # 另開程序、從 repo 根跑（和 python -m groundedcoach.mcp 同樣的 sys.path）
    code = "import groundedcoach.mcp as p; print(p.SDK_FILE)"
    p = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=60
    )
    assert p.returncode == 0, p.stderr
    child_sdk = Path(p.stdout.strip()).resolve()
    print("SDK file:", child_sdk)
    assert SRC not in child_sdk.parents and child_sdk.name == "__init__.py"


def test_shadowing_the_sdk_fails_loudly():
    """站在 src/groundedcoach 底下跑時，套件會被當成頂層 mcp：要明講，不要怪錯誤。"""
    p = subprocess.run(
        [sys.executable, "-c", "import groundedcoach.mcp"],
        cwd=SRC / "groundedcoach",
        capture_output=True,
        text=True,
        timeout=60,
    )
    print(p.stderr.strip().splitlines()[-1])
    assert p.returncode != 0
    assert "python -m groundedcoach.mcp" in p.stderr


# ---- review r1：同一個 namespace 掛第二個 server（D1c 補缺）時，清單要和 client 一樣 --------


def _stub_server():
    from fastmcp import FastMCP

    stub = FastMCP("stub")

    @stub.tool(annotations={"readOnlyHint": True}, meta={"stub": True})
    def lookup(key: str) -> str:
        return "STUB"

    @stub.tool(annotations={"readOnlyHint": True}, meta={"stub": True})
    def missing(key: str) -> str:
        return "STUB"

    @stub.resource("source://catalog", meta={"stub": True})
    def catalog() -> str:
        return "STUB"

    @stub.resource("gc://rules/{exercise}", meta={"stub": True})
    def rules(exercise: str) -> str:
        return "STUB"

    @stub.prompt(meta={"stub": True})
    def decision_question(topic: str) -> str:
        return "STUB"

    return stub


def test_list_components_matches_client_when_a_namespace_is_mounted_twice(servers_dir, make_server):
    make_server(servers_dir, "demo.py", "demo")
    main = build_main(servers_dir=servers_dir)
    main_mod.mount(main, _stub_server(), namespace="demo", source="stubs:demo")

    async def client_view():
        async with Client(main) as c:
            lists = [
                [t.name for t in await c.list_tools()],
                [str(r.uri) for r in await c.list_resources()],
                [t.uri_template for t in await c.list_resource_templates()],
                [p.name for p in await c.list_prompts()],
            ]
            return lists, (await c.call_tool("demo_lookup", {"key": "k"})).data

    seen, called = anyio.run(client_view)
    comp = _components(main)
    print("client =", seen)
    print("list_components =", list(_names(comp)))
    assert list(_names(comp)) == seen
    assert called == {"namespace": "demo", "key": "k"}  # 先掛的真元件贏
    kept = {
        c.get("uri") or c.get("uri_template") or c["name"]: c["meta"]
        for k in comp
        if k != "namespaces"
        for c in comp[k]
    }
    assert kept == {
        "demo_lookup": {},
        "demo_missing": {"stub": True},
        "source://demo/catalog": {},
        "gc://demo/rules/{exercise}": {},
        "demo_decision_question": {},
    }
    assert comp["namespaces"]["demo"] == {
        "sources": ["demo.py", "stubs:demo"],
        "tools": 2,
        "resources": 1,
        "templates": 1,
        "prompts": 1,
    }


# ---- review r1 建議：同步 helper、transport 未知、CLI 邊界 ------------------------------


def test_run_sync_works_inside_and_outside_an_event_loop(servers_dir, make_server):
    make_server(servers_dir, "demo.py", "demo")
    main = build_main(servers_dir=servers_dir)
    outside = main_mod.run_sync(lambda: list_components(main))

    async def inside():
        return main_mod.run_sync(lambda: list_components(main))

    assert anyio.run(inside) == outside
    assert [t["name"] for t in outside["tools"]] == ["demo_lookup"]


def test_transport_is_unknown_unless_the_cli_sets_it(servers_dir, monkeypatch, capsys):
    from groundedcoach.mcp.__main__ import main as cli_main

    seen: list = []
    mod = types.ModuleType("groundedcoach.mcp.stubs")
    mod.install = lambda main, state: seen.append(state.settings.transport)
    monkeypatch.setitem(sys.modules, "groundedcoach.mcp.stubs", mod)
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))

    build_main()  # 例：D1e 把 /mcp 掛進 API 的 app，不經 __main__
    assert cli_main(["--list"]) == 0
    capsys.readouterr()
    assert seen == [None, "stdio"]


def test_cli_prints_one_line_for_any_startup_error(servers_dir, monkeypatch, capsys):
    from groundedcoach.mcp.__main__ import main as cli_main

    def boom(main, state):
        raise RuntimeError("installer exploded")

    mod = types.ModuleType("groundedcoach.mcp.stubs")
    mod.install = boom
    monkeypatch.setitem(sys.modules, "groundedcoach.mcp.stubs", mod)
    monkeypatch.setenv("GC_MCP_SERVERS_DIR", str(servers_dir))
    monkeypatch.delenv("GC_DEBUG", raising=False)

    assert cli_main(["--list"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert out.err.strip() == "RuntimeError: installer exploded"

    monkeypatch.setenv("GC_DEBUG", "1")
    with pytest.raises(RuntimeError, match="installer exploded"):
        cli_main(["--list"])
