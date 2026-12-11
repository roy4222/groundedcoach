"""GET /api/users/{user_id}/weekly?weeks=N（合約 C1c 的 WeeklyStats；ROY-667 D5b1）。

和 MCP 的 session_weekly_stats 走同一個函式（groundedcoach.store.weekly）。
weeks 選填（1–52，不給是 4）；週舊到新，沒練的週也列。沒有資料的使用者回 weeks: []、200。
錯誤：user_id 格式不對、weeks 不是 1–52 的整數（例 0、999、abc）→ 400 bad_request。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.errors import GCError

# 存檔層在函式裡才 import：理由見 history.py。


def parse_weeks(raw: str | None) -> int:
    from groundedcoach.store.weekly import MAX_WEEKS, check_weeks

    if raw is None:
        return check_weeks(None)
    # 只收 ASCII 數字：int() 還會吃空白、+、底線（1_0）和全形數字
    if not (raw.isascii() and raw.isdigit()):
        raise GCError(f"weeks must be an integer from 1 to {MAX_WEEKS}, got {raw!r}")
    return check_weeks(int(raw))


async def weekly(request: Request):
    from groundedcoach.store.sessions import check_user_id
    from groundedcoach.store.weekly import session_weekly_stats

    try:
        user_id = check_user_id(request.path_params["user_id"])
        weeks = parse_weeks(request.query_params.get("weeks"))
    except GCError as e:
        return error_response(400, "bad_request", str(e))
    return JSONResponse(await run_in_threadpool(session_weekly_stats, user_id, weeks))


routes = [Route("/api/users/{user_id}/weekly", weekly, methods=["GET"])]
