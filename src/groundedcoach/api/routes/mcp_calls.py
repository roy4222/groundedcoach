"""GET /api/jobs/{job_id}/mcp/calls（ROY-787）：一個工作的完整流程紀錄（合約 McpCalls）。

每次 MCP 呼叫（稽核檔，參數只回鍵名）、決策模型與語言模型的呼叫、查核結果，依時間排好。
組法在 api/agent_log.py。Agent 流程紀錄頁（/agent-log/:jobId）用。要示範碼（預設守門）。

即時那組（ROY-781）：job_id 是 web-<set_key>（set_key 是 UUID，大小寫都收）時不查 job store，
用稽核檔裡這組的列，加上 judge_calls.jsonl 裡這組的決策模型紀錄（agent_log.build_live，ROY-792）；
稽核裡沒有這組的列也是 404。web- 開頭、後面不是 UUID 的
直接 404，不碰任何檔案（工作的 id 是 job_…，不會是 web- 開頭）。

不屬於任何工作的呼叫（ROY-789）：job_id 是保留字 other 時不查 job store，回稽核檔裡 job_id 是 null 的
最近幾列、最新的在前（agent_log.build_other）。沒有這種列也是 200（calls 空陣列），不是 404。
resource 的 URI 照命名表（settings.contracts_dir）換回模板，不回 URI 裡的識別碼。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api import agent_log
from groundedcoach.api.app import error_response

NO_STORE = {"Cache-Control": "no-store"}


def _not_found():
    return error_response(404, "not_found", "job not found")


async def get_mcp_calls(request: Request):
    store, job_id = request.app.state.jobs, request.path_params["job_id"]
    if job_id == agent_log.OTHER_ID:
        contracts = request.app.state.settings.contracts_dir
        body = await run_in_threadpool(
            agent_log.build_other, store.runs_dir, contracts_dir=contracts
        )
        # 每存一次 Profile 就多一列：不給瀏覽器快取
        return JSONResponse(body, headers=NO_STORE)
    live = agent_log.live_set_id(job_id)
    if live is not None:
        body = await run_in_threadpool(agent_log.build_live, store.runs_dir, live)
        # 即時那組還在做，前端每 2 秒重讀：不給瀏覽器快取
        return _not_found() if body is None else JSONResponse(body, headers=NO_STORE)
    if job_id.startswith("web-"):
        return _not_found()
    status = store.get(job_id)
    if status is None:  # id 不合法或不存在都是 404，不合法時不碰檔案
        return _not_found()
    return JSONResponse(await run_in_threadpool(agent_log.build, store, job_id, status))


routes = [Route("/api/jobs/{job_id}/mcp/calls", get_mcp_calls, methods=["GET"])]
