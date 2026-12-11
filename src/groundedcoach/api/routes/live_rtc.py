"""WebRTC 信令（ROY-640 D7b2）。路徑照 C1f（ROY-623）草稿；合約定案後以合約為準。

GET  /api/live/rtc/ice    → 200 {"iceServers": [...]}。要示範碼（gc_auth＝code）。
POST /api/live/rtc/offer  body {"live_id", "sdp", "type": "offer", "rotate"?: 0|90|180|270}
                          → 200 {"sdp", "type": "answer"}。靠 live_id 本身驗證（gc_auth＝live_id）。

不做 trickle：手機等候選位址收集完再送整份提案，回覆也是整份。影像接上 `gc-events` 資料通道
之後的事見 `stream/transports/webrtc.py`。錯誤格式照合約 {error:{code,message}}：
  400 bad_request／bad_offer  404 not_found（live_id 不存在）  410 live_closed（那一場已結束）
  503 webrtc_unavailable（這台沒裝 aiortc，或總機沒有 webrtc 傳輸）
"""

from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.routes.live import get_hub
from groundedcoach.stream.hub import LiveError
from groundedcoach.stream.transports import webrtc

ICE_PATH = "/api/live/rtc/ice"
OFFER_PATH = "/api/live/rtc/offer"
MAX_SDP_CHARS = 64 * 1024  # 瀏覽器的整份提案通常幾 KB


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _transport(request: Request):
    t = get_hub(request.app).transports.get(webrtc.NAME)
    return t if isinstance(t, webrtc.WebRTCTransport) and t.error is None else None


async def get_ice(request: Request) -> JSONResponse:
    t = _transport(request)
    if t is None:
        return _error(503, "webrtc_unavailable", "webrtc transport is not loaded or misconfigured")
    return JSONResponse({"iceServers": await t.ice_servers()})


async def post_offer(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return _error(400, "bad_request", "body must be JSON")
    if not isinstance(body, dict):
        return _error(400, "bad_request", "body must be a JSON object")
    live_id, sdp, type_ = body.get("live_id"), body.get("sdp"), body.get("type")
    rotate = body.get("rotate", 0)
    if not isinstance(live_id, str) or not live_id:
        return _error(400, "bad_request", "live_id is required")
    hub = get_hub(request.app)
    session = hub.get(live_id)
    if session is None:
        return _error(404, "not_found", "live session not found")
    if session.state == "closed":
        return _error(410, "live_closed", f"live session is closed ({session.close_reason})")
    if not isinstance(sdp, str) or not sdp or len(sdp) > MAX_SDP_CHARS:
        return _error(400, "bad_request", f"sdp must be a non-empty string up to {MAX_SDP_CHARS}")
    if type_ != "offer":
        return _error(400, "bad_request", "type must be 'offer'")
    if isinstance(rotate, bool) or rotate not in webrtc.ROTATIONS:
        return _error(400, "bad_request", f"rotate must be one of {list(webrtc.ROTATIONS)}")
    t = _transport(request)
    if t is None or not webrtc.available():
        return _error(503, "webrtc_unavailable", "WebRTC is not available on this server")
    try:
        answer, _conn = await t.accept(hub, live_id, sdp, type_, rotate)
    except LiveError as e:  # 送提案的途中那一場剛好結束
        status = 404 if e.code == "live_not_found" else 410
        return _error(status, "not_found" if status == 404 else "live_closed", str(e))
    except webrtc.OfferError as e:
        return _error(400, "bad_offer", str(e))
    except webrtc.WebRTCUnavailable as e:
        return _error(503, "webrtc_unavailable", str(e))
    return JSONResponse(answer)


get_ice.gc_auth = "code"  # type: ignore[attr-defined]
post_offer.gc_auth = "live_id"  # type: ignore[attr-defined]

routes = [
    Route(ICE_PATH, get_ice, methods=["GET"]),
    Route(OFFER_PATH, post_offer, methods=["POST"]),
]
