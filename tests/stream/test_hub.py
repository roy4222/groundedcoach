"""即時總機（ROY-619 驗收 2、3、5、6、7，與 C1f 的 seq、t、hello）。

全部真的等待，不改內部狀態來製造事件。C1f 的 JSON Schema 在 repo 裡時，事件與場次狀態都拿它驗。
"""

from __future__ import annotations

import asyncio
import json
import time

import cv2
import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.stream import Frame, LiveError, LiveHub, LiveSettings, load_transports
from groundedcoach.stream import hub as hub_mod

JPEG = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))[1].tobytes()
C1F_SCHEMA = REPO_ROOT / "contracts" / "schema" / "live_event.schema.json"


def frame() -> Frame:
    return Frame(time.monotonic(), jpeg=JPEG)


def settings(**kw) -> LiveSettings:
    base = {"stall_sec": 0.3, "idle_close_sec": 1.0, "resume_sec": 0.6}
    return LiveSettings(**{**base, **kw})


class FakeTransport:
    def __init__(self, name: str = "ws") -> None:
        self.name = name
        self.closed: list[str] = []

    async def close(self, live_id: str) -> None:
        self.closed.append(live_id)


def two_transports() -> dict:
    return {"ws": FakeTransport("ws"), "webrtc": FakeTransport("webrtc")}


class CountEngine:
    """測試用計數引擎：每拿到一幀算一下（C1f 的 rep_counted）；手機送 end_set 就收這一組。"""

    def __init__(self) -> None:
        self.set, self.count = 1, 0

    async def run(self, ctx) -> None:
        while True:
            if not ctx.controls.empty() and (await ctx.controls.get())["type"] == "end_set":
                ctx.emit(
                    {
                        "type": "set_end",
                        "set": self.set,
                        "count": self.count,
                        "session_id": f"live-{self.set}",
                        "reason": "end_set",
                        "cues_suppressed": [],
                    }
                )
                self.set, self.count = self.set + 1, 0
            if await ctx.next_frame(timeout=0.05) is not None:
                self.count += 1
                ctx.emit(
                    {"type": "rep_counted", "set": self.set, "count": self.count, "timing": None}
                )


async def collect(h, stop: str | None = None, timeout: float = 3.0) -> list[tuple[float, dict]]:
    """收事件直到 stop 型別、事件流結束或逾時；每則附收到的時間。"""
    out: list[tuple[float, dict]] = []

    async def run() -> None:
        async for ev in h.events():
            out.append((time.monotonic(), ev))
            if ev["type"] == stop:
                return

    try:
        await asyncio.wait_for(run(), timeout)
    except asyncio.TimeoutError:
        pass
    return out


def types(evs) -> list[str]:
    return [ev["type"] for _, ev in evs]


async def push_paced(h, n: int, gap: float = 0.1) -> None:
    for _ in range(n):
        h.push(frame())
        await asyncio.sleep(gap)


def test_second_create_closes_the_first_with_superseded():
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(), transports={"ws": t})
        s1 = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s1.live_id, "ws")
        s2 = await hub.create("squat", "demo")
        evs = await collect(h1)  # 事件流在 closed 之後自己結束
        out = (evs, t.closed, s1.state, hub.current is s2, h1.push(frame()))
        await hub.aclose()
        return s1, out

    s1, (evs, closed, state, s2_current, pushed) = asyncio.run(go())
    assert types(evs) == ["hello", "closed"]
    assert evs[-1][1]["reason"] == "superseded" and evs[-1][1]["seq"] == 2
    assert closed == [s1.live_id]  # 舊的那一場的傳輸被叫去關連線
    assert state == "closed" and s2_current
    assert pushed is False  # 被關掉的把手不再收幀
    assert s1.public()["closed_reason"] == "superseded"


