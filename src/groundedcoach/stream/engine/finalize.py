"""一組存好之後，交給固定流程產報告（D14a）。

做法：開一個一般的分析工作（D1e 的 JobStore＋runner），`options.start_from_session` 指到剛存好的
session，所以上傳檢查與骨架站會跳過（D1f），其他站照跑、各站自己經 MCP 呼叫。報告由 D1e 收尾時
交給 D5a 的存檔層，之後用 `GET /api/sessions/<session_id>/report` 取得到。

流程裝不起來（D1e 不在）⇒ ReportUnavailable：session 已經存好，引擎照樣送 set_end，只記 log
（C1f 沒有對應的事件或錯誤代碼），報告改由前端呼叫一般的產報告端點觸發（票面的退路）。
"""

from __future__ import annotations

import asyncio
import importlib
from dataclasses import dataclass
from typing import Protocol

from groundedcoach.errors import GCError


class ReportUnavailable(GCError):
    """固定流程裝不起來（模組不在）；session 已存，報告要另外觸發。"""


@dataclass(frozen=True)
class ReportOutcome:
    session_id: str
    job_id: str | None
    ok: bool
    error: dict | None = None  # 合約的 {code, message}；ok 時是 None


class ReportMaker(Protocol):
    async def __call__(
        self, *, session_id: str, user_id: str | None, exercise: str, lang: str
    ) -> ReportOutcome: ...


async def pipeline_report(
    *, session_id: str, user_id: str | None, exercise: str, lang: str
) -> ReportOutcome:
    """照上傳的同一條路跑一個工作，只是從既有 session 開始。"""
    try:
        # 用 import_module：groundedcoach.api 在 D1e 合併前只有 routes/（沒有 __init__），
        # ruff 對這兩行 import 的排序會跟著它在不在而變
        jobs = importlib.import_module("groundedcoach.api.jobs")
        api_settings = importlib.import_module("groundedcoach.api.settings")
    except ImportError as e:
        raise ReportUnavailable(f"report pipeline is not installed: {e}") from e

    def prepare():  # 讀設定、建 job 檔：在工作執行緒做，不卡住計次的事件迴圈
        settings = api_settings.load_api_settings()
        store = jobs.JobStore(settings.runs_dir)
        req = jobs.JobRequest(
            job_id=jobs.new_job_id(),
            session_id=session_id,
            user_id=user_id or "",
            exercise=exercise,
            lang=lang,
            video_ref="",  # 即時模式沒有影片檔
            created_at=jobs.now_iso(),
            options={"start_from_session": session_id},
        )
        store.create(req)
        return req, store, jobs.make_runner(settings)

    req, store, runner = await asyncio.to_thread(prepare)
    status = await jobs.execute(req, store, runner)
    ok = status.get("state") == "done"
    return ReportOutcome(session_id, req.job_id, ok, None if ok else status.get("error"))
