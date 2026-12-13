"""ROY-627 接上真的即時總機（D7b1，ROY-619）：引擎送的事件經總機蓋章後，整段照 C1f。

驗的是替身（fakes.py）驗不到的地方：
  - GC_LIVE_ENGINE 的入口：resolve_engine 找得到 make_engine()；
  - 三種結束（idle、end_set、DELETE）在真總機上的順序：DELETE 時 set_end（closed）在 closed 之前；
  - 驗收 5 的 stats 事件（總機送）帶 dropped：處理拖慢到每幀 150 毫秒、每秒 15 幀輸入。
"""

from __future__ import annotations

import asyncio
import time

import numpy as np

from groundedcoach.stream import engine_api
from groundedcoach.stream import hub as hub_mod
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.frames import Frame
from groundedcoach.stream.hub import LiveHub
from groundedcoach.stream.settings import LiveSettings
from tests.stream_engine.c1f import assert_c1f
from tests.stream_engine.helpers import FakeReports, make_engine
from tests.stream_engine.synth import curl_frames


class _Transport:
    name = "ws"

    async def close(self, live_id: str) -> None:
        pass


async def _push(handle, frames: list[np.ndarray], fps: float) -> None:
    t0 = time.monotonic()
    for k, bgr in enumerate(frames):
        delay = t0 + k / fps - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        handle.push(Frame(time.monotonic(), bgr=bgr))


async def _until(events: list[dict], kind: str, n: int, limit: float) -> None:
    deadline = time.monotonic() + limit
    while sum(e["type"] == kind for e in events) < n and time.monotonic() < deadline:
        await asyncio.sleep(0.05)


def _reps(n: int, tail_sec: float = 0.3):
    return curl_frames(n, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=tail_sec)


async def _live(
    engine_factory, script, reports: FakeReports | None = None, lang: str | None = None
) -> list[dict]:
    hub = LiveHub(
        LiveSettings(stall_sec=5.0, idle_close_sec=30.0, resume_sec=10.0),
        transports={"ws": _Transport()},
        engine_factory=engine_factory,
    )
    s = await hub.create("bicep_curl", "demo_live", lang=lang)
    h = await hub.attach(s.live_id, "ws")
    events: list[dict] = []

    async def collect() -> None:
        async for ev in h.events():
            events.append(ev)

    collector = asyncio.create_task(collect())
    await script(h, events)
    await hub.close(s.live_id)  # DELETE /api/live/sessions/{live_id}
    await asyncio.wait_for(collector, 5)
    await hub.aclose()
    if reports is not None:  # 產報告在背景、不隨引擎取消：等它做完
        await reports.wait_idle(5)
    return events


def test_gc_live_engine_resolves_to_this_engine():
    make = engine_api.resolve_engine("groundedcoach.stream.engine")
    assert isinstance(make(), LiveCountEngine)


def test_three_set_endings_on_the_real_hub_follow_c1f(runs_dir):
    reports = FakeReports()

    async def script(h, events):
        await _push(h, _reps(2, tail_sec=2.0), 30)  # 第 1 組：靜止 GC_LIVE_SET_END_SEC 秒
        await _until(events, "report_ready", 1, 3)
        await _push(h, _reps(2), 30)
        h.control({"type": "end_set"})  # 第 2 組：手機送 end_set
        await _until(events, "report_ready", 2, 3)
        await _push(h, _reps(1), 30)  # 第 3 組：手機按停止

    engine_factory = lambda: make_engine(runs_dir, set_end_sec=1.5, timing=True, reports=reports)  # noqa: E731
    events = asyncio.run(_live(engine_factory, script, reports))
    assert_c1f(events)
    ends = [(e["set"], e["count"], e["reason"]) for e in events if e["type"] == "set_end"]
    assert ends == [(1, 2, "idle"), (2, 2, "end_set"), (3, 1, "closed")]
    assert [e["type"] for e in events][-2:] == ["set_end", "closed"]
    assert len(reports.finished) == 3  # 第 3 組的報告在 closed 之後照樣做完
    # keypoints 經真總機蓋章（seq、t）送出：相鄰至少 0.1 秒（扣 t 的毫秒捨入與 5 毫秒排程誤差）
    kp_t = [e["t"] for e in events if e["type"] == "keypoints"]
    assert len(kp_t) >= 20 and all(b - a >= 0.094 for a, b in zip(kp_t, kp_t[1:], strict=False))


def test_stats_from_the_hub_report_dropped_frames_when_processing_is_slow(runs_dir, monkeypatch):
    """驗收 5：每幀處理 150 毫秒、每秒 15 幀輸入，總機的 stats 事件帶 dropped，落後不累積。"""
    monkeypatch.setattr(hub_mod, "STATS_EVERY_SEC", 0.5)

    async def script(h, events):
        await _push(h, curl_frames(2, 15, rep_sec=3.0, lead_sec=1.0), 15)

    engine_factory = lambda: make_engine(runs_dir, set_end_sec=60, timing=True, delay_sec=0.15)  # noqa: E731
    events = asyncio.run(_live(engine_factory, script))
    assert_c1f(events)
    stats = [e for e in events if e["type"] == "stats"]
    assert len(stats) >= 4 and stats[-1]["dropped"] > 0, stats
    reps = [e for e in events if e["type"] == "rep_counted"]
    assert reps and max(e["timing"]["t_emit"] - e["timing"]["t_recv"] for e in reps) < 0.6


def test_the_report_is_written_in_the_language_the_phone_sent(runs_dir, monkeypatch):
    """PM 第 3 輪第 1 項：建場次帶的 lang 一路交到固定流程；沒帶才用後端的 GC_LANG。"""
    monkeypatch.setenv("GC_LANG", "en")

    async def script(h, events):
        await _push(h, _reps(2), 30)
        h.control({"type": "end_set"})
        await _until(events, "report_ready", 1, 3)

    langs = {}
    for sent in ("zh", "en", None):
        reports = FakeReports()
        engine_factory = lambda r=reports: make_engine(runs_dir, set_end_sec=60, reports=r)  # noqa: E731
        asyncio.run(_live(engine_factory, script, reports, lang=sent))
        langs[sent] = [c["lang"] for c in reports.calls]
    assert langs == {"zh": ["zh"], "en": ["en"], None: ["en"]}
