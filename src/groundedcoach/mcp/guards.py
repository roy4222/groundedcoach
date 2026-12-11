"""啟動守門（D1a 步驟 2）：每個工具都要明確標 readOnlyHint=True 或 False，否則不啟動。

不看名字開頭（期中 mcp_server/audit.py 的做法）：掛載後 `profile_save` 這種名字會被默默放行。
安裝順序排在最後（main.INSTALLERS），別台的子 server、假站上的工具也一起檢查。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import TypeVar

from fastmcp import FastMCP

from groundedcoach.errors import GCError
from groundedcoach.mcp.main import MainState, _namespace_of_name

T = TypeVar("T")


def run_sync(fn: Callable[[], Awaitable[T]]) -> T:
    """在同步的 build_main 裡跑 async；呼叫端已在事件迴圈裡時改到另一條執行緒跑。"""

    async def _call() -> T:
        return await fn()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_call())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, _call()).result()


def install(main: FastMCP, state: MainState) -> None:
    tools = run_sync(lambda: main.list_tools(run_middleware=False))
    unmarked = [
        t.name for t in tools if t.annotations is None or t.annotations.read_only_hint is None
    ]
    if not unmarked:
        return
    sources: dict[str, list[str]] = {}
    for m in state.mounts:
        sources.setdefault(m.namespace, []).append(m.source)
    known = list(sources)

    def where(name: str) -> str:
        ns = _namespace_of_name(name, known)
        return f"{name}（{'、'.join(sources[ns])}）" if ns else name

    raise GCError(
        "MCP 工具都要明確標唯讀或寫入，這些沒標："
        + "、".join(where(n) for n in unmarked)
        + "。寫法：@server.tool(annotations={'readOnlyHint': True})，寫入類標 False"
    )