def test_attach_refuses_unknown_and_expired_live_id_and_accepts_a_fresh_one():
    async def go():
        hub = LiveHub(settings(idle_close_sec=0.5), transports={"ws": FakeTransport()})
        with pytest.raises(LiveError) as unknown:
            await hub.attach("no-such-live-id", "ws")
        old = await hub.create("bicep_curl", "demo")
        await asyncio.sleep(0.8)  # 從沒接上：過了 GC_LIVE_IDLE_CLOSE_SEC 就過期
        with pytest.raises(LiveError) as expired:
            await hub.attach(old.live_id, "ws")
        fresh = await hub.create("bicep_curl", "demo")
        with pytest.raises(LiveError) as bad_transport:
            await hub.attach(fresh.live_id, "carrier-pigeon")
        h = await hub.attach(fresh.live_id, "ws")
        hello = (await collect(h, stop="hello"))[0][1]
        await hub.aclose()
        return unknown.value, expired.value, old, bad_transport.value, hello, fresh.live_id

    unknown, expired, old, bad_transport, hello, fresh_id = asyncio.run(go())
    assert unknown.code == "live_not_found"
    assert expired.code == "live_closed" and "expired" in str(expired)
    assert old.state == "closed" and old.close_reason == "expired"
    assert bad_transport.code == "unknown_transport"
    assert hello == {
        "type": "hello",
        "seq": 1,
        "t": hello["t"],
        "live_id": fresh_id,
        "exercise": "bicep_curl",
        "transport": "ws",
        "resumed": False,
        "set": 1,
        "count": 0,
        "schema_version": "1.1",
    }
    assert 0 <= hello["t"] < 0.5


def test_stalled_after_stall_sec_then_closed_after_idle_close_sec():
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(stall_sec=0.3, idle_close_sec=1.0), transports={"ws": t})
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        for i in range(3):
            if i:
                await asyncio.sleep(0.03)
            h.push(frame())
        t_last = time.monotonic()  # 最後一幀；之後不再送
        evs = await collect(h, stop="closed", timeout=3)
        for _ in range(100):  # closed 先送進事件流，總機收尾時才叫傳輸關連線
            if t.closed:
                break
            await asyncio.sleep(0.01)
        return t_last, evs, s, list(t.closed)

    t_last, evs, s, closed = asyncio.run(go())
    assert types(evs) == ["hello", "stalled", "closed"]
    stalled_at, closed_at = evs[1][0] - t_last, evs[2][0] - t_last
    assert 0.3 <= stalled_at < 0.8  # 不早於 GC_LIVE_STALL_SEC，也在 idle 之前
    assert 1.0 <= closed_at < 1.8  # 不早於 GC_LIVE_IDLE_CLOSE_SEC
    assert evs[1][1]["idle_sec"] >= 0.3
    assert evs[2][1]["reason"] == "idle"
    assert s.state == "closed" and closed == [s.live_id]


def test_frames_after_a_stall_bring_the_session_back_to_live():
    async def go():
        hub = LiveHub(
            settings(stall_sec=0.2, idle_close_sec=3.0), transports={"ws": FakeTransport()}
        )
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        await asyncio.sleep(0.4)
        before = s.state
        h.push(frame())
        after = s.state
        await asyncio.sleep(0.4)  # 又停了 → 再發一次 stalled
        evs = await collect(h, timeout=0.2)
        await hub.aclose()
        return before, after, evs

    before, after, evs = asyncio.run(go())
    assert (before, after) == ("stalled", "live")
    assert types(evs) == ["hello", "stalled", "stalled"]


