"""WebRTC 傳輸（ROY-640 D7b2）：手機鏡頭經 aiortc 收進總機，事件從同一條連線的資料通道回去。

信令（`api/routes/live_rtc.py`）把手機的整份連線提案交給 `accept()`，拿回整份回覆；不做
trickle（aiortc 不支援，瀏覽器等候選位址收集完再送）。手機建資料通道 `gc-events`，格式照 C1f：
  下行  總機的事件一則一個 JSON 字串。送出前才蓋 `seq`（這一場從 1 起、續接後接著編）和 `t`
        （從這一場起算的秒數，monotonic）；總機（ROY-619）還沒蓋這兩個欄位，所以由傳輸蓋。
  上行  `ping{t_client}` 由傳輸直接回 `pong{t_client}`；`end_set` 交給引擎（`handle.control`）；
        不合格的回 `error{code: bad_message}`，連線不斷。

每條連線三個工作，收流迴圈不做運算：
  收流  `track.recv()` 加逾時，只把畫面放進這條連線自己的「最新一張」，蓋掉的記 dropped。
  轉檔  另一個工作拿最新那張，在執行緒裡轉 BGR、照 rotate 轉正、編 JPEG，再 `handle.push`。
        總機的最新一幀只放一張、環形緩衝存 JPEG，所以引擎再慢也不會排隊。
  事件  把 `handle.events()` 送進資料通道。

什麼時候關連線：
  - 新的提案進來（同一個 live_id 換手機，或總機換了一場）：舊的先收到 closed（superseded）再關。
  - 斷供：有過畫面之後，總機發 stalled，或 `recv()` 超過 GC_LIVE_STALL_SEC＋1 秒沒畫面 → 關連線，
    但不 detach：總機留在 stalled，手機用同一個 live_id 再送一次提案就接回（hello 的 resumed 是
    true）。第一張畫面之前還在建連線，stalled 只轉給手機，等到 CONNECT_TIMEOUT_SEC 才算斷。
  - 手機關掉、連線失敗、畫面軌結束 → 關連線並 detach，GC_LIVE_RESUME_SEC 內可以續接。
  - 總機結束這一場（`close(live_id)`）：先把 closed 事件送完再關。

aiortc 是選裝（`uv sync --extra live`，Python 3.11 以上）：這個檔不在 import 時載入它，沒裝時
`make_transport()` 照樣成功、總機照樣能用別的傳輸，信令端點回 503。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import math
import sys
import time
import weakref

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.stream.engine_api import event
from groundedcoach.stream.frames import Frame
from groundedcoach.stream.hub import LiveError
from groundedcoach.stream.ice_providers import (
    IceServerProvider,
    gather_ice_servers,
    load_providers,
)

NAME = "webrtc"
EVENTS_LABEL = "gc-events"  # 手機建的資料通道名稱（C1f）
ROTATIONS = (0, 90, 180, 270)  # 順時針轉幾度才是正的（保險用；直拍靠瀏覽器先轉正）
JPEG_QUALITY = 80
RECV_GRACE_SEC = 1.0  # recv 逾時＝GC_LIVE_STALL_SEC＋這個：通常總機先發 stalled，這是保險
CONNECT_TIMEOUT_SEC = 15.0  # 第一張畫面最多等多久（打洞、DTLS、第一個關鍵幀；行動網路可能要幾秒）
FLUSH_SEC = 0.5  # 關連線前等資料通道把最後幾則事件送出去，最多這麼久
MAX_CONTROL_BYTES = 4096  # 手機往上送的控制訊息，太大的丟掉
ICE_SERVER_KEYS = ("urls", "username", "credential")  # aiortc RTCIceServer 收的欄位；其他的不傳


class OfferError(GCError):
    """連線提案不能用（SDP 解不開、沒有影像）。信令端點回 400。"""


class WebRTCUnavailable(GCError):
    """aiortc 沒裝。信令端點回 503。"""


def available() -> bool:
    return importlib.util.find_spec("aiortc") is not None


def _to_bgr_jpeg(av_frame, rotate: int, quality: int) -> tuple[np.ndarray, bytes]:
    """在執行緒裡跑：解成 BGR、轉正、編 JPEG。"""
    import cv2

    bgr = av_frame.to_ndarray(format="bgr24")
    if rotate:
        code = {
            90: cv2.ROTATE_90_CLOCKWISE,
            180: cv2.ROTATE_180,
            270: cv2.ROTATE_90_COUNTERCLOCKWISE,
        }[rotate]
        bgr = cv2.rotate(bgr, code)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise GCError("cannot encode frame as JPEG")
    return bgr, buf.tobytes()


def rtc_ice_servers(entries: list[dict]) -> list:
    """清單 → aiortc 的 RTCIceServer；只傳它收的欄位（來源多給的欄位，例 ttl，不讓提案失敗）。"""
    from aiortc import RTCIceServer

    return [RTCIceServer(**{k: e[k] for k in ICE_SERVER_KEYS if k in e}) for e in entries]


class EventClock:
    """一場的事件編號與時間（C1f）：seq 從 1 起、每則加 1，續接後接著編；t 不倒退。

    總機沒給建立場次的時間，起點用這個傳輸第一次看到這一場的時候（手機建好場次就送提案）。
    """

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.seq = 0

    def stamp(self, ev: dict) -> dict:
        self.seq += 1
        return {**ev, "seq": self.seq, "t": round(time.monotonic() - self.t0, 3)}


def parse_control(raw) -> dict:
    """上行訊息 → C1f 的 LiveControl（ping、end_set）。不合格丟 ValueError（訊息不帶原文）。"""
    if not isinstance(raw, str) or len(raw.encode()) > MAX_CONTROL_BYTES:
        raise ValueError(f"control message must be text up to {MAX_CONTROL_BYTES} bytes")
    try:
        msg = json.loads(raw)
    except ValueError:
        raise ValueError("control message is not JSON") from None
    if not isinstance(msg, dict):
        raise ValueError("control message must be a JSON object")
    kind = msg.get("type")
    if kind == "ping":
        t = msg.get("t_client")
        ok = isinstance(t, int | float) and not isinstance(t, bool) and math.isfinite(t) and t >= 0
        if not ok or set(msg) != {"type", "t_client"}:
            raise ValueError("ping needs only t_client, a number >= 0")
    elif kind == "end_set":
        if set(msg) != {"type"}:
            raise ValueError("end_set takes no other fields")
    else:
        raise ValueError("unknown control type")
    return msg


class Connection:
    """一支手機的一條連線。`received`、`dropped` 算的是傳輸這一層（還沒進總機）。"""

    def __init__(self, live_id: str, pc, rotate: int, clock: EventClock | None = None) -> None:
        self.live_id = live_id
        self.pc = pc
        self.rotate = rotate
        self.clock = clock or EventClock()
        self.handle = None  # 總機給的 LiveHandle；attach 之後才有
        self.channel = None
        self.reason: str | None = None  # 為什麼關；None＝還開著
        self.closed = asyncio.Event()  # pc.close() 做完才 set
        self.received = 0
        self.dropped = 0
        self.t_first: float | None = None
        self.t_last: float | None = None
        self._latest: tuple[object, float] | None = None
        self._ready = asyncio.Event()
        self._tasks: dict[str, asyncio.Task] = {}

    @property
    def state(self) -> str:
        return self.pc.connectionState

    @property
    def fps(self) -> float:
        if self.received < 2 or self.t_first is None or self.t_last is None:
            return 0.0
        span = self.t_last - self.t_first
        return (self.received - 1) / span if span > 0 else 0.0

    def public(self) -> dict:
        return {
            "state": self.state,
            "frames_received": self.received,
            "frames_dropped": self.dropped,
            "fps": round(self.fps, 1),
            "close_reason": self.reason,
        }

    def _on_frame(self, av_frame) -> None:
        now = time.monotonic()
        if self.t_first is None:
            self.t_first = now
        self.t_last = now
        self.received += 1
        if self._latest is not None:
            self.dropped += 1
        self._latest = (av_frame, now)
        self._ready.set()

    def _spawn(self, name: str, coro) -> None:
        self._tasks[name] = asyncio.get_running_loop().create_task(coro)

    def _send(self, ev: dict) -> bool:
        """蓋 seq、t 後送出；送不出去的不佔號（seq 照送出的順序遞增）。"""
        ch = self.channel
        if ch is None or ch.readyState != "open":
            return False
        try:
            ch.send(json.dumps(self.clock.stamp(ev), ensure_ascii=False))
        except Exception:  # 通道剛好在關，或事件轉不成 JSON
            self.clock.seq -= 1
            return False
        return True


class WebRTCTransport:
    """`providers` 沒給就掃 stream/ice_providers/（含 GC_STUN_URLS 的 STUN）。"""

    name = NAME

    def __init__(
        self,
        *,
        providers: list[IceServerProvider] | None = None,
        jpeg_quality: int = JPEG_QUALITY,
    ) -> None:
        self.error: str | None = None  # 設定錯（例：GC_STUN_URLS）只停用 WebRTC，不連累別的傳輸
        try:
            self.providers = load_providers() if providers is None else list(providers)
        except GCError as e:
            self.providers, self.error = [], str(e)
            print(f"[live] webrtc disabled: {e}", file=sys.stderr)
        self.jpeg_quality = jpeg_quality
        self.connections: list[Connection] = []  # 還開著的；一次只會有一條
        self._clocks: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # 每一場一個
        self._accept_lock = asyncio.Lock()

    async def ice_servers(self) -> list[dict]:
        return await gather_ice_servers(self.providers)

    async def accept(self, hub, live_id: str, sdp: str, type_: str = "offer", rotate: int = 0):
        """收一份連線提案、接上總機、回整份回覆 `{"sdp", "type"}`，以及這條 Connection。

        live_id 錯或已結束 → 總機的 LiveError；提案不能用 → OfferError；aiortc 沒裝 →
        WebRTCUnavailable。成功時其他還開著的連線都會被關（一次一支手機）。
        """
        if self.error is not None:
            raise WebRTCUnavailable(self.error)
        if not available():
            raise WebRTCUnavailable("aiortc is not installed (uv sync --extra live)")
        if type_ != "offer":
            raise OfferError("type must be 'offer'")
        if rotate not in ROTATIONS:
            raise OfferError(f"rotate must be one of {ROTATIONS}")
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

        async with self._accept_lock:
            servers = rtc_ice_servers(await self.ice_servers())
            pc = RTCPeerConnection(RTCConfiguration(iceServers=servers))
            session = hub.get(live_id)  # 不存在的話下面 attach 會丟 LiveError
            clock = (
                self._clocks.setdefault(session, EventClock())
                if session is not None
                else EventClock()
            )
            conn = Connection(live_id, pc, rotate, clock)
            self._wire(hub, conn)
            try:
                await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=type_))
            except Exception as e:
                await self._end(conn, "bad_offer")
                raise OfferError(f"cannot parse offer: {type(e).__name__}") from None
            if not any(t.kind == "video" for t in pc.getTransceivers()):
                await self._end(conn, "bad_offer")
                raise OfferError("offer has no video")
            try:
                conn.handle = await hub.attach(live_id, NAME)
            except Exception:
                await self._end(conn, "attach_failed")
                raise
            # 先登記，之後總機要關這一場（close(live_id)）才找得到它
            others, self.connections = self.connections, [conn]
            # 新連線進來先關舊的（同一個 live_id 換了一支手機；別場的總機已經關過）
            for old in others:
                await self._end(old, "superseded", notify=event("closed", reason="superseded"))
            self._start_if_ready(conn)
            try:
                await pc.setLocalDescription(await pc.createAnswer())  # 等候選位址收集完
            except Exception as e:
                await self._end(conn, "answer_failed", detach=True)
                raise OfferError(f"cannot create answer: {type(e).__name__}") from None
            if conn.reason is not None:  # 等的時候這一場被總機結束了
                raise LiveError("live_closed", "live session closed while connecting")
            local = pc.localDescription
            return {"sdp": local.sdp, "type": local.type}, conn

    async def close(self, live_id: str) -> None:
        """總機要結束這一場（closed 事件已在事件流裡）：送完再關。不呼叫總機。

        總機只等這裡有限的時間；shield 讓它不等了也會關完，不會停在關到一半。
        """
        ends = [self._end(c, "live_closed") for c in self.connections if c.live_id == live_id]
        if ends:
            await asyncio.shield(asyncio.gather(*ends))

    async def aclose(self) -> None:
        for conn in list(self.connections):
            await self._end(conn, "shutdown")

    # ---- 連線內部 ----

    def _wire(self, hub, conn: Connection) -> None:
        pc = conn.pc
        stall_timeout = hub.settings.stall_sec + RECV_GRACE_SEC

        @pc.on("track")
        def _on_track(track) -> None:
            if track.kind == "video" and "pull" not in conn._tasks:
                conn._spawn("pull", self._pull(conn, track, stall_timeout))
                conn._spawn("convert", self._convert(conn))

        @pc.on("datachannel")
        def _on_channel(channel) -> None:
            if channel.label != EVENTS_LABEL or conn.channel is not None:
                return
            conn.channel = channel

            @channel.on("message")
            def _on_message(raw) -> None:
                if conn.handle is None or conn.reason is not None:
                    return
                try:
                    msg = parse_control(raw)
                except ValueError as e:
                    conn._send(event("error", code="bad_message", message=str(e)))
                    return
                if msg["type"] == "ping":  # 心跳：傳輸自己回，不進引擎
                    conn._send({"type": "pong", "t_client": msg["t_client"]})
                else:
                    conn.handle.control(msg)

            self._start_if_ready(conn)

        @pc.on("connectionstatechange")
        def _on_state() -> None:
            if pc.connectionState in ("failed", "closed") and conn.reason is None:
                conn._spawn("end", self._end(conn, f"connection_{pc.connectionState}", detach=True))

    def _start_if_ready(self, conn: Connection) -> None:
        """有資料通道、也接上總機了，才開始送事件（hello 在總機那邊排著等）。"""
        if conn.channel is not None and conn.handle is not None and "events" not in conn._tasks:
            conn._spawn("events", self._forward(conn))

    async def _pull(self, conn: Connection, track, stall_timeout: float) -> None:
        from aiortc.mediastreams import MediaStreamError

        try:
            while True:
                timeout = (
                    stall_timeout if conn.received else max(stall_timeout, CONNECT_TIMEOUT_SEC)
                )
                conn._on_frame(await asyncio.wait_for(track.recv(), timeout))
        except asyncio.TimeoutError:
            await self._end(conn, "recv_timeout")  # 不 detach：總機留在 stalled
        except MediaStreamError:
            await self._end(conn, "track_ended", detach=True)
        except Exception as e:  # 解碼器之類的意外：照斷線處理，不讓連線默默掛著
            print(f"[live] webrtc recv failed: {type(e).__name__}", file=sys.stderr)
            await self._end(conn, "recv_error", detach=True)

    async def _convert(self, conn: Connection) -> None:
        while True:
            await conn._ready.wait()
            conn._ready.clear()
            latest, conn._latest = conn._latest, None
            if latest is None or conn.handle is None:
                continue
            av_frame, t_recv = latest
            try:
                bgr, jpeg = await asyncio.to_thread(
                    _to_bgr_jpeg, av_frame, conn.rotate, self.jpeg_quality
                )
            except Exception as e:  # 轉不了的畫面跳過，不讓這個工作默默死掉
                print(f"[live] webrtc frame dropped: {type(e).__name__}", file=sys.stderr)
                continue
            if not conn.handle.push(Frame(t_recv, None, jpeg=jpeg, bgr=bgr)):
                await self._end(conn, "handle_ended")  # 被換掉（例：改走別的傳輸）
                return

    async def _forward(self, conn: Connection) -> None:
        ch = conn.channel
        if ch.readyState == "connecting":
            opened = asyncio.Event()
            ch.on("open", opened.set)
            await opened.wait()
        async for ev in conn.handle.events():
            conn._send(ev)
            # 只認「有過畫面、而且現在仍然停著」：建連線時排著的舊 stalled 不算
            if ev.get("type") == "stalled" and conn.received and self._still_stalled(conn):
                await self._end(conn, "stalled")  # 不 detach：總機留在 stalled
                return
        await self._end(conn, "handle_ended")

    @staticmethod
    def _still_stalled(conn: Connection) -> bool:
        session = getattr(conn.handle, "session", None)
        return getattr(session, "state", "stalled") == "stalled"

    async def _end(
        self, conn: Connection, reason: str, *, detach: bool = False, notify: dict | None = None
    ) -> None:
        """關一條連線，可以重複呼叫（第一次算數）。`detach`＝讓總機進續接等待。"""
        if conn.reason is not None:
            return
        conn.reason = reason
        if conn in self.connections:
            self.connections.remove(conn)
        me = asyncio.current_task()
        fwd = conn._tasks.get("events")
        if fwd is not None and fwd is not me and conn.handle is not None and conn.handle.ended:
            await asyncio.wait({fwd}, timeout=FLUSH_SEC)  # 先把總機排好的事件（closed）送完
        if notify is not None:
            conn._send(notify)
        await self._flush(conn)
        others = [t for t in conn._tasks.values() if t is not me and not t.done()]
        for t in others:
            t.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        await conn.pc.close()
        conn.closed.set()
        if detach and conn.handle is not None:
            await conn.handle.detach()
        print(
            f"[live] webrtc connection closed: {reason}; "
            f"frames={conn.received} dropped={conn.dropped} fps={conn.fps:.1f}",
            file=sys.stderr,
        )

    @staticmethod
    async def _flush(conn: Connection) -> None:
        ch = conn.channel
        if ch is None or ch.readyState != "open":
            return
        deadline = time.monotonic() + FLUSH_SEC
        while ch.bufferedAmount > 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.05)  # 交給 SCTP 送出去


def make_transport() -> WebRTCTransport:
    return WebRTCTransport()
