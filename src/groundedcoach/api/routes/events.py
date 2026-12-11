"""GET /api/jobs/{job_id}/events?after=<seq>：回 seq 大於 after 的事件陣列（讀 run log 檔）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response


async def list_events(request: Request):
    raw = request.query_params.get("after", "0")
    try:
        after = int(raw)
    except ValueError:
        after = -1
    if after < 0:
        return error_response(400, "bad_request", "after must be a non-negative integer")
    events = request.app.state.jobs.events(request.path_params["job_id"], after)
    if events is None:
        return error_response(404, "not_found", "job not found")
    return JSONResponse(events)


routes = [Route("/api/jobs/{job_id}/events", list_events, methods=["GET"])]
