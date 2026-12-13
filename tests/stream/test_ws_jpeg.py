"""WebSocket 傳 JPEG（ROY-649 D7b3 驗收 1–5）。

真的開 uvicorn（127.0.0.1、隨機埠），用 websockets 的 client 當手機：不是測試框架內建的假
WebSocket。JPEG 用 cv2 真的編，引擎用 Frame.as_bgr() 真的解。這裡只證明本機的協定；
經 Cloudflare Tunnel 與真手機的實測在 X6c。
把 live.routes 和 live_ws.routes 直接掛在 Starlette 上；D1e 的路由自動註冊另外一條驗。
seq、t、pong、stats 心跳都由 ROY-619 的總機負責（傳輸只轉送）；測試把總機的 STATS_EVERY_SEC
調短，心跳才等得到。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import time

import cv2
import httpx
import numpy as np
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.routing import WebSocketRoute
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from groundedcoach import contracts
from groundedcoach.api.routes import live, live_ws
from groundedcoach.errors import GCError
from groundedcoach.stream import LiveHub, LiveSettings, load_transports
from groundedcoach.stream import hub as hub_mod
from groundedcoach.stream.transports.ws_jpeg import (
    CLOSE_IDLE,
    CLOSE_NO_LIVE,
    CLOSE_NORMAL,
    CLOSE_REPLACED,
    CLOSE_TOO_BIG,
    WsJpegTransport,
    WsSettings,
    load_ws_settings,
    parse_control,
)

TEST_STATS_SEC = 0.1  # 測試裡總機的 stats 心跳 0.1 秒一則；正式是 hub.STATS_EVERY_SEC（5 秒）


@pytest.fixture(autouse=True)
def fast_stats(monkeypatch):
    monkeypatch.setattr(hub_mod, "STATS_EVERY_SEC", TEST_STATS_SEC)


def ping(t_client: float) -> str:
    return json.dumps({"type": "ping", "t_client": t_client})


def make_jpeg(i: int) -> bytes:
    """640×480、畫面上印著編號的合成 JPEG（約 20 KB）。"""
    img = np.zeros((480, 640, 3), np.uint8)
    img[:] = (i * 7 % 256, 80, 160)
    cv2.putText(img, f"{i:04d}", (60, 280), cv2.FONT_HERSHEY_SIMPLEX, 5, (255, 255, 255), 10)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


FRAMES = [make_jpeg(i) for i in range(30)]


class DecodingEngine:
    """真的解每一張拿到的幀；每解 15 張發一則 rep_counted。delay＞0 就每幀拖慢這麼多秒。"""

    def __init__(self, delay: float = 0.0) -> None:
        self.delay = delay
        self.decoded = 0
        self.shapes: set[tuple[int, ...]] = set()
        self.last = None

    async def run(self, ctx) -> None:
        while True:
            f = await ctx.next_frame()
            if f is None:
                continue
            self.shapes.add(f.as_bgr().shape)
            self.decoded += 1
            self.last = f
            if self.decoded % 15 == 0:
                ctx.emit(
                    {"type": "rep_counted", "set": 1, "count": self.decoded // 15, "timing": None}
                )
            if self.delay:
                await asyncio.sleep(self.delay)


class Phone:
    """背景收訊息，記下每則事件（含收到的時間）與關閉碼。"""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.msgs: list[dict] = []
        self.times: list[float] = []
        self.code: int | None = None
        self.reason = ""
        self.closed_at: float | None = None
        self._task = asyncio.get_running_loop().create_task(self._recv())

    async def _recv(self) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for m in self.ws:
                self.msgs.append(json.loads(m))
                self.times.append(time.monotonic())
        await self.ws.wait_closed()
        self.closed_at = time.monotonic()
        self.code, self.reason = self.ws.close_code, self.ws.close_reason or ""

    def of(self, type_: str) -> list[dict]:
        return [m for m in self.msgs if m["type"] == type_]

    async def wait(self, type_: str, n: int = 1, timeout: float = 3.0) -> dict:
        """等到收過 n 則這種事件，回第 n 則。"""
        end = time.monotonic() + timeout
        while len(self.of(type_)) < n:
            if time.monotonic() > end:
                raise AssertionError(f"no {type_} #{n}; got {[m['type'] for m in self.msgs]}")
            await asyncio.sleep(0.01)
        return self.of(type_)[n - 1]

    async def stats(self) -> dict:
        """先 ping 等 pong（後端照順序處理：pong 回來表示之前送的幀都收進去了），再等下一則心跳。"""
        await self.ping(0)
        return await self.wait("stats", len(self.of("stats")) + 1)

    async def ping(self, t_client: float) -> dict:
        n = len(self.of("pong")) + 1
        await self.ws.send(ping(t_client))
        return await self.wait("pong", n)

    async def closed(self, timeout: float = 3.0) -> tuple[int | None, str]:
        await asyncio.wait_for(asyncio.shield(self._task), timeout)
        return self.code, self.reason


@contextlib.asynccontextmanager
async def serve(hub: LiveHub):
    app = Starlette(routes=[*live.routes, *live_ws.routes])
    app.state.live_hub = hub
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    config = uvicorn.Config(app, log_level="warning", lifespan="off", timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    task = asyncio.get_running_loop().create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.01)
        yield sock.getsockname()[1]
    finally:
        await hub.aclose()
        server.should_exit = True
        await task
        sock.close()


def run(scenario, *, live_settings=None, ws_settings=None, engine=None):
    """開真的伺服器、跑 scenario(hub, ws_url, http_url)、關掉。"""

    async def go():
        transport = WsJpegTransport(ws_settings or WsSettings())
        hub = LiveHub(
            live_settings or LiveSettings(),
            transports={"ws": transport},
            engine_factory=(lambda: engine) if engine is not None else None,
        )
        async with serve(hub) as port:
            return await scenario(
                hub, f"ws://127.0.0.1:{port}/api/live/ws", f"http://127.0.0.1:{port}"
            )

    return asyncio.run(go())


def phone_url(url: str, live_id: str) -> str:
    return f"{url}?live_id={live_id}"


async def send_paced(ws, n: int, fps: float) -> float:
    """照絕對時間表每秒送 fps 張，回送完花了幾秒。"""
    t0 = time.monotonic()
    for i in range(n):
        delay = t0 + i / fps - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        await ws.send(FRAMES[i % len(FRAMES)])
    return time.monotonic() - t0


async def get_session(http: str, live_id: str) -> dict:
    async with httpx.AsyncClient() as c:
        return (await c.get(f"{http}/api/live/sessions/{live_id}")).json()


# 驗收 1 ------------------------------------------------------------------


def test_15_fps_for_10_s_every_frame_arrives_and_events_come_back_on_the_same_connection():
    engine = DecodingEngine()

    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            elapsed = await send_paced(ws, 150, 15)
            await asyncio.sleep(0.3)
            stats = await phone.stats()
            return elapsed, stats, list(phone.msgs), await get_session(http, s.live_id)

    elapsed, stats, msgs, got = run(scenario, engine=engine)
    reps = [m for m in msgs if m["type"] == "rep_counted"]
    print(
        f"[ws] 15fps sent=150 in {elapsed:.2f}s; stats={stats}; "
        f"GET stats={got['stats']}; engine decoded={engine.decoded} "
        f"shapes={engine.shapes}; rep_counted={[m['count'] for m in reps]}"
    )
    assert 9.5 <= elapsed <= 12
    assert abs(stats["received"] - 150) <= 1
    assert abs(got["stats"]["received"] - 150) <= 1
    assert msgs[0]["type"] == "hello" and msgs[0]["live_id"] == got["live_id"]
    assert engine.shapes == {(480, 640, 3)}  # 引擎拿到的是真的解出來的畫面
    assert reps and reps[-1]["count"] == engine.decoded // 15 >= 9  # 引擎的事件從同一條連線回來


# 驗收 2：三個會被擋的輸入 ------------------------------------------------------


def test_missing_wrong_or_closed_live_id_is_closed_with_4404_and_the_right_one_gets_in():
    async def scenario(hub, url, http):
        old = await hub.create("bicep_curl", "demo")
        s = await hub.create("bicep_curl", "demo")  # old 被取代、已結束
        refused = {}
        for name, target in (
            ("missing", url),
            ("empty", url + "?live_id="),
            ("wrong", phone_url(url, "not-a-real-live-id")),
            ("closed", phone_url(url, old.live_id)),
        ):
            async with connect(target, ping_interval=None) as ws:
                refused[name] = await Phone(ws).closed()
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            hello = await phone.wait("hello")
            await ws.send(FRAMES[0])
            stats = await phone.stats()
        return refused, hello, stats, s.live_id

    refused, hello, stats, live_id = run(scenario)
    print(f"[ws] refused={refused}; accepted hello={hello}; stats={stats}")
    assert {k: code for k, (code, _) in refused.items()} == dict.fromkeys(refused, CLOSE_NO_LIVE)
    assert refused["wrong"][1] == "live_not_found" and refused["closed"][1] == "live_closed"
    assert hello["live_id"] == live_id and stats["received"] == 1


def test_a_message_over_gc_ws_max_bytes_is_closed_with_1009_and_the_session_can_resume():
    limit = max(len(f) for f in FRAMES) + 1000

    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        big_jpeg = FRAMES[0][:-2] + b"\x00" * limit + b"\xff\xd9"
        async with connect(phone_url(url, s.live_id), ping_interval=None, max_size=None) as ws:
            phone = Phone(ws)
            await ws.send(FRAMES[0])
            before = await phone.stats()
            await ws.send(big_jpeg)
            binary = await phone.closed()
        state = s.state
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            hello = await phone.wait("hello")
            await ws.send(json.dumps({"type": "ping", "pad": "x" * limit}))
            text = await phone.closed()
        return before, binary, state, hello, text, s.frames_received

    before, binary, state, hello, text, received = run(
        scenario, ws_settings=WsSettings(max_bytes=limit)
    )
    print(
        f"[ws] max_bytes={limit}; ok frame stats={before}; binary over → {binary}; text over → {text}"
    )
    assert before["received"] == 1
    assert binary[0] == CLOSE_TOO_BIG and text[0] == CLOSE_TOO_BIG
    assert state == "disconnected" and hello["resumed"] is True  # 被關的是連線，不是這一場
    assert received == 1  # 太大的那張沒進總機


BAD_TEXT = [
    "not json",
    json.dumps({"type": "bogus"}),
    json.dumps({"type": []}),
    json.dumps({"type": {}}),
    "[" * 100_000,  # 巢狀太深：json.loads 丟 RecursionError
    json.dumps({"type": "ping"}),  # C1f：ping 要帶 t_client
    json.dumps({"type": "ping", "t_client": -1}),
    json.dumps({"type": "ping", "t_client": "12"}),
    json.dumps({"type": "ping", "t_client": True}),
    json.dumps({"type": "ping", "t_client": 1, "extra": 1}),
    json.dumps({"type": "end_set", "now": True}),
]
GOOD_CONTROLS = [
    {"type": "ping", "t_client": 0},
    {"type": "ping", "t_client": 12.5},
    {"type": "ping", "t_client": 10**400},
    {"type": "end_set"},
]


def test_non_jpeg_binary_gets_an_error_event_is_dropped_and_the_connection_stays():
    png = cv2.imencode(".png", np.zeros((8, 8, 3), np.uint8))[1].tobytes()
    bad = [b"not a jpeg", png, FRAMES[0][:-10], b""]

    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            for b in bad:
                await ws.send(b)
            errors = [await phone.wait("error", n) for n in range(1, len(bad) + 1)]
            await ws.send(FRAMES[1])
            for text in BAD_TEXT:
                await ws.send(text)
            await ws.send(json.dumps({"type": "end_set"}))
            pong = await phone.ping(12.5)
            stats = await phone.stats()
            text_errors = phone.of("error")[len(bad) :]
            still_open = phone.code is None
        return errors, stats, text_errors, still_open, s.controls.get_nowait(), pong

    errors, stats, text_errors, still_open, control, pong = run(scenario)
    print(
        f"[ws] bad binary → {[e['code'] for e in errors]}; bad text → "
        f"{[e['code'] for e in text_errors]}; then pong={pong}; stats={stats}; open={still_open}"
    )
    assert [e["code"] for e in errors] == ["bad_frame"] * len(bad)
    assert stats["received"] == 1  # 只有正常的 JPEG 進得去
    assert still_open
    assert [e["code"] for e in text_errors] == ["bad_message"] * len(BAD_TEXT)
    assert control == {"type": "end_set"}  # 控制訊息轉給引擎
    assert pong["t_client"] == 12.5


# 驗收 3：不堆積 --------------------------------------------------------------


def test_flooding_30_fps_into_a_200_ms_engine_keeps_at_most_one_frame_and_reports_dropped():
    engine = DecodingEngine(delay=0.2)

    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        peak = 0
        sampling = True

        async def sample():
            nonlocal peak
            while sampling:
                peak = max(peak, len(s.slot))
                await asyncio.sleep(0.002)

        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            sampler = asyncio.get_running_loop().create_task(sample())
            elapsed = await send_paced(ws, 90, 30)
            await asyncio.sleep(0.5)
            sampling = False
            await sampler
            stats = await phone.stats()
            newest = s.ring.frames()[-1].t_recv
        return elapsed, peak, stats, s.slot.dropped, newest

    elapsed, peak, stats, slot_dropped, newest = run(
        scenario, ws_settings=WsSettings(max_fps=1000), engine=engine
    )
    print(
        f"[ws] 30fps sent=90 in {elapsed:.2f}s; engine 200ms/frame decoded={engine.decoded}; "
        f"slot peak={peak}; stats={stats}; slot dropped={slot_dropped}"
    )
    assert peak <= 1
    assert stats["received"] == 90 and stats["dropped"] == slot_dropped > 0  # dropped＝被蓋掉的
    assert engine.decoded <= 25  # 每秒約 5 張，沒有排隊補做
    assert engine.last.t_recv == newest  # 引擎最後拿到的是最新那張


def test_frames_over_gc_ws_max_fps_are_dropped_not_queued():
    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            t0 = time.monotonic()
            for f in FRAMES:  # 30 張一口氣送
                await ws.send(f)
            stats = await phone.stats()
            over = hub.transports["ws"]._links[s.live_id].over_fps
            return stats, time.monotonic() - t0, over

    stats, burst, over = run(scenario, ws_settings=WsSettings(max_fps=10))
    print(f"[ws] max_fps=10, burst of 30 in {burst:.3f}s → {stats}; over_fps={over}")
    assert 10 <= stats["received"] <= 10 * (int(burst) + 1)  # 一秒內送完就剛好 10 張
    assert over == 30 - stats["received"]  # 其餘的在傳輸就丟了，沒進總機
    assert stats["dropped"] <= stats["received"]  # C1f：dropped 只算進了總機又被蓋掉的


# 驗收 4：心跳與閒置 ------------------------------------------------------------


def test_server_sends_heartbeats_and_closes_a_silent_client_after_gc_ws_idle_sec():
    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            t_silent = time.monotonic()
            for _ in range(6):  # 1.5 秒內每 0.25 秒送一次 ping：不會被關
                await asyncio.sleep(0.25 - (time.monotonic() - t_silent))
                await ws.send(ping(time.time() * 1000))
                t_silent = time.monotonic()  # 最後一次送訊息的時間
            open_while_talking = phone.code is None
            code, reason = await phone.closed()
            beats = sum(
                1
                for m, t in zip(phone.msgs, phone.times, strict=True)
                if m["type"] == "stats" and t > t_silent + 0.05
            )
            silence = phone.closed_at - t_silent
        return open_while_talking, code, reason, silence, beats, s.state

    talking, code, reason, silence, beats, state = run(
        scenario, ws_settings=WsSettings(idle_sec=0.6)
    )
    print(
        f"[ws] idle_sec=0.6: open while pinging={talking}; silent {silence:.2f}s → {code} {reason}; "
        f"heartbeats while silent={beats}"
    )
    assert talking
    assert code == CLOSE_IDLE and 0.55 <= silence < 1.5
    assert beats >= 2  # 手機沒說話時，總機照樣送 stats 心跳
    assert state == "disconnected"  # 只關連線，這一場還能續接


# 驗收 5：續接 ---------------------------------------------------------------


def test_reconnecting_with_the_same_live_id_within_resume_sec_keeps_counting():
    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            await send_paced(ws, 20, 15)
            first = await phone.stats()
            msgs1 = phone.msgs
        await asyncio.sleep(0.1)
        detached = (await get_session(http, s.live_id))["state"]
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            phone = Phone(ws)
            hello = await phone.wait("hello")
            await send_paced(ws, 20, 15)
            second = await phone.stats()
            msgs2 = phone.msgs
        got = await get_session(http, s.live_id)
        await asyncio.sleep(1.2)  # 超過續接時間
        async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
            late = await Phone(ws).closed()
        return first, detached, hello, second, got, late, msgs1, msgs2

    first, detached, hello, second, got, late, msgs1, msgs2 = run(
        scenario, live_settings=LiveSettings(resume_sec=0.8)
    )
    seqs = [m["seq"] for m in msgs1 + msgs2]
    ts = [m["t"] for m in msgs1 + msgs2]
    print(
        f"[ws] first conn stats={first}; state after drop={detached}; hello={hello}; "
        f"second conn stats={second}; GET stats={got['stats']}; late resume → {late}"
    )
    assert first["received"] == 20 and detached == "disconnected"
    assert hello["resumed"] is True
    assert second["received"] == 40 and got["stats"]["received"] == 40  # 接著往上加，不歸零
    assert late == (CLOSE_NO_LIVE, "live_closed")
    # C1f：seq 續接後接著編（斷線時送了沒收到的可以跳號）、t 不倒退
    assert seqs == sorted(set(seqs)) and msgs2[0]["seq"] > msgs1[-1]["seq"]
    assert ts == sorted(ts)


# 總機關掉這一場、同一個 live_id 被新連線接走 ---------------------------------------


def test_new_connection_replaces_the_old_one_and_a_superseded_session_sends_closed_then_1000():
    async def scenario(hub, url, http):
        s = await hub.create("bicep_curl", "demo")
        async with connect(phone_url(url, s.live_id), ping_interval=None) as a:
            pa = Phone(a)
            await pa.wait("hello")
            async with connect(phone_url(url, s.live_id), ping_interval=None) as b:
                pb = Phone(b)
                hello_b = await pb.wait("hello")
                replaced = await pa.closed()
                old_last = pa.msgs[-1]
                old_closed = len(pa.of("closed"))
                await hub.create("bicep_curl", "demo")
                ended = await pb.closed()
                last = pb.msgs[-1]
        return replaced, hello_b, ended, last, old_last, old_closed

    replaced, hello_b, ended, last, old_last, old_closed = run(scenario)
    print(f"[ws] old conn → {replaced}; new conn hello={hello_b}; superseded → {last} then {ended}")
    assert replaced == (CLOSE_REPLACED, "replaced") and hello_b["resumed"] is True
    # C1f：被接走的舊連線先收到 closed（superseded），再用 4409 關；closed 只有總機送的那一則
    assert (old_last["type"], old_last["reason"]) == ("closed", "superseded")
    assert old_closed == 1
    assert (last["type"], last["reason"], set(last)) == (
        "closed",
        "superseded",
        {"type", "reason", "seq", "t"},
    )
    assert ended == (CLOSE_NORMAL, "superseded")


# C1f：pong 帶回 t_client、每則下行訊息帶 seq 和 t ---------------------------------------


async def _talk(hub, url) -> list[dict]:
    """接上、ping 三次、送一則壞的二進位和一則壞的文字、等一則心跳，最後這一場被取代。"""
    s = await hub.create("bicep_curl", "demo")
    await asyncio.sleep(0.3)  # 建立到接上中間隔一段
    async with connect(phone_url(url, s.live_id), ping_interval=None) as ws:
        phone = Phone(ws)
        await phone.wait("hello")
        for t in PING_TIMES:
            await phone.ping(t)
        await ws.send(b"not a jpeg")
        await ws.send("not json")
        await phone.wait("error", 2)
        await phone.stats()
        await hub.create("bicep_curl", "demo")
        await phone.closed()
        assert phone.msgs[-1]["seq"] == s.seq  # 號碼就是總機蓋的，傳輸沒有再蓋一次
        return list(phone.msgs)


PING_TIMES = [0, 1733900000123.5, 42, 10**400]  # 很大的整數也照合約（number ≥ 0）帶回


def test_ping_gets_pong_with_t_client_and_every_message_has_seq_and_t():
    msgs = run(lambda hub, url, http: _talk(hub, url))
    pongs = [m for m in msgs if m["type"] == "pong"]
    print(f"[ws] pongs={pongs}; seq={[m['seq'] for m in msgs]}; types={[m['type'] for m in msgs]}")
    assert [p["t_client"] for p in pongs] == [
        *PING_TIMES,
        0,
    ]  # 原樣帶回（最後的 0 是 stats() 送的）
    assert [m["seq"] for m in msgs] == list(range(1, len(msgs) + 1))  # 同一條連線不跳號
    ts = [m["t"] for m in msgs]
    assert ts == sorted(ts) and ts[0] >= 0 and all(isinstance(t, float) for t in ts)
    assert ts[-1] < 10  # 從這一場起算的秒數，不是開機以來的 monotonic
    assert ts[0] >= 0.3  # 從建立場次起算（建立後隔 0.3 秒才接上），不是從接上起算
    assert {m["type"] for m in msgs} == {"hello", "pong", "error", "stats", "closed"}
    assert msgs[-1]["type"] == "closed"


def test_transport_messages_match_the_c1f_live_event_schema():
    if not contracts.has_schema("live_event"):
        pytest.skip("C1f（ROY-623）還沒合併到 main：合約匯出 live_event 後再驗")
    msgs = run(lambda hub, url, http: _talk(hub, url))
    # 經這條連線送出的全部：總機的 hello、pong、stats、closed，和傳輸交給總機的 error
    problems = {f"{m['type']}#{m['seq']}": contracts.validate("live_event", m) for m in msgs}
    print(f"[ws] C1f live_event check: {len(msgs)} messages, problems={problems}")
    assert not any(problems.values()), problems
    assert {m["type"] for m in msgs} == {"hello", "pong", "stats", "error", "closed"}


def test_parse_control_takes_exactly_what_the_c1f_live_control_schema_takes():
    if not contracts.has_schema("live_control"):
        pytest.skip("C1f（ROY-623）還沒合併到 main：合約匯出 LiveControl 後再驗")
    samples = [json.dumps(c) for c in GOOD_CONTROLS] + BAD_TEXT
    for text in samples:
        try:
            obj = json.loads(text)
        except (ValueError, RecursionError):
            continue
        ok_by_schema = not contracts.validate("live_control", obj)
        assert (parse_control(text) is not None) == ok_by_schema, text[:80]


# 接口與設定 ----------------------------------------------------------------


def test_transport_file_is_picked_up_and_the_route_is_marked_live_id():
    assert isinstance(load_transports()["ws"], WsJpegTransport)
    (route,) = live_ws.routes
    assert isinstance(route, WebSocketRoute) and route.path == "/api/live/ws"
    assert route.endpoint.gc_auth == "live_id"


def test_d1e_route_discovery_registers_the_ws_route():
    app_mod = pytest.importorskip(
        "groundedcoach.api.app", reason="D1e（ROY-682）還沒合併到 main：路由自動註冊合併後再驗"
    )
    assert "/api/live/ws" in [getattr(r, "path", None) for r in app_mod.discover_routes()]


def test_ws_settings_come_from_env_and_bad_values_refuse_to_start(monkeypatch):
    for name in ("GC_WS_MAX_BYTES", "GC_WS_IDLE_SEC", "GC_WS_MAX_FPS"):
        monkeypatch.delenv(name, raising=False)
    assert load_ws_settings() == WsSettings(max_bytes=524_288, idle_sec=30.0, max_fps=20)
    monkeypatch.setenv("GC_WS_MAX_BYTES", "1000")
    monkeypatch.setenv("GC_WS_IDLE_SEC", "2.5")
    monkeypatch.setenv("GC_WS_MAX_FPS", "12")
    assert load_ws_settings() == WsSettings(max_bytes=1000, idle_sec=2.5, max_fps=12)
    for name, value in (
        ("GC_WS_MAX_FPS", "abc"),
        ("GC_WS_MAX_FPS", "1.5"),
        ("GC_WS_IDLE_SEC", "0"),
    ):
        monkeypatch.setenv(name, value)
        with pytest.raises(GCError, match=name):
            load_ws_settings()
        monkeypatch.setenv(name, "5")
