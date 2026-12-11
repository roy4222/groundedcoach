"""session namespace（ROY-675 D5a）：分析結果、報告、使用者練過的組。

掛載後的名字以命名表 contracts/mcp/session.json 為準：session_get_session、
session_get_rep_table、session_save_report、session_get_report、session_list。
新版 MCP 無狀態，每個工具都帶明確的 user_id 或 session_id；資料都在 groundedcoach.store。
期中 get_session、get_rep_table 的行為不變（mcp_server/server.py:50-66）。

加掛模組（存在才載入，各自 register(server)）：groundedcoach.store.weekly（D5b1，
weekly_stats）、groundedcoach.store.rest（D5a3，rest_advice）；還沒到時由 D1c 的假站補上。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from groundedcoach.errors import GCError
from groundedcoach.schema.profile import USER_ID_PATTERN
from groundedcoach.store import register_plugins
from groundedcoach.store.sessions import MAX_LIST_LIMIT, SessionStore

NAMESPACE = "session"
PLUGINS = ("groundedcoach.store.weekly", "groundedcoach.store.rest")
READ_ONLY = {"readOnlyHint": True}
WRITES = {"readOnlyHint": False}

SessionId = Annotated[str, Field(description="分析結果的代號")]
UserId = Annotated[str, Field(description="使用者代號", pattern=USER_ID_PATTERN)]


@contextlib.contextmanager
def tool_errors() -> Iterator[None]:
    """GCError → ToolError：client 拿到 is_error 與一行原因，server 照常服務下一個呼叫。"""
    try:
        yield
    except GCError as e:
        raise ToolError(str(e)) from None


def make_server() -> FastMCP:
    server = FastMCP(NAMESPACE)

    @server.tool(annotations=READ_ONLY)
    def get_session(session_id: SessionId) -> dict:
        """Return the full analysis session JSON (read-only)."""
        with tool_errors():
            return SessionStore().get_session(session_id)

    @server.tool(annotations=READ_ONLY)
    def get_rep_table(session_id: SessionId) -> list[dict]:
        """Return the per-rep rows of a session (read-only)."""
        with tool_errors():
            return SessionStore().get_rep_table(session_id)

    @server.tool(annotations=WRITES)
    def save_report(
        user_id: UserId,
        session_id: SessionId,
        report: Annotated[dict[str, Any], Field(description="Report 內容（合約 C1 步驟 2）")],
    ) -> dict:
        """Save the report of one set (atomic write) and return the stored report."""
        with tool_errors():
            return SessionStore().save_report(user_id, session_id, report)

    @server.tool(annotations=READ_ONLY)
    def get_report(session_id: SessionId) -> dict:
        """Return the saved report of one set (read-only)."""
        with tool_errors():
            return SessionStore().get_report(session_id)

    @server.tool(name="list", annotations=READ_ONLY)
    def list_sessions(
        user_id: UserId,
        limit: Annotated[
            int | None,
            Field(description="最多幾筆；不給用後端預設", ge=1, le=MAX_LIST_LIMIT),
        ] = None,
    ) -> dict:
        """List the sets a user has done, newest first; an unknown user gets an empty list."""
        with tool_errors():
            return SessionStore().list_sessions(user_id, limit)

    register_plugins(server, PLUGINS)
    return server


server = make_server()
