"""65 報告保底（D1f）：ctx.report 還是空的才填合約的範例報告，並標 meta.source=fixture。

Coach（50）與 Verifier（60）到位後 ctx.report 已經有內容，這站就跳過。
範例報告是合約本身的檔（不經 MCP）；session_id、user_id、exercise 換成這個工作的。
沒有 Verifier、沒有提示詞，所以 meta.verified_by、meta.prompt_ref 設 null；
也沒有語言模型寫，meta.model 設 null（ROY-727：範例檔的 model 是示範值，不能留著）。
"""

from __future__ import annotations

import copy

from groundedcoach import contracts
from groundedcoach.agents.base import JobContext, Station

REPORT_EXAMPLE = "contracts/fixtures/report/all_verified.json"
FIXTURE_SOURCE = "fixture"


class ReportFallbackStation(Station):
    name = "report_fallback"
    display_name = "Fallback report"
    required = True

    def skip_if(self, ctx: JobContext) -> bool:
        return bool(ctx.report)

    async def run(self, ctx: JobContext) -> None:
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
