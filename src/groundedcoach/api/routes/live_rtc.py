"""WebRTC 信令（ROY-640 D7b2）。路徑照 C1f（ROY-623）草稿；合約定案後以合約為準。

GET  /api/live/rtc/ice    → 200 {"iceServers": [...], "expires_at"}（C1f IceServers；只有 STUN 時
                          expires_at 是 null）。要示範碼（gc_auth＝code）。
POST /api/live/rtc/offer  body {"live_id", "type": "offer", "sdp", "rotate": 0|90|180|270|null}
                          （C1f RtcOffer；rotate 是順時針轉幾度才正，null 或沒給＝不用轉）
                          → 200 {"type": "answer", "sdp"}。靠 live_id 本身驗證（gc_auth＝live_id）。

不做 trickle：手機等候選位址收集完再送整份提案，回覆也是整份。影像接上 `gc-events` 資料通道
之後的事見 `stream/transports/webrtc.py`。錯誤照合約代碼表（contracts/src/errors.ts，C1f 第 7 節）：
  400 bad_request  body 不對，或提案不能用（解不開、沒有影像、沒有 a=candidate）
  404 not_found    live_id 不存在、過期或那一場已結束
  500 internal     這台用不了 WebRTC（沒裝 aiortc、GC_STUN_URLS 寫錯）；原因寫在 message 和伺服器紀錄
"""

from __future__ import annotations

import re

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.routes.live import get_hub
from groundedcoach.stream.hub import LiveError
from groundedcoach.stream.ice_providers import ice_response
from groundedcoach.stream.transports import webrtc

ICE_PATH = "/api/live/rtc/ice"
OFFER_PATH = "/api/live/rtc/offer"
MAX_SDP_CHARS = 20_000  # C1f MAX_SDP_LEN；瀏覽器的整份提案通常幾 KB
OFFER_KEYS = {"live_id", "type", "sdp", "rotate"}  # C1f RtcOffer 是 strictObject
LIVE_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")  # C1f LiveId


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _transport(request: Request):
    t = get_hub(request.app).transports.get(webrtc.NAME)
    return t if isinstance(t, webrtc.WebRTCTransport) and t.error is None else None


async def get_ice(request: Request) -> JSONResponse:
    t = _transport(request)
    if t is None:
        return _error(
            500, "internal", "webrtc is unavailable: transport not loaded or misconfigured"
        )
    return JSONResponse(ice_response(await t.ice_servers()))


async def post_offer(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return _error(400, "bad_request", "body must be JSON")
    if not isinstance(body, dict):
        return _error(400, "bad_request", "body must be a JSON object")
    if not set(body) <= OFFER_KEYS:
        return _error(400, "bad_request", "body accepts only live_id, type, sdp and rotate")
    live_id, sdp, type_ = body.get("live_id"), body.get("sdp"), body.get("type")
    rotate = body.get("rotate")
    rotate = 0 if rotate is None else rotate  # null 或沒給＝不用轉
    if not isinstance(live_id, str) or not LIVE_ID_RE.fullmatch(live_id):
        return _error(400, "bad_request", "live_id must be 16-64 of A-Z a-z 0-9 _ -")
    hub = get_hub(request.app)
    session = hub.get(live_id)
    if session is None:
        return _error(404, "not_found", "live session not found")
    if session.state == "closed":
        return _error(404, "not_found", f"live session has ended ({session.close_reason})")
    if not isinstance(sdp, str) or not sdp or len(sdp) > MAX_SDP_CHARS:
        return _error(400, "bad_request", f"sdp must be a non-empty string up to {MAX_SDP_CHARS}")
    if type_ != "offer":
        return _error(400, "bad_request", "type must be 'offer'")
    if isinstance(rotate, bool) or rotate not in webrtc.ROTATIONS:
        return _error(400, "bad_request", f"rotate must be one of {list(webrtc.ROTATIONS)}")
    t = _transport(request)
    if t is None or not webrtc.available():
        return _error(500, "internal", "webrtc is unavailable on this server")
    try:
        answer, _conn = await t.accept(hub, live_id, sdp, type_, rotate)
    except LiveError as e:  # 送提案的途中那一場剛好結束
        return _error(404, "not_found", str(e))
    except webrtc.OfferError as e:
        return _error(400, "bad_request", str(e))
    except webrtc.WebRTCUnavailable as e:
        return _error(500, "internal", f"webrtc is unavailable: {e}")
    return JSONResponse(answer)


get_ice.gc_auth = "code"  # type: ignore[attr-defined]
post_offer.gc_auth = "live_id"  # type: ignore[attr-defined]

routes = [
    Route(ICE_PATH, get_ice, methods=["GET"]),
    Route(OFFER_PATH, post_offer, methods=["POST"]),
]
