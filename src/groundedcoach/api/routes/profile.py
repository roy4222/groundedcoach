"""GET｜PUT /api/users/{user_id}/profile（合約 C1c 的 UserProfile；ROY-675 D5a 步驟 2）。

和 MCP 的 profile_get、profile_save 走同一個函式（groundedcoach.store.profiles）。
PUT 是整份換掉：user_id 以網址為準、updated_at 由後端填、is_default 改 false。
錯誤：user_id 格式不對、內容不合合約 → 400 {error:{code:"bad_request", message}}，
message 指出是哪個欄位；沒填過背景的使用者 GET 回預設（is_default true），不是 404。
"""

from __future__ import annotations

import json

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.errors import GCError
from groundedcoach.store.profiles import InvalidProfile, ProfileStore
from groundedcoach.store.sessions import check_user_id


def _user_id(request: Request) -> str:
    return check_user_id(request.path_params["user_id"])


async def get_profile(request: Request):
    try:
        user_id = _user_id(request)
    except GCError as e:
        return error_response(400, "bad_request", str(e))
    return JSONResponse(await run_in_threadpool(ProfileStore().get, user_id))


async def put_profile(request: Request):
    try:
        user_id = _user_id(request)
    except GCError as e:
        return error_response(400, "bad_request", str(e))
    try:
        body = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError):
        return error_response(400, "bad_request", "body must be a JSON object")
    try:
        saved = await run_in_threadpool(ProfileStore().save, user_id, body)
    except InvalidProfile as e:
        return error_response(400, "bad_request", str(e))
    return JSONResponse(saved)


routes = [
    Route("/api/users/{user_id}/profile", get_profile, methods=["GET"]),
    Route("/api/users/{user_id}/profile", put_profile, methods=["PUT"]),
]
