"""30 骨架與計次（D1f）：vision_analyze_set(video_ref, exercise, user_id, session_id) → ctx.data["session"]。

- 不傳程度：背景不改規則門檻（12/10 決定 13）。
- session_id 傳這個工作的（API 給的 s_<工作代號>，ROY-650 合約加的選填參數），網頁和後面的站用同一個查得到。
- 一次呼叫做完骨架與計次，所以用 ctx.substep 拆成「骨架」「計次」兩個顯示步驟，
  毫秒取 session.perf 的 pose_ms_total、count_ms_total；perf 沒有這個值就照實際經過的時間。
- options.start_from_session 有值時整站跳過（即時模式做完一組直接產報告；40_judge 自己取 session）。
"""

from __future__ import annotations

import time
from typing import Any

from groundedcoach.agents.base import JobContext, Station, StationError, starts_from_session
from groundedcoach.agents.runner import require_mcp, tool_data


def _ms_from_perf(substep: Any, session: dict, key: str) -> None:
    """D1d 的 substep 離開時用「進入時間」算毫秒；把進入時間往前推成 perf 的毫秒數。

    tests/agents/test_stations.py 檢查 end 事件的 ms 等於 perf：D1d 改了算法這裡會被抓到。
    """
    ms = (session.get("perf") or {}).get(key)
    if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms >= 0:
        substep._t0 = time.perf_counter() - ms / 1000


class VisionStation(Station):
    name = "vision"
    display_name = "Analyze video"
    required = True
    skip_if = starts_from_session

    async def run(self, ctx: JobContext) -> None:
        mcp = require_mcp(ctx)
        if not ctx.video_ref:
            raise StationError("missing_video", "job has no video_ref")
        args = {"video_ref": ctx.video_ref, "exercise": ctx.exercise, "user_id": ctx.user_id}
        if ctx.session_id:
            args["session_id"] = ctx.session_id
        with ctx.substep("pose", "Pose") as pose:
            session = tool_data(await mcp.call_tool("vision_analyze_set", args))
            if not isinstance(session, dict):
                raise StationError("bad_session", "vision_analyze_set did not return an object")
            _ms_from_perf(pose, session, "pose_ms_total")
        with ctx.substep("count", "Count reps") as count:
            if not isinstance(session.get("reps"), list):
                raise StationError("bad_session", "session has no reps list")
            ctx.data["session"] = session
            _ms_from_perf(count, session, "count_ms_total")


station = VisionStation()
