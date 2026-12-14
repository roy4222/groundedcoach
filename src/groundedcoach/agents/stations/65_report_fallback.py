"""65 報告保底（D1f）：ctx.report 還是空的才填合約的範例報告，並標 meta.source=fixture。

Coach（50）與 Verifier（60）到位後 ctx.report 已經有內容，這站就跳過。
例外（ROY-806）：Coach 因為輸入錯誤失敗（coach_input_invalid：規則、校正紀錄不合格，session 沒有動作…，
重跑也一樣）時不補範例，這站失敗（同一個代碼）、工作失敗；不然使用者拿到的是看起來像真的範例報告。
Coach 因為其他原因失敗（例：沒有 MCP、讀不到資料）照舊補範例。
範例報告是合約本身的檔（不經 MCP）；session_id、user_id、exercise 換成這個工作的。
沒有 Verifier、沒有提示詞，所以 meta.verified_by、meta.prompt_ref 設 null；
也沒有語言模型寫，meta.model 設 null（ROY-727：範例檔的 model 是示範值，不能留著）。
"""

from __future__ import annotations

import copy

from groundedcoach import contracts
from groundedcoach.agents.base import JobContext, Station, StationError

REPORT_EXAMPLE = "contracts/fixtures/report/all_verified.json"
FIXTURE_SOURCE = "fixture"
COACH_INPUT_INVALID = "coach_input_invalid"  # 50 Coach 的錯誤代碼（agents/coach.py）


class ReportFallbackStation(Station):
    name = "report_fallback"
    display_name = "Fallback report"
    required = True

    def skip_if(self, ctx: JobContext) -> bool:
        return bool(ctx.report)

    async def run(self, ctx: JobContext) -> None:
        if any(r.name == "coach" and r.error_code == COACH_INPUT_INVALID for r in ctx.stages):
            raise StationError(
                COACH_INPUT_INVALID,
                "Coach could not use this job's rules, calibration record or session; "
                "no example report in its place",
            )
        report = copy.deepcopy(contracts.load_example(REPORT_EXAMPLE))
        report.update(session_id=ctx.session_id, user_id=ctx.user_id, exercise=ctx.exercise)
        report["meta"] = {
            **(report.get("meta") or {}),
            "source": FIXTURE_SOURCE,
            "verified_by": None,
            "prompt_ref": None,
            "model": None,
        }
        ctx.report.update(report)


station = ReportFallbackStation()
