"""40 決策模型（D1f）：每一下各問一次 judge_ask_rep → ctx.data["judge_results"]（以第幾下為鍵）。

- 問哪幾下：session.reps 裡 counted 不是 false 的；最多 GC_JUDGE_MAX_REPS 下（預設 30），避免費用失控。
- 每問完一下呼叫 ctx.progress(第幾下, 共幾下)。
- GC_ORCH_MODE=parallel（預設）時各下同時發問，sequential 時一下一下問（和總管同一個設定）。
- 單次逾時由 judge_ask_rep 自己降級（ROY-606）；這站只設整段上限 timeout_s。
- 某一下呼叫失敗記 None、其他下照問；每一下都失敗才算這站失敗。
- session 沒有在 ctx.data（30 被 start_from_session 跳過）時，用 session_get_session 取
  options.start_from_session 那一組。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from groundedcoach.agents.base import JobContext, McpCaller, Station, StationError
from groundedcoach.agents.runner import require_mcp, tool_data
from groundedcoach.agents.settings import load_mode

DEFAULT_MAX_REPS = 30


def max_reps() -> int:
    raw = (os.environ.get("GC_JUDGE_MAX_REPS") or "").strip() or str(DEFAULT_MAX_REPS)
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        raise StationError("bad_setting", f"GC_JUDGE_MAX_REPS must be a positive integer: {raw!r}")
    return value


def reps_to_ask(session: dict) -> list[int]:
    reps = session.get("reps") or []
    return [
        r["rep"] for r in reps if isinstance(r.get("rep"), int) and r.get("counted") is not False
    ]


def keyframes_by_rep(session: dict) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for kf in session.get("keyframes") or []:
        if isinstance(kf.get("rep"), int) and kf.get("id"):
            out.setdefault(kf["rep"], []).append(kf["id"])
    return out


async def _session(ctx: JobContext, mcp: McpCaller) -> dict:
    session = ctx.data.get("session")
    if session is None:
        # 即時模式：要判的是 options.start_from_session 那一組（D1e 的 ctx.session_id 是這個工作自己的）
        session_id = ctx.options.get("start_from_session") or ctx.session_id
        if not session_id:
            raise StationError("no_session", "no session to judge")
        result = await mcp.call_tool("session_get_session", {"session_id": session_id})
        session = ctx.data["session"] = tool_data(result)
    if not isinstance(session, dict):
        raise StationError("bad_session", "session is not an object")
    return session


class JudgeStation(Station):
    name = "judge"
    display_name = "Ask decision model"
    required = True
    timeout_s = 300.0

    async def run(self, ctx: JobContext) -> None:
        mcp = require_mcp(ctx)
        limit = max_reps()
        session = await _session(ctx, mcp)
        session_id = session.get("session_id") or ctx.session_id
        frames = keyframes_by_rep(session)
        reps = reps_to_ask(session)[:limit]
        total = len(reps)
        results: dict[int, Any] = {}
        failed: list[int] = []

        async def ask(rep: int) -> None:
            args = {
                "session_id": session_id,
                "exercise": ctx.exercise,
                "rep": rep,
                "keyframe_ids": frames.get(rep, []),
            }
            try:
                results[rep] = tool_data(await mcp.call_tool("judge_ask_rep", args))
            except Exception:  # 事件已記下這次呼叫失敗；CancelledError 不接
                results[rep] = None
                failed.append(rep)
            ctx.progress(len(results), total)

        if load_mode() == "parallel":
            await asyncio.gather(*(ask(rep) for rep in reps))
        else:
            for rep in reps:
                await ask(rep)
        ctx.data["judge_results"] = {rep: results[rep] for rep in reps}
        if total and len(failed) == total:
            raise StationError("judge_failed", f"judge_ask_rep failed for all {total} reps")


station = JudgeStation()
