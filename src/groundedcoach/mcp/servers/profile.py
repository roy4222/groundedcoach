"""profile namespace（ROY-675 D5a 步驟 2）：使用者背景（程度、傷病、身高體重）。

掛載後的名字以命名表 contracts/mcp/profile.json 為準：profile_get、profile_save、
resource 模板 user://profile/{user_id}。資料與驗證都在 groundedcoach.store.profiles
（HTTP 的 /api/users/{user_id}/profile 走同一個函式）。

profile_save 帶 meta audit=redact_args：傷病、身高體重是個資，稽核只記參數鍵名（D1a 步驟 2）。
加掛模組：groundedcoach.store.policy（D5a3，get_policy）；還沒到時由 D1c 的假站補上。
"""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ResourceError
from pydantic import Field

from groundedcoach.errors import GCError
from groundedcoach.mcp.servers.session import READ_ONLY, WRITES, UserId, tool_errors
from groundedcoach.store import register_plugins
from groundedcoach.store.profiles import ProfileStore

NAMESPACE = "profile"
PLUGINS = ("groundedcoach.store.policy",)
SAVE_META = {"audit": "redact_args"}  # 個資：稽核只記參數鍵名


def make_server() -> FastMCP:
    server = FastMCP(NAMESPACE)

    @server.tool(name="get", annotations=READ_ONLY)
    def get_profile(user_id: UserId) -> dict:
        """Return the user's background; a user who never filled it gets the default (is_default)."""
        with tool_errors():
            return ProfileStore().get(user_id)

    @server.tool(name="save", annotations=WRITES, meta=dict(SAVE_META))
    def save_profile(
        user_id: UserId,
        profile: Annotated[dict[str, Any], Field(description="UserProfile 內容（合約 C1c）")],
    ) -> dict:
        """Save the user's background (validated against the contract) and return it."""
        with tool_errors():
            return ProfileStore().save(user_id, profile)

    @server.resource(
        "user://{user_id}",
        name="user_profile",
        mime_type="application/json",
        annotations={"readOnlyHint": True},
    )
    def user_profile(user_id: str) -> str:
        """User background (read-only, for MCP Inspector)."""
        try:
            return json.dumps(ProfileStore().get(user_id), ensure_ascii=False)
        except GCError as e:
            raise ResourceError(str(e)) from None

    register_plugins(server, PLUGINS)
    return server


server = make_server()