def test_resume_on_another_transport_keeps_engine_state_and_seq_and_late_resume_is_refused():
    async def go():
        hub = LiveHub(
            settings(resume_sec=0.6, idle_close_sec=5.0),
            transports=two_transports(),
            engine_factory=CountEngine,  # 每一場新建一個引擎
        )
        s = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s.live_id, "ws")
        await push_paced(h1, 3)
        await h1.detach()
        first = await collect(h1, timeout=0.5)
        disconnected, public_off = s.state, s.public()
        await asyncio.sleep(0.3)  # 在 GC_LIVE_RESUME_SEC 內，改走 WebRTC 接回
        h2 = await hub.attach(s.live_id, "webrtc")
        await push_paced(h2, 2)
        await h2.detach()
        second = await collect(h2, timeout=0.5)
        await asyncio.sleep(0.9)  # 超過 GC_LIVE_RESUME_SEC
        with pytest.raises(LiveError) as late:
            await hub.attach(s.live_id, "ws")
        return first, disconnected, public_off, second, late.value, s

    first, disconnected, public_off, second, late, s = asyncio.run(go())
    assert [ev["count"] for _, ev in first if ev["type"] == "rep_counted"] == [1, 2, 3]
    assert disconnected == "disconnected" and public_off["transport"] == "ws"
    hello = second[0][1]
    assert hello["type"] == "hello" and hello["resumed"] is True and hello["transport"] == "webrtc"
    assert (hello["set"], hello["count"]) == (1, 3)  # 續接帶目前的值
    assert [ev["count"] for _, ev in second if ev["type"] == "rep_counted"] == [4, 5]  # 不歸零
    seqs = [ev["seq"] for _, ev in first + second]
    assert seqs == list(range(1, len(seqs) + 1))  # 換傳輸也接著編，不重來
    ts = [ev["t"] for _, ev in first + second]
    assert ts == sorted(ts)
    assert late.code == "live_closed" and s.close_reason == "idle"


def test_events_while_disconnected_are_not_resent_but_use_up_their_seq():
    async def go():
        hub = LiveHub(settings(stall_sec=0.2, idle_close_sec=5.0), transports=two_transports())
        s = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s.live_id, "ws")
        await h1.detach()
        s.emit({"type": "rep_counted", "set": 1, "count": 1, "timing": None})  # 引擎在斷線時發的
        h2 = await hub.attach(s.live_id, "webrtc")
        evs = await collect(h2, timeout=0.1)
        await hub.aclose()
        return [ev for _, ev in await collect(h1, timeout=0.1)], [ev for _, ev in evs]

    first, second = asyncio.run(go())
    assert [(e["type"], e["seq"]) for e in first] == [("hello", 1)]
    assert [(e["type"], e["seq"]) for e in second] == [("hello", 3)]  # 2 沒補送、跳號
    assert (second[0]["set"], second[0]["count"]) == (1, 1)


def test_ping_gets_pong_end_set_reaches_the_engine_and_bad_controls_get_bad_message():
    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=CountEngine)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        await push_paced(h, 2)
        h.control({"type": "ping", "t_client": 1234.5})
        for bad in (
            {"type": "ping"},
            {"type": "set_end"},
            "not a dict",
            {"type": "ping", "t_client": True},
        ):
            h.control(bad)
        h.emit({"type": "error", "code": "bad_frame", "message": "binary message is not a JPEG"})
        h.control({"type": "end_set"})
        evs = await collect(h, stop="set_end", timeout=1)
        public = s.public()
        await hub.aclose()
        return [ev for _, ev in evs], public

    evs, public = asyncio.run(go())
    assert [e["type"] for e in evs] == (
        ["hello", "rep_counted", "rep_counted", "pong"] + ["error"] * 5 + ["set_end"]
    )
    assert evs[3]["t_client"] == 1234.5
    assert [e["code"] for e in evs[4:9]] == ["bad_message"] * 4 + ["bad_frame"]
    assert [e["seq"] for e in evs] == list(range(1, len(evs) + 1))  # 傳輸的事件也是總機蓋號
    assert (evs[-1]["set"], evs[-1]["count"]) == (1, 2)
    assert (public["set"], public["count"]) == (2, 0)  # 一組結束後 set 加 1、count 歸零


def test_ping_with_a_huge_integer_t_client_gets_pong_not_a_crash():
    """C1f 只要求 t_client 是 ≥ 0 的數字；轉不成 float 的大整數也照樣帶回（ROY-649 傳輸會交進來）。"""

    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()})
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        h.control({"type": "ping", "t_client": 10**400})
        h.control({"type": "ping", "t_client": -(10**400)})
        evs = await collect(h, timeout=0.2)
        await hub.aclose()
        return [ev for _, ev in evs]

    evs = asyncio.run(go())
    assert [e["type"] for e in evs[:3]] == ["hello", "pong", "error"]
    assert evs[1]["t_client"] == 10**400 and evs[2]["code"] == "bad_message"


