"""WebRTC 迴路測試（ROY-640 D7b2）：aiortc 當「手機」送合成影像，經真的信令端點接上總機。

要先 `uv sync --extra live`（aiortc，Python 3.11 以上）；沒裝就整檔 skip。不需要真手機，也
不能當成「真手機可用」的證據（那是 X6c）。影格是真的編碼、傳輸、解碼：引擎檢查解出來的
畫面尺寸和顏色，`track.recv()` 沒有被換掉。

印出來的數字（送出、實收、fps、記憶體）用 capsys.disabled() 直接印到終端，`-q` 也看得到。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time

import numpy as np
import pytest

pytest.importorskip("aiortc", reason="needs the live extra: uv sync --extra live")

import av  # noqa: E402  aiortc 的相依
import httpx  # noqa: E402
from aiortc import (  # noqa: E402
    RTCConfiguration,
    RTCPeerConnection,
    RTCSessionDescription,
    VideoStreamTrack,
)
from starlette.applications import Starlette  # noqa: E402

from groundedcoach.api.routes import live_rtc  # noqa: E402
from groundedcoach.config import REPO_ROOT  # noqa: E402
from groundedcoach.stream.hub import LiveHub  # noqa: E402
from groundedcoach.stream.settings import LiveSettings  # noqa: E402
from groundedcoach.stream.transports.webrtc import EVENTS_LABEL, WebRTCTransport  # noqa: E402

W, H, FPS = 640, 480, 30
BG = (0, 128, 255)  # 合成畫面的底色（BGR）
SEND_SEC = 8.0
SOAK_SEC = float(os.environ.get("GC_TEST_SOAK_SEC", "60"))  # 第 5 步要 60 秒；本機試跑可調短


class SyntheticCamera(VideoStreamTrack):
    """合成的鏡頭：640×480、照 VideoStreamTrack 的節奏每秒 30 幀；`pause()` 後停送但不關連線。"""

    def __init__(self) -> None:
        super().__init__()
        self.sent = 0
        self.t_last_sent: float | None = None
        self._go = asyncio.Event()
        self._go.set()
        self._imgs = []
        for i in range(FPS):  # 一條白色直條從左走到右
            img = np.empty((H, W, 3), np.uint8)
            img[:] = BG
            x = 100 + i * 15
            img[:, x : x + 40] = 255
            self._imgs.append(img)

    def pause(self) -> None:
        self._go.clear()

    def resume(self) -> None:
        self._go.set()

    async def recv(self):
        await self._go.wait()
        pts, time_base = await self.next_timestamp()
        frame = av.VideoFrame.from_ndarray(self._imgs[self.sent % FPS], format="bgr24")
        frame.pts, frame.time_base = pts, time_base
        self.sent += 1
        self.t_last_sent = time.monotonic()
        return frame


class Phone:
    """一支假手機：一條影像軌＋自己建的 gc-events 資料通道。"""

    def __init__(self) -> None:
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.cam = SyntheticCamera()
        self.pc.addTrack(self.cam)
        self.channel = self.pc.createDataChannel(EVENTS_LABEL)
        self.events: list[dict] = []
        self.channel.on("message", lambda m: self.events.append(json.loads(m)))

    async def connect(self, client: httpx.AsyncClient, live_id: str) -> httpx.Response:
        await self.pc.setLocalDescription(await self.pc.createOffer())
        offer = self.pc.localDescription
        body = {"live_id": live_id, "type": offer.type, "sdp": offer.sdp, "rotate": None}  # C1f
        r = await client.post(live_rtc.OFFER_PATH, json=body)
        if r.status_code == 200:
            await self.pc.setRemoteDescription(RTCSessionDescription(**r.json()))
        return r

    def types(self) -> list[str]:
        return [e.get("type") for e in self.events]

    def has(self, **fields) -> bool:
        return any(all(e.get(k) == v for k, v in fields.items()) for e in self.events)

    def send(self, msg) -> None:
        self.channel.send(msg if isinstance(msg, str) else json.dumps(msg))

    async def close(self) -> None:
        await self.pc.close()


class CheckingEngine:
    """測試用引擎：檢查解出來的畫面（尺寸、底色），每 30 張發一則 stats；控制訊息回一則 stats。"""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.seen = 0
        self.shapes: set[tuple] = set()
        self.bg_ok = 0

    async def run(self, ctx) -> None:
        while True:
            frame = await ctx.next_frame(timeout=0.5)
            while not ctx.controls.empty():
                ctx.emit({"type": "stats", "control": ctx.controls.get_nowait().get("type")})
            if frame is None:
                continue
            bgr = frame.as_bgr()
            self.shapes.add(bgr.shape)
            patch = bgr[200:280, 0:60].reshape(-1, 3).mean(axis=0)
            if np.all(np.abs(patch - np.array(BG)) < 40):
                self.bg_ok += 1
            self.seen += 1
            if self.seen % 30 == 0:
                ctx.emit({"type": "stats", "frames": self.seen})
            if self.delay:
                await asyncio.sleep(self.delay)  # 故意拖慢（真的引擎在執行緒裡算姿勢）


async def wait_until(pred, timeout: float, step: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        await asyncio.sleep(step)
    return pred()


def rss_mb() -> float:
    """這個程序現在的常駐記憶體（MB）；Linux 與 macOS 都有 ps。"""
    out = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True
    )
    return int(out.stdout.strip()) / 1024


class Rig:
    """總機＋WebRTC 傳輸＋只有信令端點的 app（守門是 D7a1 的事，另見 test_webrtc_route.py）。"""

    def __init__(self, settings: LiveSettings, engine_delay: float = 0.0) -> None:
        self.transport = WebRTCTransport(providers=[])  # 迴路不需要 STUN
        self.engines: list[CheckingEngine] = []

        def make_engine() -> CheckingEngine:
            self.engines.append(CheckingEngine(engine_delay))
            return self.engines[-1]

        self.hub = LiveHub(
            settings, transports={"webrtc": self.transport}, engine_factory=make_engine
        )
        app = Starlette(routes=live_rtc.routes)
        app.state.live_hub = self.hub
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://loopback"
        )
        self.phones: list[Phone] = []

    async def phone(self, live_id: str, paused: bool = False) -> Phone:
        p = Phone()
        if paused:
            p.cam.pause()
        self.phones.append(p)
        r = await p.connect(self.client, live_id)
        assert r.status_code == 200, r.text
        return p

    async def aclose(self) -> None:
        for p in self.phones:
            await p.close()
        await self.transport.aclose()
        await self.hub.aclose()
        await self.client.aclose()


def run(coro_fn, *args):
    asyncio.run(asyncio.wait_for(coro_fn(*args), timeout=SOAK_SEC + 60))


# ---- 第 1 步：640×480、每秒 30 幀、8 秒；收到 ≥ 80%，connected，事件從資料通道回來 ----


def test_frames_in_events_out(capsys):
    run(_frames_in_events_out, capsys)


async def _frames_in_events_out(capsys) -> None:
    rig = Rig(LiveSettings(stall_sec=3.0, idle_close_sec=30.0, resume_sec=10.0))
    try:
        session = await rig.hub.create("bicep_curl", "loopback_user")
        phone = await rig.phone(session.live_id)
        conn = rig.transport.connections[0]
        assert await wait_until(lambda: conn.state == "connected", 10), conn.state
        assert await wait_until(lambda: phone.cam.sent > 0, 5)
        await asyncio.sleep(SEND_SEC)
        phone.cam.pause()
        await asyncio.sleep(1.0)  # 讓路上的幀收完
        sent = phone.cam.sent  # 停送之後才數：pause 那一刻可能還有一張在路上
        # 上行照 C1f：ping 由總機回 pong（帶回 t_client），end_set 進引擎，不合格的回 bad_message
        phone.send({"type": "ping", "t_client": 1234.5})
        phone.send({"type": "end_set"})
        phone.send("not json")
        phone.send({"type": "ping"})  # 少了 t_client
        assert await wait_until(lambda: phone.has(type="pong", t_client=1234.5), 3)
        assert await wait_until(lambda: phone.has(type="stats", control="end_set"), 3)
        assert await wait_until(lambda: phone.types().count("error") == 2, 3), phone.events
        assert not phone.has(type="stats", control="ping")  # ping 不進引擎
        assert all(e["code"] == "bad_message" for e in phone.events if e["type"] == "error")

        engine = rig.engines[0]
        ratio = conn.received / sent
        with capsys.disabled():
            print(
                f"\n[loopback] {W}x{H}@{FPS} for {SEND_SEC:.0f}s: sent={sent} "
                f"received={conn.received} ({ratio:.1%}) recv_fps={conn.fps:.1f} "
                f"hub_frames={session.frames_received} engine_frames={engine.seen} "
                f"state={conn.state} events={phone.types()[:4]}..."
            )
        assert conn.state == "connected"
        assert ratio >= 0.8, f"received {conn.received} of {sent}"
        assert session.frames_received >= 0.8 * sent  # 轉成 JPEG 進了總機的也要夠
        assert engine.shapes == {(H, W, 3)}
        assert engine.bg_ok >= 0.8 * engine.seen  # 解出來的是送出去的那張畫面
        assert phone.events[0]["type"] == "hello" and phone.events[0]["resumed"] is False
        assert "stats" in phone.types()  # 引擎的事件從資料通道回來
        # 每則都有總機蓋的 seq（這一支手機看到的從 1 起連號）和 t（秒、不倒退）
        assert [e["seq"] for e in phone.events] == list(range(1, len(phone.events) + 1))
        ts = [e["t"] for e in phone.events]
        assert ts == sorted(ts) and ts[0] >= 0 and ts[-1] >= SEND_SEC
        # 資料通道送出的總機事件（hello、pong、stats）和傳輸交給總機的 error 照 C1f 匯出的 schema 驗；
        # 測試引擎自己發的記號（stats 帶 frames 或 control）不是 C1f，不驗
        from jsonschema import Draft202012Validator

        schema_file = REPO_ROOT / "contracts" / "schema" / "live_event.schema.json"
        defs = json.loads(schema_file.read_text(encoding="utf-8"))["$defs"]
        v = Draft202012Validator({"$ref": "#/$defs/LiveEvent", "$defs": defs})
        for e in phone.events:
            if e["type"] == "stats" and ({"frames", "control"} & set(e)):
                continue
            assert not [x.message for x in v.iter_errors(e)], e
        assert len(session.ring) > 0  # 環形緩衝收得到 JPEG
    finally:
        await rig.aclose()


# ---- 第 2 步：斷供：停送不關連線，GC_LIVE_STALL_SEC＋2 秒內後端關這條，總機是 stalled ----


def test_stall_closes_connection_and_phone_can_resume(capsys):
    """第 2 步：斷供時總機先變 stalled、送給手機，然後關連線並 detach（C1f 的 disconnected）。"""
    run(_stall, capsys)


async def _stall(capsys) -> None:
    stall = 1.0
    rig = Rig(LiveSettings(stall_sec=stall, idle_close_sec=30.0, resume_sec=10.0))
    try:
        session = await rig.hub.create("bicep_curl", "loopback_user")
        phone = await rig.phone(session.live_id)
        conn = rig.transport.connections[0]
        assert await wait_until(lambda: conn.received >= 15, 15), conn.public()
        phone.cam.pause()
        t_pause = phone.cam.t_last_sent
        states: list[str] = []  # 總機狀態依序變過哪些

        async def watch() -> None:
            while True:
                if not states or states[-1] != session.state:
                    states.append(session.state)
                await asyncio.sleep(0.01)

        watcher = asyncio.create_task(watch())
        assert await wait_until(conn.closed.is_set, stall + 4), conn.public()
        took = time.monotonic() - t_pause
        # C1f：連線斷了就是 disconnected，GC_LIVE_RESUME_SEC 內可以續接
        assert await wait_until(lambda: session.state == "disconnected", 2), session.state
        watcher.cancel()
        with capsys.disabled():
            print(
                f"\n[loopback] stall: GC_LIVE_STALL_SEC={stall} closed after {took:.2f}s "
                f"reason={conn.reason} hub_states={states + [session.state]} "
                f"phone_events={phone.types()}"
            )
        assert took <= stall + 2
        assert "stalled" in states  # 總機先判定斷供，再因為連線關了變 disconnected
        assert conn.reason in ("stalled", "recv_timeout")
        assert "stalled" in phone.types()
        assert rig.transport.connections == []

        # 手機用同一個 live_id 再送一次提案就接回
        again = await rig.phone(session.live_id)
        conn2 = rig.transport.connections[0]
        assert await wait_until(lambda: conn2.received >= 15, 15), conn2.public()
        assert await wait_until(lambda: again.types()[:1] == ["hello"], 5)
        assert again.events[0]["resumed"] is True
        # 續接後 seq 接著編（總機統一蓋；被關掉的舊連線收不到的也佔號，所以只驗遞增）、t 不倒退
        assert again.events[0]["seq"] > phone.events[-1]["seq"]
        assert again.events[0]["t"] >= phone.events[-1]["t"]
        assert again.events[0]["transport"] == "webrtc"
        assert session.state == "live"
    finally:
        await rig.aclose()


def test_slow_start_is_not_a_stall(capsys):
    """第一張畫面之前還在建連線：總機的 stalled 只轉給手機，不關連線。"""
    run(_slow_start, capsys)


async def _slow_start(capsys) -> None:
    stall = 1.0
    rig = Rig(LiveSettings(stall_sec=stall, idle_close_sec=30.0, resume_sec=10.0))
    try:
        session = await rig.hub.create("bicep_curl", "loopback_user")
        phone = await rig.phone(session.live_id, paused=True)
        conn = rig.transport.connections[0]
        assert await wait_until(lambda: "stalled" in phone.types(), stall + 5), phone.types()
        await asyncio.sleep(0.5)
        assert not conn.closed.is_set() and conn.received == 0
        phone.cam.resume()
        assert await wait_until(lambda: conn.received >= 15, 10), conn.public()
        with capsys.disabled():
            print(f"\n[loopback] slow start: events={phone.types()} {conn.public()}")
        assert session.state == "live" and not conn.closed.is_set()
    finally:
        await rig.aclose()


# ---- 第 3 步：一次一支：第二支手機連上後，第一條連線被關 ----


def test_second_phone_closes_first(capsys):
    run(_second_phone, capsys)


async def _second_phone(capsys) -> None:
    rig = Rig(LiveSettings(stall_sec=3.0, idle_close_sec=30.0, resume_sec=10.0))
    try:
        session = await rig.hub.create("bicep_curl", "loopback_user")
        a = await rig.phone(session.live_id)
        conn_a = rig.transport.connections[0]
        assert await wait_until(lambda: conn_a.received >= 10, 15), conn_a.public()

        b = await rig.phone(session.live_id)  # 同一場換一支手機
        assert await wait_until(conn_a.closed.is_set, 3)
        conn_b = rig.transport.connections[0]
        assert conn_b is not conn_a and rig.transport.connections == [conn_b]
        assert await wait_until(lambda: conn_b.received >= 10, 15), conn_b.public()
        assert conn_a.reason == "superseded"
        assert a.has(type="closed", reason="superseded")
        assert await wait_until(lambda: a.pc.connectionState == "closed", 5), a.pc.connectionState

        # 總機換一場（建立新的即時場次）：手上那支收到 closed 後被關
        await rig.hub.create("bicep_curl", "loopback_user")
        assert await wait_until(conn_b.closed.is_set, 3)
        with capsys.disabled():
            print(
                f"\n[loopback] one phone: A closed ({conn_a.reason}, A events {a.types()}); "
                f"B closed by new session ({conn_b.reason}, B events {b.types()})"
            )
        assert b.has(type="closed", reason="superseded")
        assert rig.transport.connections == []
    finally:
        await rig.aclose()


# ---- 第 5 步：不堆積：引擎每幀 200 毫秒，60 秒後最新一幀仍最多 1 張，記憶體不持續上升 ----


def test_slow_engine_does_not_pile_up(capsys):
    run(_soak, capsys)


async def _soak(capsys) -> None:
    rig = Rig(LiveSettings(stall_sec=3.0, idle_close_sec=120.0, resume_sec=10.0), engine_delay=0.2)
    try:
        session = await rig.hub.create("bicep_curl", "loopback_user")
        phone = await rig.phone(session.live_id)
        conn = rig.transport.connections[0]
        assert await wait_until(lambda: conn.received >= 10, 15), conn.public()
        t0 = time.monotonic()
        max_slot = 0
        rss: list[tuple[int, float]] = [(0, rss_mb())]
        sec = 0
        while sec < SOAK_SEC:
            await asyncio.sleep(1.0)
            sec += 1
            max_slot = max(max_slot, len(session.slot))
            assert conn.state == "connected", conn.public()
            if sec % 10 == 0 or sec == int(SOAK_SEC):
                rss.append((sec, rss_mb()))
        engine = rig.engines[0]
        elapsed = time.monotonic() - t0
        warm = next((m for s, m in rss if s >= min(20, SOAK_SEC / 3)), rss[0][1])
        growth = rss[-1][1] - warm
        with capsys.disabled():
            print(
                f"\n[loopback] soak {elapsed:.0f}s, engine 200ms/frame: sent={phone.cam.sent} "
                f"received={conn.received} recv_fps={conn.fps:.1f} engine_frames={engine.seen} "
                f"({engine.seen / elapsed:.1f}/s) slot_max={max_slot} "
                f"slot_dropped={session.slot.dropped} ring={len(session.ring)}"
            )
            print("[loopback] rss MB by second: " + ", ".join(f"{s}s={m:.0f}" for s, m in rss))
            print(f"[loopback] rss before={rss[0][1]:.0f}MB after={rss[-1][1]:.0f}MB")
        assert max_slot <= 1 and len(session.slot) <= 1
        assert session.slot.dropped > 0  # 引擎慢的時候舊的幀被蓋掉，不排隊
        assert engine.seen <= elapsed / 0.2 + 5
        assert conn.received >= 0.8 * phone.cam.sent
        assert growth < 40, f"RSS grew {growth:.0f} MB after warm-up"
    finally:
        await rig.aclose()
