"""探針引擎（ROY-630 X6a）：每拿到一幀回一則 probe_echo，帶 t_encoded、t_recv、t_done。"""

from __future__ import annotations

import asyncio
import time

import cv2
import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream.probe import engine as probe_engine
from groundedcoach.stream.probe.clock import stamp_clock


class FakeFrame:
    """和 D7b1 的 Frame 同樣的用法：t_recv、as_bgr()（JPEG 要用時才解，壞掉丟 GCError）。"""

    def __init__(self, t_recv: float, *, jpeg: bytes | None = None, bgr=None) -> None:
        self.t_recv, self.jpeg, self.bgr = t_recv, jpeg, bgr

    def as_bgr(self):
        if self.bgr is None:
            img = cv2.imdecode(np.frombuffer(self.jpeg or b"", np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                raise GCError("frame is not a decodable JPEG")
            self.bgr = img
        return self.bgr


class Done(Exception):
    pass


class FakeCtx:
    def __init__(self, frames) -> None:
        self.frames = list(frames)
        self.events: list[dict] = []

    async def next_frame(self, timeout=None):
        if not self.frames:
            raise Done
        return self.frames.pop(0)

    def emit(self, ev: dict) -> None:
        self.events.append(ev)


def _clock_jpeg(ms: int, quality: int = 60) -> bytes:
    img = stamp_clock(np.full((480, 640, 3), 80, np.uint8), ms)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


def _run(engine, ctx) -> None:
    with pytest.raises(Done):
        asyncio.run(engine.run(ctx))


def test_every_frame_gets_a_probe_echo_with_the_three_times():
    t0 = time.monotonic() - 10  # 收到的時間都在過去
    frames = [FakeFrame(t0 + i / 15, jpeg=_clock_jpeg(1000 + i)) for i in range(20)]
    frames.append(FakeFrame(t0 + 2, bgr=stamp_clock(np.zeros((360, 640, 3), np.uint8), 77)))
    ctx = FakeCtx(frames)
    _run(probe_engine.make_engine(), ctx)
    assert [e["type"] for e in ctx.events] == ["probe_echo"] * 21
    assert [e["t_encoded"] for e in ctx.events] == [*range(1000, 1020), 77]
    assert [e["n"] for e in ctx.events] == list(range(1, 22))
    for e, f in zip(ctx.events, frames, strict=True):
        assert e["t_recv"] == round(f.t_recv, 4)
        assert e["t_recv"] <= e["t_done"] <= round(time.monotonic(), 4)
    assert (ctx.events[0]["width"], ctx.events[0]["height"]) == (640, 480)
    assert (ctx.events[-1]["width"], ctx.events[-1]["height"]) == (640, 360)


def test_unreadable_and_broken_frames_still_get_an_echo():
    ctx = FakeCtx(
        [
            FakeFrame(1.0, bgr=np.zeros((480, 640, 3), np.uint8)),  # 沒有時間碼（例：真鏡頭沒畫）
            FakeFrame(2.0, jpeg=b"\xff\xd8 not really a jpeg"),
        ]
    )
    _run(probe_engine.ProbeEngine(), ctx)
    assert [e["t_encoded"] for e in ctx.events] == [None, None]
    assert ctx.events[1]["width"] is None


def test_pose_option_runs_the_pose_backend_on_every_frame_and_closes_it(monkeypatch):
    calls = []

    class FakePose:
        closed = False

        def process(self, rgb, frame_idx, t_sec):
            assert rgb.shape == (480, 640, 3) and rgb.flags.c_contiguous
            calls.append((frame_idx, t_sec))

        def close(self):
            FakePose.closed = True

    import groundedcoach.vision.backends as backends

    monkeypatch.setattr(backends, "make_backend", lambda *a, **k: FakePose())
    monkeypatch.setenv("GC_PROBE_POSE", "1")
    engine = probe_engine.make_engine()
    assert isinstance(engine.pose, FakePose)
    ctx = FakeCtx([FakeFrame(5.0 + i, jpeg=_clock_jpeg(i)) for i in range(3)])
    _run(engine, ctx)
    assert calls == [(1, 5.0), (2, 6.0), (3, 7.0)]
    assert [e["t_encoded"] for e in ctx.events] == [0, 1, 2]
    assert FakePose.closed

    monkeypatch.delenv("GC_PROBE_POSE")
    assert probe_engine.make_engine().pose is None


def test_echoes_go_through_the_real_live_hub():
    """D7b1 合併後才跑：照 GC_LIVE_ENGINE 的插槽接上總機，事件流拿得到 probe_echo。"""
    hub_mod = pytest.importorskip("groundedcoach.stream.hub", reason="D7b1 (ROY-619) not merged")
    from groundedcoach.stream.engine_api import resolve_engine
    from groundedcoach.stream.frames import Frame
    from groundedcoach.stream.settings import LiveSettings

    class NoTransport:
        name = "fake"

        async def close(self, live_id: str) -> None:
            pass

    async def scenario() -> list[dict]:
        hub = hub_mod.LiveHub(
            LiveSettings(engine="groundedcoach.stream.probe.engine"),
            transports={"fake": NoTransport()},
            engine_factory=resolve_engine("groundedcoach.stream.probe.engine"),
        )
        session = await hub.create("bicep_curl", "probe")
        handle = await hub.attach(session.live_id, "fake")
        got: list[dict] = []

        async def read():
            async for ev in handle.events():
                got.append(ev)
                if sum(e["type"] == "probe_echo" for e in got) == 3:
                    return

        reader = asyncio.create_task(read())
        for i in range(3):
            handle.push(Frame(time.monotonic(), jpeg=_clock_jpeg(500 + i)))
            await asyncio.sleep(0.05)  # 讓引擎拿到每一幀（不然會被下一幀蓋掉）
        await asyncio.wait_for(reader, 5)
        await hub.aclose()
        return got

    events = asyncio.run(scenario())
    assert events[0]["type"] == "hello"
    echoes = [e for e in events if e["type"] == "probe_echo"]
    assert [e["t_encoded"] for e in echoes] == [500, 501, 502]


def test_session_end_waits_for_the_running_pose_frame_before_closing_it():
    """總機結束一場會取消引擎；process() 在執行緒裡還沒跑完時不能先 close()。"""
    import threading

    log: list[str] = []
    started = threading.Event()

    class SlowPose:
        def process(self, rgb, frame_idx, t_sec):
            started.set()
            time.sleep(0.3)
            log.append("process done")

        def close(self):
            log.append("close")

    class OneFrameCtx(FakeCtx):
        async def next_frame(self, timeout=None):
            if self.frames:
                return self.frames.pop(0)
            await asyncio.Event().wait()  # 之後沒有幀：等到被取消

    async def scenario():
        engine = probe_engine.ProbeEngine(pose=SlowPose())
        task = asyncio.create_task(engine.run(OneFrameCtx([FakeFrame(1.0, jpeg=_clock_jpeg(9))])))
        await asyncio.to_thread(started.wait, 5)
        task.cancel()  # 像總機一樣在 process() 中途取消
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert log == ["process done", "close"]