def test_stats_heartbeat_comes_from_the_hub(monkeypatch):
    monkeypatch.setattr(hub_mod, "STATS_EVERY_SEC", 0.25)

    async def go():
        hub = LiveHub(
            settings(stall_sec=2.0, idle_close_sec=5.0), transports={"ws": FakeTransport()}
        )
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        await push_paced(h, 8, gap=0.1)
        evs = await collect(h, timeout=0.05)
        await hub.aclose()
        return [ev for _, ev in evs]

    stats = [e for e in asyncio.run(go()) if e["type"] == "stats"]
    assert 2 <= len(stats) <= 4  # 0.8 秒、每 0.25 秒一則
    assert set(stats[-1]) == {"type", "seq", "t", "received", "dropped", "fps"}
    assert stats[-1]["received"] >= 5 and stats[-1]["dropped"] <= stats[-1]["received"]


def test_new_attach_sends_superseded_to_the_old_handle_and_ends_it():
    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=CountEngine)
        s = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s.live_id, "ws")
        h2 = await hub.attach(s.live_id, "ws")  # 同一場的新連線先關舊的
        old = await collect(h1, timeout=0.5)
        new = await collect(h2, timeout=0.1)
        await hub.aclose()
        return old, h1.push(frame()), new

    old, pushed_old, new = asyncio.run(go())
    assert types(old) == ["hello", "closed"]  # 舊的收到 superseded 後結束事件流
    assert old[1][1]["reason"] == "superseded" and old[1][1]["seq"] == 2
    assert pushed_old is False
    assert types(new) == ["hello"] and new[0][1]["resumed"] is True and new[0][1]["seq"] == 3


class FinishEngine:
    """C1f：場次結束時這一組有算到就照 set_end 收尾（reason closed）。取消路上同步 emit，再丟回取消。"""

    def __init__(self, linger: float = 0.0) -> None:
        self.count, self.linger = 0, linger

    async def run(self, ctx) -> None:
        try:
            while True:
                if await ctx.next_frame() is not None:
                    self.count += 1
                    ctx.emit({"type": "rep_counted", "set": 1, "count": self.count, "timing": None})
        except asyncio.CancelledError:
            await asyncio.sleep(self.linger)  # 收尾要一點時間（例：存檔）
            if self.count:
                end = {"set": 1, "count": self.count, "session_id": "live-1", "reason": "closed"}
                ctx.emit({"type": "set_end", **end, "cues_suppressed": []})
            raise


@pytest.mark.parametrize("how", ["stopped", "superseded"])
def test_closing_lets_the_engine_finish_the_set_before_closed(how):
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(), transports={"ws": t}, engine_factory=lambda: FinishEngine(0.2))
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        await push_paced(h, 3, gap=0.05)
        start = time.monotonic()
        if how == "stopped":
            closing = asyncio.ensure_future(hub.close(s.live_id, "stopped"))  # DELETE
        else:
            closing = asyncio.ensure_future(hub.create("bicep_curl", "demo"))
        await asyncio.sleep(0.05)
        try:  # 收尾中不能再接上
            await hub.attach(s.live_id, "ws")
            refused = None
        except LiveError as e:
            refused = e.code
        await closing
        out = (await collect(h), refused, s.state, t.closed, time.monotonic() - start)
        await hub.aclose()
        return out

    evs, refused, state, transport_closed, took = asyncio.run(go())
    assert types(evs) == ["hello", "rep_counted", "rep_counted", "rep_counted", "set_end", "closed"]
    assert evs[-2][1]["reason"] == "closed" and evs[-2][1]["count"] == 3
    assert evs[-1][1]["reason"] == how
    assert [ev["seq"] for _, ev in evs] == [1, 2, 3, 4, 5, 6]
    assert refused == "live_closed" and state == "closed" and transport_closed
    assert 0.2 <= took < 1.0


