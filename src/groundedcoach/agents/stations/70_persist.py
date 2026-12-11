"""70 存檔（D1f）：session_save_report(user_id, session_id, report) 存 ctx.report。

工作收尾時 D1e 會再存一次加上 trace 的版本（同一個 session_id），所以這裡不用回傳值改 ctx.report。
"""

from __future__ import annotations

from groundedcoach.agents.base import JobContext, Station, StationError
from groundedcoach.agents.runner import require_mcp


class PersistStation(Station):
    name = "persist"
    display_name = "Save"
    required = True

    async def run(self, ctx: JobContext) -> None:
        mcp = require_mcp(ctx)
        if not ctx.report:
            raise StationError("no_report", "there is no report to save")
        args = {"user_id": ctx.user_id, "session_id": ctx.session_id, "report": ctx.report}
        await mcp.call_tool("session_save_report", args)


station = PersistStation()
