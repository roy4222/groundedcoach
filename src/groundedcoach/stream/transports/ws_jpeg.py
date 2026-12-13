"""WebSocket 傳 JPEG（ROY-649 D7b3）：WebRTC 連不上時的備援傳輸。

一條連線 `WS /api/live/ws?live_id=<id>`（端點在 api/routes/live_ws.py），訊息照 C1f（ROY-623）：
- 上行二進位：一則一張 JPEG（沒有時間前綴）。原封不動進總機的最新一幀和環形緩衝，
  這裡不解碼、不重新編碼，引擎要用那一幀才解。開頭不是 FF D8 FF、結尾不是 FF D9 的
  → error 事件（bad_frame），這一則丟掉、連線不斷。每秒超過 GC_WS_MAX_FPS 張的直接丟、不排隊。
- 上行文字：C1f 的 LiveControl。先用 parse_control 檢查：合格的原樣交給 `handle.control`
  （總機回 pong、end_set 交給引擎）；不合格的（不是 JSON、多了或少了欄位）用 `handle.emit`
  發 error 事件（bad_message）。
- 下行文字：C1f 的 LiveEvent，就是 `handle.events()` 吐出來的，原樣轉送。seq、t 都由總機蓋好
  （`LiveSession.stamp`，t 從建立場次起算），傳輸不再蓋。傳輸自己的 error（bad_frame、
  bad_message）也交給 `handle.emit`，所以順序和號碼都跟著總機。stats 心跳由總機每 5 秒發
  （經 Cloudflare 的 WebSocket 閒置會被關，這則也當心跳），傳輸不另外發。
- 關閉碼：4404 live_id 沒帶、不存在或已結束；1009 單則超過 GC_WS_MAX_BYTES；
  4408 超過 GC_WS_IDLE_SEC 沒收到任何訊息；4409 同一個 live_id 有新連線接上（總機先在舊連線送
  closed superseded）；1000 這一場結束（closed 事件先送出，關閉原因是結束原因）。
- 連線斷了（含 4408、1009）只是 detach：GC_LIVE_RESUME_SEC 內用同一個 live_id 再連，接著算。

GC_WS_MAX_BYTES 是收完一則才比的：伺服器實際最多讀多少由 uvicorn 的 ws_max_size 決定
（預設 16 MiB），啟動伺服器的地方要把它設成一樣的值才真的省記憶體。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
import time
from collections import deque
from dataclasses import dataclass, field

from starlette.websockets import WebSocket, WebSocketDisconnect

from groundedcoach.errors import GCError
from groundedcoach.stream.engine_api import event
from groundedcoach.stream.frames import Frame
from groundedcoach.stream.hub import LiveError, LiveHandle, LiveHub, LiveSession

NAME = "ws"
CLOSE_GRACE_SEC = 1.0  # 總機要關一場時，等這條連線把 closed 送出去最多幾秒

CLOSE_NORMAL = 1000
CLOSE_TOO_BIG = 1009
CLOSE_INTERNAL = 1011
CLOSE_NO_LIVE = 4404
CLOSE_IDLE = 4408
CLOSE_REPLACED = 4409


def _env(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise GCError(f"{name} must be a number, got {raw!r}") from None


def _env_int(name: str, default: int) -> int:
    v = _env(name, default)
    if not v.is_integer():
        raise GCError(f"{name} must be a whole number, got {v}")
    return int(v)


@dataclass(frozen=True)
class WsSettings:
    """測試用 WsSettings(...) 直接建；正式用 load_ws_settings()（變數見 env.d/D7b3.env）。"""

    max_bytes: int = 524_288
    idle_sec: float = 30.0
    max_fps: int = 20

    def __post_init__(self) -> None:
        for name in ("max_bytes", "idle_sec", "max_fps"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0):
                raise GCError(f"GC_WS_{name.upper()} must be > 0, got {v}")


def load_ws_settings() -> WsSettings:
    d = WsSettings()
    return WsSettings(
        max_bytes=_env_int("GC_WS_MAX_BYTES", d.max_bytes),
        idle_sec=_env("GC_WS_IDLE_SEC", d.idle_sec),
        max_fps=_env_int("GC_WS_MAX_FPS", d.max_fps),
    )


def is_jpeg(data: bytes) -> bool:
    """只看頭尾的標記，不解碼。"""
    return len(data) >= 5 and data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"


@dataclass
class _Link:
    """一場跨重連延續的狀態：每秒上限的視窗、現在接著的連線。"""

    session: LiveSession
    max_fps: int
    over_fps: int = 0  # 超過 GC_WS_MAX_FPS 丟掉的張數（C1f 的 stats 沒有這欄，只留在後端）
    conn: _Conn | None = None
    _recent: deque[float] = field(default_factory=deque)

    def allow(self, now: float) -> bool:
        """最近一秒內收滿 max_fps 張就不收。"""
        while self._recent and self._recent[0] <= now - 1.0:
            self._recent.popleft()
        if len(self._recent) >= self.max_fps:
            self.over_fps += 1
            return False
        self._recent.append(now)
        return True


def parse_control(text: str) -> dict | None:
    """C1f 的 LiveControl；不合（不是 JSON、型別不認得、多了或少了欄位）回 None。"""
    try:
        msg = json.loads(text)
    except (ValueError, RecursionError):  # 巢狀太深的 JSON 是 RecursionError
        return None
    if not isinstance(msg, dict):
        return None
    kind = msg.get("type")
    if kind == "ping" and msg.keys() == {"type", "t_client"}:
        t = msg["t_client"]
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            return None
        # 很大的整數轉不成 float（isfinite 會丟 OverflowError），合約只要求 ≥ 0
        ok = t >= 0 if isinstance(t, int) else math.isfinite(t) and t >= 0
        return msg if ok else None
    if kind == "end_set" and msg.keys() == {"type"}:
        return msg
    return None


Outcome = tuple[int, str] | None  # 要用的關閉碼與原因；None＝手機那邊已經斷了


class _Conn:
    """一條 WebSocket 連線：收（_receive）、送事件（_pump）兩件事同時跑。"""

    def __init__(self, ws: WebSocket, handle: LiveHandle, link: _Link, t: WsJpegTransport):
        self.ws, self.handle, self.link = ws, handle, link
        self.settings = t.settings
        self.settled = asyncio.Event()  # 要送的都送了、關閉碼定了；之後只剩關閉握手
        self._send_lock = asyncio.Lock()
        self._tasks: list[asyncio.Task] = []
        self._forced = False

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        self._tasks = [loop.create_task(c) for c in (self._pump(), self._receive())]
        outcome: Outcome = None
        try:
            try:
                done, _ = await asyncio.wait(self._tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in self._tasks:
                    t.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
            outcome = self._outcome(done)
        finally:
            self.settled.set()
        if outcome is not None:
            try:  # 手機沒回應時關閉握手會等很久，所以總機只等 settled、不等這裡
                await self.ws.close(*outcome)
            except Exception:  # 手機剛好也斷了
                pass

    def _outcome(self, done: set[asyncio.Task]) -> Outcome:
        for t in self._tasks:  # 優先序：場次結束 > 收的那邊
            if t not in done or t.cancelled():
                continue
            exc = t.exception()
            if exc is None:
                return t.result()
            if isinstance(exc, (WebSocketDisconnect, OSError)):
                return None
            print(f"[live] ws connection failed: {type(exc).__name__}", file=sys.stderr)
            return (CLOSE_INTERNAL, "internal error")
        if self._forced:
            return (CLOSE_NORMAL, self.handle.session.close_reason or "closed")
        return None

    async def shutdown(self, grace: float) -> None:
        """總機結束這一場時呼叫：closed 送出去就關；grace 秒內送不完就硬關。"""
        try:
            await asyncio.wait_for(self.settled.wait(), grace)
        except asyncio.TimeoutError:
            self._forced = True
            for t in self._tasks:
                t.cancel()

    async def send(self, ev: dict) -> None:
        """總機蓋好 seq、t 的事件原樣送出（events() 的順序就是 seq 的順序）。"""
        async with self._send_lock:
            await self.ws.send_text(json.dumps(ev, ensure_ascii=False))

    async def _pump(self) -> Outcome:
        async for ev in self.handle.events():
            await self.send(ev)
        s = self.handle.session
        if s.handle is not self.handle:  # 同一個 live_id 有新連線接上（之後這場才結束也一樣）
            # C1f：總機已在這條舊連線送了 closed（superseded），這裡用 4409 關；這一場在新連線上繼續
            return (CLOSE_REPLACED, "replaced")
        return (CLOSE_NORMAL, s.close_reason or "closed")

    async def _receive(self) -> Outcome:
        st = self.settings
        while True:
            try:
                msg = await asyncio.wait_for(self.ws.receive(), st.idle_sec)
            except asyncio.TimeoutError:
                return (CLOSE_IDLE, "idle")
            if msg["type"] == "websocket.disconnect":
                return None
            data, text = msg.get("bytes"), msg.get("text")
            size = len(data) if data is not None else len((text or "").encode())
            if size > st.max_bytes:
                return (CLOSE_TOO_BIG, f"message over {st.max_bytes} bytes")
            if data is not None:
                await self._on_binary(data)
            elif text is not None:
                await self._on_text(text)

    async def _on_binary(self, data: bytes) -> None:
        if not is_jpeg(data):
            self.handle.emit(
                event("error", code="bad_frame", message="binary message is not a JPEG")
            )
            return
        now = time.monotonic()
        if self.link.allow(now):
            self.handle.push(Frame(t_recv=now, jpeg=data))

    async def _on_text(self, text: str) -> None:
        msg = parse_control(text)
        if msg is None:
            message = 'text must be {"type":"ping","t_client":<number >= 0>} or {"type":"end_set"}'
            self.handle.emit(event("error", code="bad_message", message=message))
        else:  # ping → 總機回 pong；end_set → 引擎
            self.handle.control(msg)


class WsJpegTransport:
    """實作 D7b1 的 LiveTransport。端點呼叫 `serve(websocket, hub)`；總機結束一場時呼叫 `close`。"""

    name = NAME

    def __init__(self, settings: WsSettings | None = None):
        self.settings = settings or load_ws_settings()
        self._links: dict[str, _Link] = {}

    async def serve(self, ws: WebSocket, hub: LiveHub) -> None:
        await ws.accept()  # 先接受才送得出自訂關閉碼（接受前關，伺服器只會回 403）
        try:
            handle = await hub.attach(ws.query_params.get("live_id", ""), self.name)
        except LiveError as e:
            code = CLOSE_NO_LIVE if e.code in ("live_not_found", "live_closed") else CLOSE_INTERNAL
            await ws.close(code, e.code)
            return
        live_id = handle.session.live_id
        self._prune()
        link = self._links.get(live_id)
        if link is None:
            link = self._links[live_id] = _Link(handle.session, self.settings.max_fps)
        conn = link.conn = _Conn(ws, handle, link, self)
        try:
            await conn.run()
        finally:
            if link.conn is conn:
                link.conn = None
            if not handle.ended:
                await handle.detach()

    async def close(self, live_id: str) -> None:
        link = self._links.pop(live_id, None)
        self._prune()
        if link is not None and link.conn is not None:
            await link.conn.shutdown(CLOSE_GRACE_SEC)

    def _prune(self) -> None:
        for k in [k for k, v in self._links.items() if v.session.state == "closed"]:
            del self._links[k]


def make_transport() -> WsJpegTransport:
    return WsJpegTransport()
