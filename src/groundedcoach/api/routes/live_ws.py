"""WebSocket 傳 JPEG 的端點（ROY-649 D7b3）：WS /api/live/ws?live_id=<id>。

瀏覽器的 WebSocket 帶不了標頭，所以守門（D7a1）標成 gc_auth="live_id"：由傳輸自己認
live_id，沒帶、不存在或已結束就關閉碼 4404。訊息格式與關閉碼見 stream/transports/ws_jpeg.py。
總機和 live.py 的 HTTP 端點是同一個（`get_hub(app)`），傳輸用總機載入的那一份。
"""

from __future__ import annotations

from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocket

from groundedcoach.api.routes.live import get_hub
from groundedcoach.stream.transports.ws_jpeg import CLOSE_INTERNAL, NAME, WsJpegTransport


async def live_ws(websocket: WebSocket) -> None:
    hub = get_hub(websocket.app)
    transport = hub.transports.get(NAME)
    if not isinstance(transport, WsJpegTransport):
        await websocket.accept()
        await websocket.close(CLOSE_INTERNAL, "ws transport not loaded")
        return
    await transport.serve(websocket, hub)


live_ws.gc_auth = "live_id"  # type: ignore[attr-defined]

routes = [WebSocketRoute("/api/live/ws", live_ws)]
