"""10 取背景（D1f）：profile_get、profile_get_policy → ctx.data["profile"]、ctx.data["policy"]。

背景只給之後的站挑重點與口吻，不改規則門檻（12/10 決定 13）。拿不到背景流程照跑（required=False）；
工作沒有 user_id 就跳過。
"""

from __future__ import annotations

from groundedcoach.agents.base import JobContext, Station
from groundedcoach.agents.runner import require_mcp, tool_data


class ProfileStation(Station):
    name = "profile"
    display_name = "Load profile"
    required = False

    def skip_if(self, ctx: JobContext) -> bool:
        return not ctx.user_id

    async def run(self, ctx: JobContext) -> None:
        mcp = require_mcp(ctx)
        user = {"user_id": ctx.user_id}
        ctx.data["profile"] = tool_data(await mcp.call_tool("profile_get", user))
        policy = await mcp.call_tool("profile_get_policy", {**user, "exercise": ctx.exercise})
        ctx.data["policy"] = tool_data(policy)


station = ProfileStation()
