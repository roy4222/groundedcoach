"""GET /api/sessions/{session_id}/rest（ROY-647 D5a3）：這組之後建議休息幾秒，回合約 C1c 的 RestAdvice。

和 MCP 的 session_rest_advice 走同一個函式（groundedcoach.store.rest.rest_advice_for_session）；
使用者用 session 記的 user_id（沒有就當沒填背景）。倒數計時在前端（D8b3），這裡只給秒數。
端點檔照 D1e 的寫法：模組有 `routes`，app 建立時自動註冊。

錯誤訊息是固定的英文短句，不回顯輸入、不帶內部細節：請求的錯 400、找不到 404，
存的資料或表壞掉是伺服器的錯 500。
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.errors import GCError
from groundedcoach.store.policy import PolicyTableError
from groundedcoach.store.rest import (
    InvalidRequest,
    RestTableError,
    SessionNotFound,
    StoredDataError,
    rest_advice_for_session,
)


def _error(status: int, code: str, message: str) -> JSONResponse:
    """合約的錯誤格式 {error:{code,message}}（同 D1e 的 api.app.error_response），message 一行。"""
    line = " ".join(str(message).split())
    return JSONResponse({"error": {"code": code, "message": line}}, status_code=status)


async def get_rest(request: Request) -> JSONResponse:
    try:
        advice = rest_advice_for_session(request.path_params["session_id"])
    except InvalidRequest:
        return _error(400, "bad_request", "invalid session_id")
    except SessionNotFound:
        return _error(404, "not_found", "session not found")
    except StoredDataError:
        return _error(500, "internal", "stored session is invalid")
    except (RestTableError, PolicyTableError):
        return _error(500, "internal", "rest or policy table is invalid")
    except GCError:  # 其他（例如存的背景讀不出來）也是伺服器的錯
        return _error(500, "internal", "internal error")
    return JSONResponse(advice)


routes = [Route("/api/sessions/{session_id}/rest", get_rest, methods=["GET"])]
