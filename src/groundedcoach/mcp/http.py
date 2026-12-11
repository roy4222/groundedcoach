"""D1g（ROY-642）：把主 MCP server 的 /mcp 掛進 D1e 的 API app（同一個程序、同一個埠）。

D1e 的 create_app 找得到這個模組就呼叫 install(app)，並在 app 的 lifespan 裡進 lifespan(app)
（介面見 groundedcoach/api/app.py）。

  有 GC_MCP_TOKEN：照平常的方式建主 server（transport="http"，remote.install 裝 token 驗證），
                   /mcp 走 Streamable HTTP，沒帶或帶錯 token 一律 401。
  沒有 GC_MCP_TOKEN：不掛 /mcp，API 照常起來，stderr 印一行原因。/mcp 不會沒有 token 就開著。
"""

from __future__ import annotations

import contextlib
import dataclasses
import sys
from collections.abc import AsyncIterator
from typing import Any

from starlette.routing import Route

from groundedcoach.errors import GCError
from groundedcoach.mcp.main import build_main
from groundedcoach.mcp.remote import TOKEN_ENV, read_token
from groundedcoach.mcp.settings import McpSettings, load_mcp_settings

MCP_PATH = "/mcp"


def build_http_app(*, settings: McpSettings | None = None) -> Any:
    """主 server 的 Starlette app，端點在 MCP_PATH。沒有 token 時 build_main 就會丟 GCError。"""
    settings = dataclasses.replace(settings or load_mcp_settings(), transport="http")
    return build_main(settings=settings).http_app(path=MCP_PATH)


def install(app: Any) -> None:
    app.state.mcp_app = None
    if read_token() is None:
        print(f"[mcp] {TOKEN_ENV} not set: {MCP_PATH} is not mounted", file=sys.stderr)
        return
    taken = [r for r in app.router.routes if getattr(r, "path", None) == MCP_PATH]
    if taken:
        # 端點檔先註冊、比對時先贏：放著不管會默默蓋掉要 token 的 /mcp
        raise GCError(f"{MCP_PATH} 已經被 API 的端點佔用（{taken[0]!r}），不能再掛主 MCP server")
    mcp_app = build_http_app()
    # 用 Route 不用 Mount：Mount("/mcp") 只接 /mcp/…，打 /mcp 會先被轉址。
    # 整個 mcp_app 當 ASGI 端點，它自己的驗證 middleware 才會跑到。
    # 插在最前面：萬用路由（例 /{name}、掛在 / 的靜態檔）也蓋不掉它。
    app.router.routes.insert(0, Route(MCP_PATH, endpoint=mcp_app))
    app.state.mcp_app = mcp_app


@contextlib.asynccontextmanager
async def lifespan(app: Any) -> AsyncIterator[None]:
    """mcp_app 的 lifespan 要跟著 API 一起開關（裡面啟動 MCP 的 session manager）。"""
    mcp_app = getattr(app.state, "mcp_app", None)
    if mcp_app is None:
        yield
        return
    async with mcp_app.lifespan(mcp_app):
        yield
