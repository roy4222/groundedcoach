"""GET /api/limits（C1c 的 Limits）：max_bytes、max_duration_sec、accepted_types。

前端上傳前先擋；後端照樣再擋（大小由 D7a1 回 413，秒數由 05_ingest 站回 video_too_long）。
數字和兩邊用的是同一組環境變數（GC_UPLOAD_MAX_BYTES、GC_UPLOAD_MAX_SEC），每次請求重讀。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.ingest.settings import IngestSettingsError, load_ingest_settings


async def limits(request: Request):
    try:
        settings = load_ingest_settings()
    except IngestSettingsError as e:
        return error_response(500, "internal", str(e))
    return JSONResponse(settings.limits())


routes = [Route("/api/limits", limits, methods=["GET"])]