def test_an_engine_that_ignores_cancel_is_cut_off_after_CLEANUP_SEC(monkeypatch):
    monkeypatch.setattr(hub_mod, "CLEANUP_SEC", 0.2)

    class Stubborn:
        async def run(self, ctx) -> None:
            while True:
                try:
                    await ctx.next_frame()
                except asyncio.CancelledError:
                    pass  # 吞掉取消、繼續跑

    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=Stubborn)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        start = time.monotonic()
        await hub.close(s.live_id, "stopped")
        took = time.monotonic() - start
        out = (await collect(h, timeout=0.5), s.state, took)
        await hub.aclose()
        return out

    evs, state, took = asyncio.run(go())
    assert types(evs) == ["hello", "closed"]  # 沒有多一則 engine_error
    assert state == "closed" and took < 1.0


def test_close_still_happens_when_the_caller_is_cancelled():
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(), transports={"ws": t}, engine_factory=lambda: FinishEngine(0.3))
        s = await hub.create("bicep_curl", "demo")
        await hub.attach(s.live_id, "ws")
        caller = asyncio.ensure_future(hub.close(s.live_id, "stopped"))
        await asyncio.sleep(0.05)
        caller.cancel()  # 例：DELETE 的連線斷了
        await asyncio.gather(caller, return_exceptions=True)
        for _ in range(50):
            if t.closed:
                break
            await asyncio.sleep(0.02)
        out = (s.state, s.close_reason, t.closed, hub.current)
        await hub.aclose()
        return s, out

    s, (state, reason, closed, current) = asyncio.run(go())
    assert (state, reason, current) == ("closed", "stopped", None)
    assert closed == [s.live_id]


def test_engine_error_unknown_event_or_engine_return_closes_with_error():
    class Boom:
        async def run(self, ctx) -> None:
            await ctx.next_frame()
            ctx.emit({"type": "made_up_event"})

    class Quits:
        async def run(self, ctx) -> None:
            await ctx.next_frame()

    async def go(engine):
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=engine)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        h.push(frame())
        return [ev for _, ev in await collect(h, stop="closed", timeout=1)], s

    for engine, words in ((Boom, "made_up_event"), (Quits, "engine stopped")):
        evs, s = asyncio.run(go(engine))
        assert [e["type"] for e in evs] == ["hello", "error", "closed"]
        assert evs[1]["code"] == "engine_error" and words in evs[1]["message"]
        assert evs[2]["reason"] == "error" and s.close_reason == "error"


def test_GC_LIVE_ENGINE_module_path_picks_the_engine(tmp_path, monkeypatch):
    (tmp_path / "gc_test_engine_619.py").write_text(
        "class E:\n"
        "    async def run(self, ctx):\n"
        "        await ctx.next_frame()\n"
        "        ctx.emit({'type': 'rep_counted', 'set': 1, 'count': 1, 'timing': None})\n"
        "        await ctx.next_frame()\n"
        "\n"
        "def make_engine():\n"
        "    return E()\n",
        encoding="utf-8",
    )
    (tmp_path / "gc_test_no_factory_619.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setenv("GC_LIVE_ENGINE", "gc_test_engine_619")

    async def go():
        from groundedcoach.stream import load_live_settings

        hub = LiveHub(load_live_settings(), transports={"ws": FakeTransport()})
        s = await hub.create("squat", "demo")
        h = await hub.attach(s.live_id, "ws")
        h.push(frame())
        evs = await collect(h, stop="rep_counted", timeout=1)
        await hub.aclose()
        return evs

    ev = asyncio.run(go())[-1][1]
    assert (ev["type"], ev["set"], ev["count"], ev["seq"]) == ("rep_counted", 1, 1, 2)
    for bad in ("gc_test_no_such_module_619", "gc_test_no_factory_619"):
        with pytest.raises(GCError, match="GC_LIVE_ENGINE"):
            LiveHub(LiveSettings(engine=bad), transports={})


def test_dropping_a_transport_file_in_the_folder_registers_it(tmp_path):
    (tmp_path / "pigeon.py").write_text(
        "class Pigeon:\n"
        "    name = 'pigeon'\n"
        "    def __init__(self):\n"
        "        self.closed = []\n"
        "    async def close(self, live_id):\n"
        "        self.closed.append(live_id)\n"
        "\n"
        "def make_transport():\n"
        "    return Pigeon()\n",
        encoding="utf-8",
    )
    (tmp_path / "_helpers.py").write_text("raise RuntimeError('underscore files are skipped')\n")
    found = load_transports(tmp_path)
    assert list(found) == ["pigeon"]

    async def go():
        hub = LiveHub(settings(), transports=found)
        s = await hub.create("bicep_curl", "demo")
        await hub.attach(s.live_id, "pigeon")
        await hub.close(s.live_id)
        return s.live_id

    live_id = asyncio.run(go())
    assert found["pigeon"].closed == [live_id]
    assert isinstance(load_transports(), dict)  # 預設掃 stream/transports/（D7b2、D7b3 會放檔）


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"a.py": "x = 1\n"}, "make_transport"),
        ({"a.py": "def make_transport():\n    return object()\n"}, "LiveTransport"),
        (
            {
                n: "class T:\n    name = 'same'\n    async def close(self, i): pass\n"
                "def make_transport():\n    return T()\n"
                for n in ("a.py", "b.py")
            },
            "already used",
        ),
    ],
)
def test_bad_transport_files_are_refused(tmp_path, files, message):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    with pytest.raises(GCError, match=message):
        load_transports(tmp_path)


