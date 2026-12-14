"""62 逐下檢查清單（D6b5，ROY-690）：每一下 × 每條規則的檢查列寫進報告的 reps。

在 60 Verifier 之後、65 報告保底之前。讀 ctx.data 的 session（30 站）、rules 與 questions（10 站）、
judge_results（40 站，以第幾下為鍵）；鍵名照 D1f。ctx.report 還是空的（Coach 還沒到位）就跳過，
由 65 帶範例報告。資料平常都已經在 ctx.data，這一站不呼叫 MCP。
規則經 verifier.rep_checks.report_rules 換成 session 姿勢後端那組的門檻，和 50 Coach、60 Verifier
同一份（ROY-790／773）；校正紀錄不合格 ⇒ StationError(bad_input)。ctx 放的是已經換過門檻的
ExerciseRules 時原樣用，和 60 一樣（report_rules 冪等，ROY-806）。

例外（ROY-785）：從既有 session 開始的工作（options.start_from_session，即時模式）30 站跳過，
session 平常由 40 決策模型取進 ctx.data；40 因為動作沒有題庫而跳過時 ctx.data 沒有 session，
這一站就自己經唯讀 MCP 的 session_get_session 取那一組，放回 ctx.data["session"]。
"""

from __future__ import annotations

from groundedcoach.agents.base import JobContext, StationError
from groundedcoach.agents.runner import tool_data
from groundedcoach.errors import GCError
from groundedcoach.verifier.rep_checks import build_rep_checks, report_rules

SESSION_TOOL = "session_get_session"
MCP_TIMEOUT_S = 10.0


async def _load_started_session(ctx: JobContext) -> None:
    """即時模式、ctx.data 還沒有 session 時取 options.start_from_session 那一組；其他情況不動。

    取回的不是物件 ⇒ StationError(bad_session)，不放進 ctx.data（ROY-785 PR5a）。
    """
    session_id = ctx.options.get("start_from_session")
    if ctx.data.get("session") is not None or not session_id or ctx.mcp_readonly is None:
        return
    result = await ctx.mcp_readonly.call_tool(
        SESSION_TOOL, {"session_id": session_id}, timeout=MCP_TIMEOUT_S
    )
    session = tool_data(result)
    if not isinstance(session, dict):
        raise StationError("bad_session", f"{SESSION_TOOL} did not return a session object")
    ctx.data["session"] = session


class RepChecksStation:
    name = "rep_checks"
    display_name = "Rep checks"
    required = True  # 報告少了檢查清單就不合合約（reps 筆數要等於計入的下數）

    def skip_if(self, ctx: JobContext) -> bool:
        return not ctx.report

    async def run(self, ctx: JobContext) -> None:
        await _load_started_session(ctx)
        missing = [k for k in ("session", "rules") if ctx.data.get(k) is None]
        if missing:
            raise StationError("missing_input", f"ctx.data has no {', '.join(missing)}")
        try:
            # 門檻換成這份 session 姿勢後端那組，和 50 Coach、60 Verifier 同一個函式（ROY-790／773）
            rules = report_rules(ctx.data["rules"], ctx.data["session"])
            reps = build_rep_checks(
                ctx.data["session"],
                rules,
                ctx.data.get("judge_results"),
                questions=ctx.data.get("questions"),
            )
        except GCError as e:
            raise StationError("bad_input", str(e)) from e
        ctx.report["reps"] = reps


station = RepChecksStation()
