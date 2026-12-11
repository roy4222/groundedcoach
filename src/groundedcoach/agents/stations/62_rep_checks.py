"""62 逐下檢查清單（D6b5，ROY-690）：每一下 × 每條規則的檢查列寫進報告的 reps。

在 60 Verifier 之後、65 報告保底之前。讀 ctx.data 的 session（30 站）、rules 與 questions（10 站）、
judge_results（40 站，以第幾下為鍵）；鍵名照 D1f。ctx.report 還是空的（Coach 還沒到位）就跳過，
由 65 帶範例報告。資料都已經在 ctx.data，這一站不呼叫 MCP。
"""

from __future__ import annotations

from groundedcoach.agents.base import JobContext, StationError
from groundedcoach.errors import GCError
from groundedcoach.verifier.rep_checks import build_rep_checks


class RepChecksStation:
    name = "rep_checks"
    display_name = "Rep checks"
    required = True  # 報告少了檢查清單就不合合約（reps 筆數要等於計入的下數）

    def skip_if(self, ctx: JobContext) -> bool:
        return not ctx.report

    async def run(self, ctx: JobContext) -> None:
        missing = [k for k in ("session", "rules") if ctx.data.get(k) is None]
        if missing:
            raise StationError("missing_input", f"ctx.data has no {', '.join(missing)}")
        try:
            reps = build_rep_checks(
                ctx.data["session"],
                ctx.data["rules"],
                ctx.data.get("judge_results"),
                questions=ctx.data.get("questions"),
            )
        except GCError as e:
            raise StationError("bad_input", str(e)) from e
        ctx.report["reps"] = reps


station = RepChecksStation()