@pytest.mark.parametrize(
    ("env", "value"),
    [("GC_LIVE_STALL_SEC", "soon"), ("GC_LIVE_RESUME_SEC", "0"), ("GC_LIVE_IDLE_CLOSE_SEC", "2")],
)
def test_bad_live_settings_are_refused(monkeypatch, env, value):
    from groundedcoach.stream import load_live_settings

    monkeypatch.setenv(env, value)
    with pytest.raises(GCError, match="GC_LIVE_"):
        load_live_settings()


def test_transport_close_that_waits_for_its_own_detach_does_not_hang():
    class DrainingTransport:
        """照介面做的傳輸：close 時等送事件的迴圈把 closed 送完、detach 後才回。"""

        name = "ws"

        def __init__(self) -> None:
            self.loops: dict[str, asyncio.Task] = {}
            self.sent: list[dict] = []

        def serve(self, h) -> None:
            async def loop():
                try:
                    async for ev in h.events():
                        self.sent.append(ev)
                finally:
                    await h.detach()

            self.loops[h.session.live_id] = asyncio.create_task(loop())

        async def close(self, live_id: str) -> None:
            await self.loops[live_id]

    async def go():
        t = DrainingTransport()
        hub = LiveHub(settings(), transports={"ws": t})
        s1 = await hub.create("bicep_curl", "demo")
        t.serve(await hub.attach(s1.live_id, "ws"))
        s2 = await asyncio.wait_for(hub.create("bicep_curl", "demo"), 1)  # 舊的被取代
        t.serve(await hub.attach(s2.live_id, "ws"))
        await asyncio.wait_for(hub.close(s2.live_id), 1)  # DELETE
        return [ev["type"] for ev in t.sent], s1.close_reason, s2.close_reason

    sent, r1, r2 = asyncio.run(go())
    assert sent == ["hello", "closed", "hello", "closed"]
    assert (r1, r2) == ("superseded", "stopped")


def test_a_create_that_fails_leaves_the_running_session_alone():
    made: list[CountEngine] = []

    def factory():
        if made:
            raise GCError("model file missing")
        made.append(CountEngine())
        return made[0]

    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=factory)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        with pytest.raises(GCError):
            await hub.create("bicep_curl", "demo")
        h.push(frame())
        evs = await collect(h, stop="rep_counted", timeout=1)
        current, state = hub.current, s.state
        await hub.aclose()
        return s, current, state, evs

    s, current, state, evs = asyncio.run(go())
    assert current is s and state == "live"
    assert types(evs) == ["hello", "rep_counted"]


