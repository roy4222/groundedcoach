"""守門（D7a1）：存取紀錄、轉送請求只放行 /api/、來源檢查、示範碼、限流。

處理順序（外 → 內）：
  AccessLog → ExternalOnly → OriginCheck（CORS，含預檢）→ upload_guard.BodyLimit → ApiGate → 路由
BodyLimit 在 upload_guard.py，由它自己插進 OriginCheck 的內側（413 也要帶 CORS 標頭）。

端點標記：端點函式的屬性 gc_auth＝"code"（預設，要示範碼）｜"none"（公開）｜"live_id"
（端點自己驗即時場次代號；給帶不了標頭的 WebSocket 與即時信令用）｜"signed"（示範碼或
時效簽名網址二選一；給帶不了標頭的 <video>，簽名見 media_urls.py，D8b1）。
啟動時掃路由表檢查值，每個請求照比對到的路由決定；之後的票只在自己的端點上設屬性，不改這裡。
示範碼與限流只管 /api/ 底下；/api/ 以外（例如 /mcp）只給本機用，轉送進來的一律 404。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable
from pathlib import Path

from starlette.middleware.cors import CORSMiddleware
from starlette.responses import PlainTextResponse, Response
from starlette.routing import BaseRoute, Match
from starlette.types import ASGIApp, Receive, Scope, Send

from groundedcoach.api.app import error_response
from groundedcoach.api.guard_settings import GuardSettings, key_id, settings_for
from groundedcoach.api.jobs import now_iso
from groundedcoach.api.media_urls import EXPIRED, MISSING, OK, signer_for
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked

AUTH_MODES = ("code", "none", "live_id", "signed")
DEFAULT_AUTH = {"/api/health": "none"}  # D1e 的健康檢查沒標 gc_auth；端點自己標了就以端點為準
UPLOAD_PATHS = frozenset({"/api/jobs"})  # 算「上傳」次數的端點（POST）
WRONG_CODES_PER_MIN = 10  # 同一來源一分鐘內送錯碼的上限，超過連對的碼也先擋（防猜碼）
# 經 Cloudflare Tunnel 或其他代理進來的請求會帶其中之一；本機直接連不會帶
FORWARD_HEADERS = frozenset(
    {b"cf-connecting-ip", b"x-forwarded-for", b"forwarded", b"x-real-ip", b"true-client-ip"}
)
ACCESS_SCOPE_KEY = "gc.access"  # AccessLog 放在 scope 的紀錄草稿；ApiGate 填 key_id


def is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def header(scope: Scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or ():
        if k == name:
            return v.decode("latin-1")
    return None


def client_key(scope: Scope) -> str:
    """限流的來源：Cloudflare 帶的訪客位址優先（經 Tunnel 進來的連線位址都是本機）。"""
    ip = (header(scope, b"cf-connecting-ip") or "").strip()
    if ip:
        return ip
    client = scope.get("client")
    return client[0] if client else "unknown"


async def reject(
    scope: Scope,
    receive: Receive,
    send: Send,
    status: int,
    code: str,
    message: str,
    headers: dict[str, str] | None = None,
) -> None:
    """HTTP 回合約的錯誤格式；WebSocket 在接受前關閉（伺服器回 403）。"""
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008, "reason": code})
        return
    await error_response(status, code, message, headers)(scope, receive, send)


class SlidingWindow:
    """每個來源在 window 秒內最多 limit 次。存在記憶體，重啟歸零（只有一台主機）。"""

    MAX_KEYS = 10_000  # 來源太多時順手清掉過期的，避免記憶體一直長

    def __init__(
        self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic
    ):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}

    def _live(self, key: str) -> deque[float] | None:
        q = self._hits.get(key)
        if q is None:
            return None
        cutoff = self.clock() - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            del self._hits[key]
            return None
        return q

    def retry_after(self, key: str) -> int:
        """0＝還沒到上限；否則要等幾秒（至少 1）。"""
        q = self._live(key)
        if q is None or len(q) < self.limit:
            return 0
        return max(1, math.ceil(q[0] + self.window - self.clock()))

    def record(self, key: str) -> None:
        if len(self._hits) >= self.MAX_KEYS:
            for k in list(self._hits):
                self._live(k)
        self._hits.setdefault(key, deque()).append(self.clock())

    def hit(self, key: str) -> int:
        wait = self.retry_after(key)
        if not wait:
            self.record(key)
        return wait


def _marker(route: BaseRoute) -> str | None:
    target = getattr(route, "endpoint", None) or getattr(route, "app", None)
    return getattr(target, "gc_auth", None)


def check_markers(routes: Iterable[BaseRoute]) -> None:
    """gc_auth 打錯字就拒絕啟動（不要默默當成要碼或公開）。"""
    for route in routes:
        mode = _marker(route)
        if mode is not None and mode not in AUTH_MODES:
            path = getattr(route, "path", "?")
            raise GCError(f"{path}: gc_auth must be one of {', '.join(AUTH_MODES)}, got {mode!r}")


def auth_mode(routes: Iterable[BaseRoute], scope: Scope) -> str:
    """照路由比對（和 Starlette 的 router 同一套）找端點的 gc_auth；比對不到的一律要碼。"""
    found = None
    for route in routes:
        match, _ = route.matches(scope)
        if match is Match.FULL:
            found = route
            break
        if match is Match.PARTIAL and found is None:
            found = route
    if found is None:
        return "code"
    mode = _marker(found) or DEFAULT_AUTH.get(getattr(found, "path", ""), "code")
    return mode if mode in AUTH_MODES else "code"


class AccessLog:
    """每次呼叫寫一列 runs/api_access.jsonl：ts、method、path、status、ms、key_id。

    在回應最後一段送出之前寫好，客戶端收到回應時紀錄已經在檔案裡。不記查詢字串、標頭、
    來源位址，也不記示範碼（只有 key_id）。寫檔失敗只印警告，不讓請求失敗。
    """

    def __init__(self, app: ASGIApp, path: Path):
        self.app, self.path = app, Path(path)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        rec = {"ts": now_iso(), "t0": time.monotonic(), "status": None, "key_id": None}
        scope[ACCESS_SCOPE_KEY] = rec

        async def logged_send(message) -> None:
            kind = message["type"]
            if kind == "http.response.start":
                rec["status"] = message["status"]
            elif kind == "websocket.accept":
                rec["status"] = 101
            elif kind == "websocket.close" and rec["status"] is None:
                rec["status"] = 403  # 接受前就關＝握手被拒
            elif kind == "http.response.body" and not message.get("more_body", False):
                self._write(scope, rec)
            await send(message)

        try:
            await self.app(scope, receive, logged_send)
        except BaseException:
            if rec["status"] is None:
                rec["status"] = 500
            raise
        finally:
            self._write(scope, rec)

    def _write(self, scope: Scope, rec: dict) -> None:
        if rec.get("written"):
            return
        rec["written"] = True
        line = {
            "ts": rec["ts"],
            "method": scope.get("method", "WS") if scope["type"] == "http" else "WS",
            "path": scope["path"][:512],
            "status": rec["status"] if rec["status"] is not None else 500,
            "ms": round((time.monotonic() - rec["t0"]) * 1000),
            "key_id": rec["key_id"],
        }
        try:
            append_locked(self.path, json.dumps(line, ensure_ascii=False) + "\n")
        except (OSError, GCError) as e:
            print(f"[api] WARNING: access log not written: {e}", file=sys.stderr)


class ExternalOnly:
    """帶了轉送標頭（從 Tunnel／代理進來）的請求只放行 /api/；/mcp 和其他路徑一律 404。"""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] in ("http", "websocket")
            and not is_api_path(scope["path"])
            and any(k in FORWARD_HEADERS for k, _ in scope.get("headers") or ())
        ):
            await reject(scope, receive, send, 404, "not_found", "not found")
            return
        await self.app(scope, receive, send)


class OriginCheck(CORSMiddleware):
    """Starlette 內建的 CORS，只多一條：不在清單的來源發預檢，回應不帶任何允許標頭。"""

    def preflight_response(self, request_headers) -> Response:
        if not self.is_allowed_origin(origin=request_headers["origin"]):
            return PlainTextResponse(
                "Disallowed CORS origin", status_code=400, headers={"Vary": "Origin"}
            )
        return super().preflight_response(request_headers)


def _digest(raw: bytes) -> bytes:
    return hashlib.sha256(raw).digest()


class ApiGate:
    """/api/ 底下：示範碼（固定時間比較）→ 限流。GC_API_OPEN=1 時兩個都不做，只記 key_id；
    GC_API_NO_CODE=1 時不查示範碼（簽名網址也不看），限流照常。"""

    def __init__(
        self, app: ASGIApp, settings: GuardSettings, routes: Iterable[BaseRoute], signer=None
    ):
        self.app, self.s, self.routes, self.signer = app, settings, routes, signer
        # 比雜湊而不是原碼：compare_digest 遇到長度不同會提早回，雜湊長度固定，不洩漏碼長
        self.codes = [(_digest(c.encode("utf-8")), key_id(c)) for c in settings.api_keys]
        self.uploads = SlidingWindow(settings.uploads_per_min)
        self.calls = SlidingWindow(settings.calls_per_min)
        self.wrong_codes = SlidingWindow(WRONG_CODES_PER_MIN)

    def presented(self, scope: Scope) -> bytes | None:
        scheme, _, value = (header(scope, b"authorization") or "").partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            return None
        return value.strip().encode("utf-8")

    def match_code(self, got: bytes | None) -> str | None:
        """固定時間比對每一組碼（不提早結束），回對到的 key_id。"""
        if got is None:
            return None
        digest, found = _digest(got), None
        for code_digest, kid in self.codes:
            if hmac.compare_digest(digest, code_digest) and found is None:
                found = kid
        return found

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or not is_api_path(scope["path"]):
            await self.app(scope, receive, send)
            return
        got = self.presented(scope)
        kid = self.match_code(got)
        rec = scope.get(ACCESS_SCOPE_KEY)
        if rec is not None:
            rec["key_id"] = kid
        if self.s.open:
            await self.app(scope, receive, send)
            return

        src = client_key(scope)
        mode = "none" if self.s.no_code else auth_mode(self.routes, scope)
        signed = MISSING
        if mode == "signed" and kid is None and self.signer is not None:
            signed = self.signer.verify(scope["path"], scope.get("query_string", b""))
            if signed != OK and signed != MISSING and got is None:
                # 只帶簽名、簽名不對或過期：不算猜碼（簽名猜不到），直接 401
                msg = (
                    "media link expired; reload the session for a new one"
                    if signed == EXPIRED
                    else "invalid media link signature"
                )
                headers = {"WWW-Authenticate": "Bearer"}
                await reject(scope, receive, send, 401, "unauthorized", msg, headers)
                return
        if mode in ("code", "signed") and signed != OK:
            wait = self.wrong_codes.retry_after(src)
            if wait:
                msg = f"too many wrong demo codes; retry in {wait} s"
                await reject(
                    scope, receive, send, 429, "rate_limited", msg, {"Retry-After": str(wait)}
                )
                return
            if kid is None:
                if got is not None:
                    self.wrong_codes.record(src)
                msg = "missing or invalid demo code (send Authorization: Bearer <code>)"
                headers = {"WWW-Authenticate": "Bearer"}
                await reject(scope, receive, send, 401, "unauthorized", msg, headers)
                return

        upload = (
            scope["type"] == "http" and scope["method"] == "POST" and scope["path"] in UPLOAD_PATHS
        )
        bucket, limit, what = (
            (self.uploads, self.s.uploads_per_min, "uploads")
            if upload
            else (self.calls, self.s.calls_per_min, "requests")
        )
        wait = bucket.hit(src)
        if wait:
            msg = f"too many {what}: limit is {limit} per minute; retry in {wait} s"
            await reject(scope, receive, send, 429, "rate_limited", msg, {"Retry-After": str(wait)})
            return
        await self.app(scope, receive, send)


def install(app) -> None:
    """裝示範碼、限流、來源檢查、存取紀錄。add_middleware 每次加在最外層，所以由內往外加。"""
    s = settings_for(app)
    check_markers(app.routes)
    app.add_middleware(ApiGate, settings=s, routes=app.router.routes, signer=signer_for(app))
    app.add_middleware(
        OriginCheck,
        allow_origins=s.cors_origins,
        # C1c api.md §4 的 GET POST PUT OPTIONS；DELETE 給即時模式結束場次（C1f 草稿 §7）
        allow_methods=("GET", "POST", "PUT", "DELETE", "OPTIONS"),
        allow_headers=("Authorization", "Content-Type"),
        expose_headers=("Retry-After", "Location"),
        max_age=600,
    )
    app.add_middleware(ExternalOnly)
    app.add_middleware(AccessLog, path=s.access_log)
