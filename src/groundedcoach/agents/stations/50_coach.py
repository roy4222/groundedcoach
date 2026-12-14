"""50 Coach（D6a，ROY-654）：寫報告四段，結果放進 ctx.report；草稿放 ctx.data["coach_draft"]。

只用 ctx.mcp_readonly（唯讀呼叫器）。讀 ctx.data 的 judge_results（40 站）、rest_advice（45 站）
與 questions（10 站，算「做得好」能指到哪些通過的檢查用），
沒有就當作沒有（候選照樣產生、休息秒數是 null 加原因）。兩個鍵的格式寫在 agents/coach.py 的
DATA_JUDGE、DATA_REST 旁邊（judge_results 每筆要帶 questions.json 的 maps_to_rule）。
required 是 False：Coach 失敗時後面的站照跑，65 報告保底站接手；輸入錯誤（coach_input_invalid，
例：校正紀錄不合格）時 65 不補範例報告、工作失敗（ROY-806）。
語言模型的 client 用 station.client（測試換成 FakeClient）；沒設就照 GC_COACH_LLM 建（env.d/D6a.env）。
"""

from __future__ import annotations

from typing import Any

from groundedcoach.agents.base import JobContext, Station, StationError
from groundedcoach.agents.coach import DATA_JUDGE, DATA_REST, load_client, write_report

_UNSET: Any = object()


class CoachStation(Station):
    name = "coach"
    display_name = "Coach"
    required = False

    def __init__(self) -> None:
        self.client: Any = _UNSET  # 測試可直接設成 FakeClient 或 None（不叫語言模型）

    async def run(self, ctx: JobContext) -> None:
        if ctx.mcp_readonly is None:
            raise StationError("no_mcp", "Coach needs ctx.mcp_readonly")
        if not ctx.session_id or not ctx.user_id:
            raise StationError("coach_input_missing", "job has no session_id or user_id")
        client = load_client() if self.client is _UNSET else self.client
        result = await write_report(
            ctx.mcp_readonly,
            client,
            session_id=ctx.session_id,
            user_id=ctx.user_id,
            exercise=ctx.exercise,
            lang=ctx.lang,
            judge_results=ctx.data.get(DATA_JUDGE),
            rest_advice=ctx.data.get(DATA_REST),
            job_id=ctx.job_id,
            questions=ctx.data.get("questions"),
        )
        ctx.data["coach_draft"] = result.draft
        ctx.report.update(result.report)


station = CoachStation()
