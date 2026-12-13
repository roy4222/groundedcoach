"""最新一幀的位置與環形緩衝（ROY-619 驗收 1）。全部真的等待，不換時間函式。"""

from __future__ import annotations

import asyncio
import time

import cv2
import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream import Frame, FrameRing, LatestSlot, LiveHub, load_live_settings

JPEG = cv2.imencode(".jpg", np.full((8, 12, 3), 200, np.uint8))[1].tobytes()


class FakeTransport:
    name = "fake"

    async def close(self, live_id: str) -> None:
        pass


async def _paced(n: int, fps: float, each) -> float:
    """以真的時間每秒 fps 次呼叫 each(i)，回總共花幾秒。"""
    t0 = time.monotonic()
    for i in range(n):
        await asyncio.sleep(max(0.0, t0 + i / fps - time.monotonic()))
        each(i)
    return time.monotonic() - t0


def test_slot_30fps_in_5fps_out_keeps_at_most_one_and_counts_overwrites():
    slot = LatestSlot()
    seen = {"pushed": 0, "overwritten": 0, "max_len": 0}
    taken: list[tuple[int, int]] = []  # (拿到的編號, 拿的當下最新的編號)

    def put(i: int) -> None:
        seen["overwritten"] += len(slot)  # 位置上還有沒被拿走的 → 這次會蓋掉它
        slot.put(Frame(time.monotonic(), t_capture=float(i), jpeg=JPEG))
        seen["pushed"] += 1
        seen["max_len"] = max(seen["max_len"], len(slot))

    async def consumer() -> None:
        while True:
            await asyncio.sleep(0.2)  # 每秒取 5 幀
            f = await slot.take(timeout=0.5)
            if f is None:
                return
            taken.append((int(f.t_capture), seen["pushed"] - 1))

    async def go() -> float:
        c = asyncio.create_task(consumer())
        elapsed = await _paced(60, 30, put)  # 每秒塞 30 幀、塞 2 秒
        await c
        return elapsed

    elapsed = asyncio.run(go())
    assert elapsed >= 1.9  # 真的花了 2 秒
    assert seen["pushed"] == slot.put_count == 60
    assert seen["max_len"] == 1  # 最新一幀的位置永遠最多 1 幀
    assert slot.dropped == seen["overwritten"]  # dropped＝被蓋掉的幀數
    assert slot.dropped + slot.taken + len(slot) == 60
    assert 8 <= slot.taken <= 13  # 每秒 5 幀 × 2 秒，加上收尾那一次
    assert slot.dropped >= 45
    got = [g for g, _ in taken]
    assert all(g == latest for g, latest in taken)  # 拿到的一定是當下最新的
    assert got == sorted(set(got))  # 不會拿到舊的或同一張兩次


def test_take_waits_for_real_and_times_out_with_none():
    async def go():
        slot = LatestSlot()
        t0 = time.monotonic()
        none = await slot.take(timeout=0.25)
        waited = time.monotonic() - t0
        asyncio.get_running_loop().call_later(0.1, slot.put, Frame(time.monotonic(), jpeg=JPEG))
        t1 = time.monotonic()
        frame = await slot.take(timeout=2)
        return none, waited, frame, time.monotonic() - t1

    none, waited, frame, waited2 = asyncio.run(go())
    assert none is None and waited >= 0.25
    assert frame is not None and 0.1 <= waited2 < 1.0


def test_hub_ring_keeps_only_the_last_GC_LIVE_RING_SEC(monkeypatch):
    monkeypatch.setenv("GC_LIVE_RING_SEC", "0.5")
    settings = load_live_settings()
    assert settings.ring_sec == 0.5

    async def go():
        hub = LiveHub(settings, transports={"fake": FakeTransport()})
        s = await hub.create("bicep_curl", "demo")
        h = await hub.attach(s.live_id, "fake")
        spans: list[float] = []

        def push(i: int) -> None:
            h.push(Frame(time.monotonic(), jpeg=JPEG))
            fr = s.ring.frames()
            spans.append(fr[-1].t_recv - fr[0].t_recv)

        elapsed = await _paced(45, 30, push)  # 1.5 秒，是窗的 3 倍
        frames = s.ring.frames()
        await hub.aclose()
        return elapsed, spans, frames, len(s.ring)

    elapsed, spans, frames, after_close = asyncio.run(go())
    assert elapsed >= 1.4
    assert max(spans) <= 0.5  # 任何時候都只留最近 0.5 秒
    assert frames[-1].t_recv - frames[0].t_recv >= 0.4  # 而且真的留滿一個窗
    assert 12 <= len(frames) <= 17  # 0.5 秒 × 每秒 30 幀
    assert after_close == 0  # 結束後影格丟掉


def test_ring_stores_jpeg_copies_and_skips_bgr_only_or_out_of_order():
    ring = FrameRing(window_sec=1.0)
    f = Frame(10.0, jpeg=JPEG)
    f.as_bgr()  # 原本那張解開了
    assert ring.append(f)
    assert ring.frames()[0].bgr is None and ring.frames()[0].jpeg == JPEG  # 緩衝裡只有 JPEG
    assert not ring.append(Frame(10.5, bgr=np.zeros((4, 4, 3), np.uint8)))
    assert not ring.append(Frame(9.0, jpeg=JPEG))  # 時間倒退
    assert ring.skipped == 2
    assert ring.append(Frame(11.2, jpeg=JPEG))
    assert [x.t_recv for x in ring.frames()] == [11.2]  # 10.0 超過 1 秒被丟掉


def test_frame_decodes_only_when_asked():
    f = Frame(1.0, jpeg=JPEG)
    assert f.bgr is None
    img = f.as_bgr()
    assert img.shape == (8, 12, 3) and f.as_bgr() is img
    with pytest.raises(ValueError):
        Frame(1.0)
    with pytest.raises(GCError):
        Frame(1.0, jpeg=b"not a jpeg").as_bgr()


def test_ring_has_a_frame_and_byte_cap_whatever_the_phone_sends():
    by_count = FrameRing(window_sec=1.0, max_fps=10)
    for i in range(50):  # 一秒內塞 50 張，超過每秒 10 張的上限
        by_count.append(Frame(i / 50, jpeg=JPEG))
    assert len(by_count) == 10 and by_count.frames()[-1].t_recv == 49 / 50

    by_bytes = FrameRing(window_sec=10.0, max_bytes=5 * len(JPEG))
    for i in range(20):
        by_bytes.append(Frame(float(i), jpeg=JPEG))
    assert len(by_bytes) == 5 and by_bytes.nbytes == 5 * len(JPEG)
    by_bytes.clear()
    assert by_bytes.nbytes == 0
