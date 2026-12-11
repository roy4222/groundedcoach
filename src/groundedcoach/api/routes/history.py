"""GET /api/users/{user_id}/sessions（合約 C1c 的 History；ROY-667 D5b1）。

和 MCP 的 session_list 走同一個函式（groundedcoach.store.sessions.SessionStore.list_sessions）。
新到舊；?limit=1–200 選填，不給用儲存層的預設。沒有資料的使用者回 sessions: []、200，不是 404。
錯誤：user_id 格式不對、limit 不是 1–200 的整數 → 400 {error:{code:"bad_request", message}}。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.errors import GCError

# 存檔層在函式裡才 import：D5a 合併前，API 測試會把 groundedcoach.store 換成只有報告的假模組，
# 放在檔頭會讓整個端點收集失敗、API 起不來。


def parse_limit(raw: str | None) -> int | None:
    from groundedcoach.store.sessions import MAX_LIST_LIMIT

    if raw is None:
        return None
    # 只收 ASCII 數字：int() 還會吃空白、+、底線（1_0）和全形數字
    limit = int(raw) if raw.isascii() and raw.isdigit() else 0
    if not 1 <= limit <= MAX_LIST_LIMIT:
        raise GCError(f"limit must be an integer from 1 to {MAX_LIST_LIMIT}, got {raw!r}")
    return limit


async def list_sessions(request: Request):
    from groundedcoach.store.sessions import SessionStore, check_user_id

    try:
        user_id = check_user_id(request.path_params["user_id"])
        limit = parse_limit(request.query_params.get("limit"))
    except GCError as e:
        return error_response(400, "bad_request", str(e))
    listed = await run_in_threadpool(SessionStore().list_sessions, user_id, limit)
    return JSONResponse({"user_id": user_id, "sessions": listed["sessions"]})


routes = [Route("/api/users/{user_id}/sessions", list_sessions, methods=["GET"])]