def test_engine_sees_the_same_counts_as_GET():
    seen_t0: list[float] = []

    class StatsEngine:
        async def run(self, ctx) -> None:
            seen_t0.append(ctx.t0)
            while True:
                await ctx.next_frame()
                await asyncio.sleep(0.1)  # 慢，讓幀被蓋掉
                ctx.emit({"type": "stats", **ctx.stats()})

    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()}, engine_factory=StatsEngine)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "ws")
        await push_paced(h, 10, gap=0.02)
        await asyncio.sleep(0.15)
        evs = await collect(h, timeout=0.1)
        public = s.public()
        await hub.aclose()
        return evs, public, s.t0

    evs, public, t0 = asyncio.run(go())
    assert seen_t0 == [t0]  # C1f 的 timing 用 frame.t_recv - ctx.t0，和事件的 t 同一條時間軸
    last = [ev for _, ev in evs if ev["type"] == "stats"][-1]
    assert set(last) == {"type", "seq", "t", "received", "dropped", "fps"}
    assert last["received"] == public["stats"]["received"] == 10
    assert last["dropped"] == public["stats"]["dropped"] > 0


def test_events_and_session_states_match_the_C1f_schema(monkeypatch):
    if not C1F_SCHEMA.exists():
        pytest.skip("C1f（ROY-623）的 contracts/schema/live_event.schema.json 還沒合併到 main")
    from jsonschema import Draft202012Validator

    schema = json.loads(C1F_SCHEMA.read_text(encoding="utf-8"))

    def check(name: str, obj) -> None:
        v = Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": schema["$defs"]})
        errors = [f"{list(e.path)}: {e.message}" for e in v.iter_errors(obj)]
        assert not errors, (name, obj, errors)

    monkeypatch.setattr(hub_mod, "STATS_EVERY_SEC", 0.2)

    async def go():
        hub = LiveHub(
            settings(stall_sec=0.2, idle_close_sec=2.0, resume_sec=1.0),
            transports=two_transports(),
            engine_factory=CountEngine,
        )
        s = await hub.create("bicep_curl", "demo")
        states = [s.public()]
        h1 = await hub.attach(s.live_id, "ws")
        await push_paced(h1, 3)
        h1.control({"type": "ping", "t_client": 17.5})
        h1.control({"type": "nope"})
        h1.emit({"type": "error", "code": "bad_frame", "message": "not a JPEG"})
        h1.control({"type": "end_set"})
        await asyncio.sleep(0.4)  # stats、stalled
        states.append(s.public())
        await h1.detach()
        states.append(s.public())
        h2 = await hub.attach(s.live_id, "webrtc")
        await push_paced(h2, 1)
        await hub.close(s.live_id)
        states.append(s.public())
        return (
            [ev for _, ev in await collect(h1, timeout=0.1)]
            + [ev for _, ev in await collect(h2, timeout=0.1)],
            states,
        )

    events, states = asyncio.run(go())
    kinds = {e["type"] for e in events}
    assert {
        "hello",
        "rep_counted",
        "pong",
        "error",
        "set_end",
        "stats",
        "stalled",
        "closed",
    } <= kinds
    for ev in events:
        check("LiveEvent", ev)
    check("LiveEventTimeline", events)
    assert [s["state"] for s in states] == ["waiting", "stalled", "disconnected", "closed"]
    for st in states:
        check("LiveSession", st)


def test_session_stamp_shares_one_counter_with_the_event_stream():
    async def go():
        hub = LiveHub(settings(), transports={"ws": FakeTransport()})
        s = await hub.create("bicep_curl", "demo")
        await asyncio.sleep(0.2)
        h = await hub.attach(s.live_id, "ws")  # hello 是 1 號
        direct = s.stamp({"type": "error", "code": "bad_frame", "message": "x", "seq": 99})
        h.emit({"type": "error", "code": "bad_message", "message": "y"})
        evs = [ev for _, ev in await collect(h, timeout=0.1)]
        await hub.aclose()
        return s.t0, direct, evs

    t0, direct, evs = asyncio.run(go())
    assert direct["seq"] == 2 and 0.2 <= direct["t"] < 0.5  # t 從建立場次起算，不是從接上
    assert [(e["type"], e["seq"]) for e in evs] == [("hello", 1), ("error", 3)]
    assert evs[0]["t"] >= 0.2
