"""45 休息建議（ROY-647 D5a3）：做完一組，下一組前建議休息幾秒。

在 Coach（50）之前跑：報告第四段要放休息秒數（rest_sec，D6a 從這裡帶過去）。
經 MCP 呼叫唯讀工具 session_rest_advice(session_id, user_id)，結果（合約 C1c 的 RestAdvice：
session_id、seconds、basis、reason）放在 ctx.data["rest_advice"]。

不是必要的站（required=False）：失敗時這一站記 failed，ctx.data 沒有 rest_advice，
報告照出、工作照樣 done；報告第四段的 rest_sec 填 null，rest_basis 寫原因（這一站的錯誤）。
"""

from __future__ import annotations

from groundedcoach.agents import JobContext, Station, StationError

TOOL = "session_rest_advice"


class RestStation(Station):
    name = "rest"
    display_name = "Rest advice"
    required = False

    async def run(self, ctx: JobContext) -> None:
        # session_id 平常在 ctx 上；骨架站只放了 ctx.data["session"]（D1f 的鍵）時從那裡拿
        session = ctx.data.get("session")
        session_id = ctx.session_id or (
            session.get("session_id") if isinstance(session, dict) else None
        )
        if not session_id or not ctx.user_id:
            raise StationError("missing_input", "rest advice needs session_id and user_id")
        if ctx.mcp_readonly is None:
            raise StationError("no_mcp", "no MCP client for this job")
        result = await ctx.mcp_readonly.call_tool(
            TOOL, {"session_id": session_id, "user_id": ctx.user_id}
        )
        advice = result.structured_content
        if not isinstance(advice, dict) or not isinstance(advice.get("seconds"), int):
            raise StationError("bad_result", f"{TOOL} did not return a RestAdvice")
        ctx.data["rest_advice"] = advice


station = RestStation()
