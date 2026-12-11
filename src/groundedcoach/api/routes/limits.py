"""GET /api/limits（合約 C1c 的 Limits；contracts/api.md §2）。

值一律來自 groundedcoach.api.limits.load_limits()，這裡不另寫數字；之後後端擋上傳（D7a1）也讀同一個函式。
環境變數設錯（超過合約範圍、不是數字）→ 500 internal，不回一份不合合約的限制給前端。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.limits import load_limits


async def get_limits(request: Request):
    return JSONResponse(load_limits().to_json())


routes = [Route("/api/limits", get_limits, methods=["GET"])]
