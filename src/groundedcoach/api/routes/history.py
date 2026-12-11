"""GET /api/users/{user_id}/sessions（合約 C1c 的 History；訓練紀錄頁用）。

和 MCP 的 session_list 走同一個函式（groundedcoach.store.sessions.SessionStore.list_sessions）：
存過報告的組，新到舊。?limit=1–200 選填；不給就回上限 200 筆：合約沒有分頁，紀錄頁不帶 limit、
照日期加總組數，只回 20 筆會讓較舊的組不見、那天的組數算錯。MCP session_list 的預設 20 不變。
沒有資料的使用者回 sessions: []、200，不是 404。
錯誤：user_id 格式不對、limit 不是 1–200 的整數 → 400 {error:{code:"bad_request", message}}。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.errors import GCError
from groundedcoach.store.sessions import MAX_LIST_LIMIT, SessionStore, check_user_id, short_repr


def parse_limit(raw: str | None) -> int:
    if raw is None:
        return MAX_LIST_LIMIT
    # 只收 ASCII 數字：int() 還會吃空白、+、底線（1_0）和全形數字。
    # 先擋長度：超過 4300 位數的字串 int() 會丟 ValueError（變成 500）
    limit = int(raw) if raw.isascii() and raw.isdigit() and len(raw) <= 3 else 0
    if not 1 <= limit <= MAX_LIST_LIMIT:
        raise GCError(f"limit must be an integer from 1 to {MAX_LIST_LIMIT}, got {short_repr(raw)}")
    return limit


async def list_sessions(request: Request):
    try:
        user_id = check_user_id(request.path_params["user_id"])
        limit = parse_limit(request.query_params.get("limit"))
    except GCError as e:
        return error_response(400, "bad_request", str(e))
    return JSONResponse(await run_in_threadpool(SessionStore().list_sessions, user_id, limit))


routes = [Route("/api/users/{user_id}/sessions", list_sessions, methods=["GET"])]
