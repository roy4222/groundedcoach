"""即時場次（ROY-619 D7b1）。

POST   /api/live/sessions            body {"exercise", "user_id", "lang"?} → 201 與場次狀態（含 live_id）
GET    /api/live/sessions/{live_id}  狀態、這一組幾下、stats（收到幀數、丟幀數、每秒幀數）
DELETE /api/live/sessions/{live_id}  結束這一場（closed，原因 stopped），回結束後的狀態

格式照 C1f（ROY-623）的 LiveSessionCreate、LiveSession。live_id 不存在、過期或那一場已結束都回 404。
lang（選填）＝手機的介面語言，值和上傳的 lang 一樣只收 en｜zh；引擎產報告用它，沒帶用後端預設 GC_LANG
（PM 第 3 輪：沒帶時中文介面拿到英文報告）。

守門（D7a1）讀端點函式的 `gc_auth`：建立要示範碼（code）；之後的端點靠 live_id 本身驗證
（live_id，瀏覽器的 WebSocket 帶不了標頭）。一次一場：再建立一場，舊的那一場收到 closed（superseded）。
總機放在 app.state.live_hub，第一次用到才建；傳輸的端點檔也用 `get_hub(app)` 拿同一個。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.settings import LANGS
from groundedcoach.config import load_settings
from groundedcoach.counting.rules import list_exercises
from groundedcoach.errors import GCError
from groundedcoach.stream.hub import LiveHub

USER_ID_RE = re.compile(r"^[a-z0-9_-]{3,64}$")  # C1c 的 UserProfile.user_id


def get_hub(app: Starlette) -> LiveHub:
    hub = getattr(app.state, "live_hub", None)
    if hub is None:
        hub = app.state.live_hub = LiveHub(task_set=getattr(app.state, "tasks", None))
    return hub


def _error(status: int, code: str, message: str) -> JSONResponse:
    """合約 C1c 的錯誤格式 {error:{code,message}}。"""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _exercises_dir(app: Starlette) -> Path:
    api_settings = getattr(app.state, "settings", None)  # D1e 的 ApiSettings
    return getattr(api_settings, "exercises_dir", None) or load_settings().exercises_dir


async def create_session(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return _error(400, "bad_request", "body must be JSON")
    if not isinstance(body, dict):
        return _error(400, "bad_request", "body must be a JSON object")
    if set(body) - {"exercise", "user_id", "lang"}:
        return _error(400, "bad_request", "body accepts only exercise, user_id and lang")
    exercise, user_id, lang = body.get("exercise"), body.get("user_id"), body.get("lang")
    allowed = list_exercises(_exercises_dir(request.app))
    if exercise not in allowed:
        return _error(400, "bad_request", f"exercise must be one of: {', '.join(allowed)}")
    if not isinstance(user_id, str) or not USER_ID_RE.fullmatch(user_id):
        return _error(400, "bad_request", "user_id must match ^[a-z0-9_-]{3,64}$")
    if "lang" in body and lang not in LANGS:  # 選填；帶了就要是 en｜zh（null、空字串都不收）
        return _error(400, "bad_request", f"lang must be one of: {', '.join(LANGS)}")
    try:
        session = await get_hub(request.app).create(exercise, user_id, lang=lang)
    except GCError as e:  # 引擎或傳輸設定壞了：不動現在那一場
        return _misconfigured(e)
    return JSONResponse(session.public(), status_code=201)


def _misconfigured(e: GCError) -> JSONResponse:
    print(f"[live] {e}", file=sys.stderr)
    return _error(500, "internal", "live mode is misconfigured; see server log")


async def get_session(request: Request) -> JSONResponse:
    try:
        session = get_hub(request.app).get(request.path_params["live_id"])
    except GCError as e:
        return _misconfigured(e)
    if session is None or session.state == "closed":
        return _error(404, "not_found", "live session not found")
    return JSONResponse(session.public())


async def delete_session(request: Request) -> JSONResponse:
    try:
        hub = get_hub(request.app)
    except GCError as e:
        return _misconfigured(e)
    session = hub.get(request.path_params["live_id"])
    if session is None or session.state == "closed":
        return _error(404, "not_found", "live session not found")
    await hub.close(session.live_id, "stopped")
    return JSONResponse(session.public())


create_session.gc_auth = "code"  # type: ignore[attr-defined]
get_session.gc_auth = "live_id"  # type: ignore[attr-defined]
delete_session.gc_auth = "live_id"  # type: ignore[attr-defined]

routes = [
    Route("/api/live/sessions", create_session, methods=["POST"]),
    Route("/api/live/sessions/{live_id}", get_session, methods=["GET"]),
    Route("/api/live/sessions/{live_id}", delete_session, methods=["DELETE"]),
]
