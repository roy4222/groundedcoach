"""上傳大小上限（D7a1）：同時看 Content-Length 與實際收到的位元組數（分塊上傳沒有長度）。

超過就回 413，訊息寫明上限。放在來源檢查（CORS）的內側，前端才讀得到這個錯誤；
在示範碼之前，超大的請求不必先驗碼就擋掉。
"""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from groundedcoach.api.app import error_response
from groundedcoach.api.guard import OriginCheck
from groundedcoach.api.guard_settings import MB, settings_for


class _TooLarge(Exception):
    pass


def describe(limit: int) -> str:
    return f"{limit // MB} MB ({limit} bytes)" if limit % MB == 0 else f"{limit} bytes"


class BodyLimit:
    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def too_large(self, scope: Scope, receive: Receive, send: Send) -> None:
        msg = f"request body too large: the limit is {describe(self.max_bytes)}"
        await error_response(413, "too_large", msg)(scope, receive, send)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                size = int(declared)
            except ValueError:
                await error_response(400, "bad_request", "invalid Content-Length")(
                    scope, receive, send
                )
                return
            if size > self.max_bytes:  # 不讀 body 直接回
                await self.too_large(scope, receive, send)
                return

        seen, tripped, started = 0, False, False

        async def counted_receive() -> Message:
            nonlocal seen, tripped
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    tripped = True
                    raise _TooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if tripped:  # 超過上限之後，端點自己的回應不送，改送 413
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, guarded_send)
        except Exception:
            if not tripped:
                raise
        if tripped and not started:
            await self.too_large(scope, receive, send)


def install(app) -> None:
    """插在 OriginCheck 的內側（guard.install 先裝）；沒有 OriginCheck 就放最外層。"""
    limit = settings_for(app).upload_max_bytes
    idx = next((i for i, m in enumerate(app.user_middleware) if m.cls is OriginCheck), None)
    if idx is None:
        app.add_middleware(BodyLimit, max_bytes=limit)
        return
    if app.middleware_stack is not None:
        raise RuntimeError("Cannot add middleware after an application has started")
    app.user_middleware.insert(idx + 1, Middleware(BodyLimit, max_bytes=limit))
