"""即時總機（ROY-619 驗收 2、3、5、6、7）。全部真的等待，不改內部狀態來製造事件。"""

from __future__ import annotations

import asyncio
import time

import cv2
import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream import Frame, LiveError, LiveHub, LiveSettings, load_transports

JPEG = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))[1].tobytes()


def frame() -> Frame:
    return Frame(time.monotonic(), jpeg=JPEG)


def settings(**kw) -> LiveSettings:
    base = {"stall_sec": 0.3, "idle_close_sec": 1.0, "resume_sec": 0.6}
    return LiveSettings(**{**base, **kw})


class FakeTransport:
    def __init__(self, name: str = "fake") -> None:
        self.name = name
        self.closed: list[str] = []

    async def close(self, live_id: str) -> None:
        self.closed.append(live_id)


class CountEngine:
    """測試用計數引擎：每拿到一幀就 +1、發 rep_counted；手機送 set_end 就回 set_end。"""

    def __init__(self) -> None:
        self.count = 0

    async def run(self, ctx) -> None:
        while True:
            if not ctx.controls.empty() and (await ctx.controls.get())["type"] == "set_end":
                ctx.emit({"type": "set_end", "session_id": f"s{self.count}"})
            if await ctx.next_frame(timeout=0.05) is not None:
                self.count += 1
                ctx.emit({"type": "rep_counted", "count": self.count})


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


def test_second_create_closes_the_first_with_superseded():
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(), transports={"fake": t})
        s1 = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s1.live_id, "fake")
        s2 = await hub.create("squat", "demo")
        evs = await collect(h1)  # 事件流在 closed 之後自己結束
        out = (evs, t.closed, s1.state, hub.current is s2, h1.push(frame()), hub.get(s1.live_id))
        await hub.aclose()
        return s1, out

    s1, (evs, closed, state, s2_current, pushed, looked_up) = asyncio.run(go())
    assert types(evs) == ["hello", "closed"]
    assert evs[-1][1] == {"type": "closed", "reason": "superseded"}
    assert closed == [s1.live_id]  # 舊的那一場的傳輸被叫去關連線
    assert state == "closed" and s2_current
    assert pushed is False  # 被關掉的把手不再收幀
    assert looked_up is s1 and s1.public()["close_reason"] == "superseded"


def test_attach_refuses_unknown_and_expired_live_id_and_accepts_a_fresh_one():
    async def go():
        hub = LiveHub(settings(idle_close_sec=0.5), transports={"fake": FakeTransport()})
        with pytest.raises(LiveError) as unknown:
            await hub.attach("no-such-live-id", "fake")
        old = await hub.create("bicep_curl", "demo")
        await asyncio.sleep(0.8)  # 從沒接上：過了 GC_LIVE_IDLE_CLOSE_SEC 就過期
        with pytest.raises(LiveError) as expired:
            await hub.attach(old.live_id, "fake")
        fresh = await hub.create("bicep_curl", "demo")
        with pytest.raises(LiveError) as bad_transport:
            await hub.attach(fresh.live_id, "carrier-pigeon")
        h = await hub.attach(fresh.live_id, "fake")
        hello = (await collect(h, stop="hello"))[0][1]
        await hub.aclose()
        return unknown.value, expired.value, old, bad_transport.value, hello

    unknown, expired, old, bad_transport, hello = asyncio.run(go())
    assert unknown.code == "live_not_found"
    assert expired.code == "live_closed" and "idle" in str(expired)
    assert old.state == "closed" and old.close_reason == "idle"
    assert bad_transport.code == "unknown_transport"
    assert hello["type"] == "hello" and hello["resumed"] is False


def test_stalled_after_stall_sec_then_closed_after_idle_close_sec():
    async def go():
        t = FakeTransport()
        hub = LiveHub(settings(stall_sec=0.3, idle_close_sec=1.0), transports={"fake": t})
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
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
    assert evs[2][1]["reason"] == "idle"
    assert s.state == "closed" and closed == [s.live_id]


def test_frames_after_a_stall_bring_the_session_back_to_live():
    async def go():
        hub = LiveHub(
            settings(stall_sec=0.2, idle_close_sec=3.0), transports={"fake": FakeTransport()}
        )
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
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


