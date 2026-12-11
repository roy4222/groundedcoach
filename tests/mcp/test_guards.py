"""ROY-663 步驟 2：守門（驗收第 7 條）。每個工具都要明確標 readOnlyHint，不看名字開頭。"""

from __future__ import annotations

import anyio
import pytest

from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main


def _tool(name: str, annotations: str) -> str:
    return f"""

@server.tool({annotations})
def {name}(x: str) -> str:
    return x
"""


def test_unmarked_tool_blocks_startup_then_marking_it_fixes(servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha", extra=_tool("save", ""))
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    print("GCError:", e.value)
    assert "alpha_save" in str(e.value) and "alpha.py" in str(e.value)
    assert "alpha_lookup" not in str(e.value)  # 有標的不列

    make_server(
        servers_dir, "alpha.py", "alpha", extra=_tool("save", "annotations={'readOnlyHint': False}")
    )
    build_main(servers_dir=servers_dir)


def test_annotations_without_read_only_hint_still_blocks(servers_dir, make_server):
    make_server(
        servers_dir, "alpha.py", "alpha", extra=_tool("save", "annotations={'title': 'Save'}")
    )
    with pytest.raises(GCError, match="alpha_save"):
        build_main(servers_dir=servers_dir)


def test_guard_does_not_judge_by_name_prefix(servers_dir, make_server):
    # 期中靠名字開頭（write_／delete_／set_）判斷；現在只看標示
    make_server(
        servers_dir,
        "alpha.py",
        "alpha",
        extra=_tool("write_note", "annotations={'readOnlyHint': True}") + _tool("get_note", ""),
    )
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    assert "alpha_get_note" in str(e.value) and "alpha_write_note" not in str(e.value)


def test_guard_works_when_built_inside_an_event_loop(servers_dir, make_server):
    make_server(servers_dir, "alpha.py", "alpha", extra=_tool("save", ""))

    async def go():
        build_main(servers_dir=servers_dir)

    with pytest.raises(GCError, match="alpha_save"):
        anyio.run(go)


def test_shadowed_unmarked_stub_tool_still_blocks(servers_dir, make_server, monkeypatch):
    """D1c 的假站排在守門前面裝；被同名真元件蓋住的假工具沒標，一樣擋，名字只列一次。"""
    import sys
    import types

    from fastmcp import FastMCP

    from groundedcoach.mcp import main as main_mod

    make_server(servers_dir, "alpha.py", "alpha")

    def install(main, state):
        stub = FastMCP("stub")

        @stub.tool()
        def lookup(key: str) -> str:
            return "STUB"

        main_mod.mount(main, stub, namespace="alpha", source="stubs:alpha")

    mod = types.ModuleType("groundedcoach.mcp.stubs")
    mod.install = install
    monkeypatch.setitem(sys.modules, "groundedcoach.mcp.stubs", mod)
    with pytest.raises(GCError) as e:
        build_main(servers_dir=servers_dir)
    print("GCError:", e.value)
    assert str(e.value).count("alpha_lookup") == 1 and "stubs:alpha" in str(e.value)
