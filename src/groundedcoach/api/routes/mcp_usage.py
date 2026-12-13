"""GET /api/jobs/{job_id}/mcp（ROY-762）：這個工作用到的 MCP 呼叫，依 namespace 分組（合約 McpUsage）。

讀 D1a 的稽核檔 $GC_RUNS_DIR/mcp_audit.jsonl（mcp/middleware/audit.py）；7 個 namespace 全列，
沒用到的是 0。報告頁的「細節」用它畫一張小表。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.mcp.middleware.audit import AUDIT_FILE, job_usage


async def get_mcp_usage(request: Request):
    store, job_id = request.app.state.jobs, request.path_params["job_id"]
    if store.get(job_id) is None:  # id 不合法或不存在都是 404，不合法時不碰檔案
        return error_response(404, "not_found", "job not found")
    rows = await run_in_threadpool(job_usage, store.runs_dir / AUDIT_FILE, job_id)
    return JSONResponse({"job_id": job_id, "namespaces": rows})


routes = [Route("/api/jobs/{job_id}/mcp", get_mcp_usage, methods=["GET"])]