def test_resume_within_resume_sec_keeps_engine_state_and_late_resume_is_refused():
    async def go():
        hub = LiveHub(
            settings(resume_sec=0.6, idle_close_sec=5.0),
            transports={"fake": FakeTransport(), "other": FakeTransport("other")},
            engine_factory=CountEngine,  # 每一場新建一個引擎
        )
        s = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s.live_id, "fake")
        for _ in range(3):
            h1.push(frame())
            await asyncio.sleep(0.1)
        await h1.detach()
        first = await collect(h1, timeout=0.5)
        detached = s.state
        await asyncio.sleep(0.3)  # 在 GC_LIVE_RESUME_SEC 內，換另一種傳輸接回
        h2 = await hub.attach(s.live_id, "other")
        for _ in range(2):
            h2.push(frame())
            await asyncio.sleep(0.1)
        await h2.detach()
        second = await collect(h2, timeout=0.5)
        await asyncio.sleep(0.9)  # 超過 GC_LIVE_RESUME_SEC
        with pytest.raises(LiveError) as late:
            await hub.attach(s.live_id, "fake")
        return first, detached, second, late.value, s

    first, detached, second, late, s = asyncio.run(go())
    assert [ev["count"] for _, ev in first if ev["type"] == "rep_counted"] == [1, 2, 3]
    assert detached == "detached"
    assert second[0][1]["type"] == "hello" and second[0][1]["resumed"] is True
    assert [ev["count"] for _, ev in second if ev["type"] == "rep_counted"] == [4, 5]  # 不歸零
    assert late.code == "live_closed" and s.close_reason == "resume_timeout"


def test_new_attach_ends_the_old_handle_and_controls_reach_the_engine():
    async def go():
        hub = LiveHub(settings(), transports={"fake": FakeTransport()}, engine_factory=CountEngine)
        s = await hub.create("bicep_curl", "demo")
        h1 = await hub.attach(s.live_id, "fake")
        h2 = await hub.attach(s.live_id, "fake")  # 同一場的新連線先關舊的
        old = await collect(h1, timeout=0.5)
        h2.push(frame())
        await asyncio.sleep(0.1)
        h2.control({"type": "set_end"})
        new = await collect(h2, stop="set_end", timeout=1)
        await hub.aclose()
        return old, h1.push(frame()), new, s

    old, pushed_old, new, s = asyncio.run(go())
    assert types(old) == ["hello"]  # 舊的只結束事件流，這場沒關
    assert pushed_old is False
    assert types(new) == ["hello", "rep_counted", "set_end"]
    assert new[-1][1]["session_id"] == "s1"


def test_engine_error_or_unknown_event_closes_the_session():
    class Boom:
        async def run(self, ctx) -> None:
            await ctx.next_frame()
            ctx.emit({"type": "made_up_event"})

    async def go():
        hub = LiveHub(settings(), transports={"fake": FakeTransport()}, engine_factory=Boom)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
        h.push(frame())
        evs = await collect(h, stop="closed", timeout=1)
        return evs, s

    evs, s = asyncio.run(go())
    assert types(evs) == ["hello", "error", "closed"]
    assert evs[1][1]["code"] == "engine_error" and "made_up_event" in evs[1][1]["message"]
    assert s.close_reason == "engine_error"


def test_GC_LIVE_ENGINE_module_path_picks_the_engine(tmp_path, monkeypatch):
    (tmp_path / "gc_test_engine_619.py").write_text(
        "class E:\n"
        "    async def run(self, ctx):\n"
        "        await ctx.next_frame()\n"
        "        ctx.emit({'type': 'rep_counted', 'count': 1, 'exercise': ctx.exercise})\n"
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

        hub = LiveHub(load_live_settings(), transports={"fake": FakeTransport()})
        s = await hub.create("squat", "demo")
        h = await hub.attach(s.live_id, "fake")
        h.push(frame())
        evs = await collect(h, stop="rep_counted", timeout=1)
        await hub.aclose()
        return evs

    evs = asyncio.run(go())
    assert evs[-1][1] == {"type": "rep_counted", "count": 1, "exercise": "squat"}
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
    assert (r1, r2) == ("superseded", "deleted")


def test_a_create_that_fails_leaves_the_running_session_alone():
    made: list[CountEngine] = []

    def factory():
        if made:
            raise GCError("model file missing")
        made.append(CountEngine())
        return made[0]

    async def go():
        hub = LiveHub(settings(), transports={"fake": FakeTransport()}, engine_factory=factory)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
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
    class StatsEngine:
        async def run(self, ctx) -> None:
            while True:
                await ctx.next_frame()
                await asyncio.sleep(0.1)  # 慢，讓幀被蓋掉
                ctx.emit({"type": "stats", **ctx.stats()})

    async def go():
        hub = LiveHub(settings(), transports={"fake": FakeTransport()}, engine_factory=StatsEngine)
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
        for _ in range(10):
            h.push(frame())
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.15)
        evs = await collect(h, timeout=0.1)
        public = s.public()
        await hub.aclose()
        return evs, public

    evs, public = asyncio.run(go())
    last = [ev for _, ev in evs if ev["type"] == "stats"][-1]
    assert set(last) == {"type", "frames_received", "fps", "frames_dropped"}
    assert last["frames_received"] == public["frames_received"] == 10
    assert last["frames_dropped"] == public["frames_dropped"] > 0
