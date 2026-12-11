"""GET /api/sessions/{session_id}/series（合約 Series，ROY-662）：回分析時寫的逐幀序列檔。

序列檔在 `<runs_dir>/sessions/<session_id>.series.json`（analysis.series.SeriesObserver 寫的）。
session_id 不合規則（含 `.`、`/` 等）直接 404，不碰檔案系統；檔案不存在也是 404。
檔案寫入時已是合約格式，這裡原樣回傳，不重新解析。
"""

from __future__ import annotations

import re
from pathlib import Path

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from groundedcoach.analysis.series import series_path
from groundedcoach.api.app import error_response

SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")  # 同 api.jobs.ID_RE：當檔名用，不能有 / 或 .


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


async def get_series(request: Request):
    session_id = request.path_params["session_id"]
    if not SESSION_ID_RE.fullmatch(session_id):
        return error_response(404, "not_found", "series not found")
    body = _read(series_path(request.app.state.settings.runs_dir, session_id))
    if body is None:
        return error_response(404, "not_found", "series not found")
    return Response(body, media_type="application/json")


routes = [Route("/api/sessions/{session_id}/series", get_series, methods=["GET"])]
