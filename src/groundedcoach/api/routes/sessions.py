"""GET /api/sessions/{session_id}（合約 Session）、GET /api/sessions/{session_id}/report（合約 Report）。"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response


async def get_session(request: Request):
    session = request.app.state.jobs.session(request.path_params["session_id"])
    if session is None:
        return error_response(404, "not_found", "session not found")
    return JSONResponse(session)


async def get_report(request: Request):
    report = request.app.state.jobs.report(request.path_params["session_id"])
    if report is None:
        return error_response(404, "not_found", "report not found")
    return JSONResponse(report)


routes = [
    Route("/api/sessions/{session_id}", get_session, methods=["GET"]),
    Route("/api/sessions/{session_id}/report", get_report, methods=["GET"]),
]
