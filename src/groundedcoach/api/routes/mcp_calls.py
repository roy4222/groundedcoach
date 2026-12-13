"""GET /api/jobs/{job_id}/mcp/calls（ROY-787）：一個工作的完整流程紀錄（合約 McpCalls）。

每次 MCP 呼叫（稽核檔，參數只回鍵名）、決策模型與語言模型的呼叫、查核結果，依時間排好。
組法在 api/agent_log.py。Agent 流程紀錄頁（/agent-log/:jobId）用。要示範碼（預設守門）。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api import agent_log
from groundedcoach.api.app import error_response


async def get_mcp_calls(request: Request):
    store, job_id = request.app.state.jobs, request.path_params["job_id"]
    status = store.get(job_id)
    if status is None:  # id 不合法或不存在都是 404，不合法時不碰檔案
        return error_response(404, "not_found", "job not found")
    return JSONResponse(await run_in_threadpool(agent_log.build, store, job_id, status))


routes = [Route("/api/jobs/{job_id}/mcp/calls", get_mcp_calls, methods=["GET"])]
