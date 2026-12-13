"""GET｜PUT /api/users/{user_id}/profile（合約 C1c 的 UserProfile；ROY-675 D5a 步驟 2）。

和 MCP 的 profile_get、profile_save 走同一個函式（groundedcoach.store.profiles）。
PUT 是整份換掉：user_id 以網址為準、updated_at 由後端填、is_default 改 false。
錯誤：user_id 格式不對、內容不合合約 → 400 {error:{code:"bad_request", message}}，
message 指出是哪個欄位；沒填過背景的使用者 GET 回預設（is_default true），不是 404。

PUT 存檔經 MCP（ROY-788）：`Client(main_server())` 呼叫 profile_save，稽核（runs/mcp_audit.jsonl）
多一列，工具 meta 是 audit=redact_args，args 只記參數鍵名；不屬於任何工作，job_id 是 null。
內容先在這裡用同一個 prepare_profile 驗過，不合格照原本回 400（訊息逐字相同），不送 MCP；
NaN 這類值經 JSON 傳不過去，在送出前驗才擋得到同一句。MCP 存檔失敗回 500 internal，細節只進後端紀錄。
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.errors import GCError
from groundedcoach.store.profiles import InvalidProfile, ProfileStore, prepare_profile
from groundedcoach.store.sessions import check_user_id

SAVE_TOOL = "profile_save"
MCP_TIMEOUT_S = 10.0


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
        await run_in_threadpool(prepare_profile, user_id, body)  # 只驗，不寫
    except InvalidProfile as e:
        return error_response(400, "bad_request", str(e))
    saved = await _save_via_mcp(user_id, body)
    if saved is None:
        return error_response(500, "internal", "profile could not be saved; see server log")
    return JSONResponse(saved)


async def _save_via_mcp(user_id: str, profile: dict) -> dict | None:
    """經主 MCP server 的 profile_save 存；失敗（工具錯誤、逾時、回的不是物件）回 None。"""
    from fastmcp import Client

    from groundedcoach.agents.runner import main_server, tool_data

    server = await asyncio.to_thread(main_server)  # 第一次會建主 server，不卡事件迴圈
    try:
        async with Client(server) as client:
            res = await client.call_tool(
                SAVE_TOOL,
                {"user_id": user_id, "profile": profile},
                meta={"job_id": None},  # 存背景不屬於任何工作
                timeout=MCP_TIMEOUT_S,
                raise_on_error=False,
            )
    except Exception as e:  # noqa: BLE001 — 逾時、斷線：回 500，訊息不帶內容
        print(f"[profile] {SAVE_TOOL}: {type(e).__name__}: {e}", file=sys.stderr)
        return None
    if res.is_error:
        print(f"[profile] {SAVE_TOOL} failed: {_text(res)}", file=sys.stderr)
        return None
    saved = tool_data(res)
    return saved if isinstance(saved, dict) else None


def _text(res: Any) -> str:
    for item in getattr(res, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return " ".join(text.split())[:300]
    return "(no message)"


routes = [
    Route("/api/users/{user_id}/profile", get_profile, methods=["GET"]),
    Route("/api/users/{user_id}/profile", put_profile, methods=["PUT"]),
]
