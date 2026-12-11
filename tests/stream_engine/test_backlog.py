"""ROY-627 驗收 5：每幀處理拖慢到 150 毫秒、以每秒 15 幀輸入，落後時間不隨時間變大。

引擎每次只拿最新一幀（舊的由總機的「最新一幀位置」蓋掉並記 dropped），
姿勢分析丟到工作執行緒，不卡住收幀的事件迴圈。落後時間看 rep_counted 的 timing（GC_LIVE_TIMING=1）。
"""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from tests.stream_engine.helpers import make_engine, run_live
from tests.stream_engine.synth import curl_frames

FPS = 15
DELAY = 0.150


@pytest.fixture(scope="module")
def slow_run(tmp_path_factory):
    runs_dir = tmp_path_factory.mktemp("backlog") / "runs"
    engine = make_engine(runs_dir, set_end_sec=60, timing=True, delay_sec=DELAY)
    # 每幀 150 毫秒 ⇒ 實際每秒只處理約 6.7 幀；每下要有約 15 幀以上才數得到（見票），所以用慢的 3 秒一下
    frames = curl_frames(5, FPS, rep_sec=3.0, lead_sec=1.0)
    return asyncio.run(run_live(engine, [("frames", (frames, FPS)), ("wait", 0.5)]))


def _p95(xs) -> float:
    return float(np.percentile(xs, 95))


def test_rep_lag_does_not_grow(slow_run):
    ctx = slow_run
    reps = ctx.of_type("rep_counted")
    assert len(reps) >= 4, ctx.types()  # 處理變慢會少看很多幀，但大部分的下還是數得到
    lags = [e["timing"]["t_emit"] - e["timing"]["t_recv"] for e in reps]
    half = len(lags) // 2
    first, last = lags[:half], lags[half:]
    assert _p95(last) <= _p95(first) + 0.1, lags
    # 一幀處理 150 毫秒：送出時離收到那一幀不會超過幾幀的時間（排隊的話會一路變大到好幾秒）
    assert max(lags) < 0.6, lags


def test_hub_counts_dropped_frames(slow_run):
    """處理得比收得慢：舊的幀被最新一幀蓋掉、記在總機的 dropped，引擎只拿最新的。

    stats 事件（received、dropped、fps）由總機送（D7b1，每 5 秒）；引擎不送自己的 stats。
    stats 事件真的帶 dropped，用真總機驗：test_hub_integration.py。"""
    ctx = slow_run
    assert ctx.dropped > 0 and ctx.stats()["dropped"] == ctx.dropped
    assert ctx.of_type("stats") == []
    # 處理的幀數約為 1／(0.15 秒 × 15 幀)
    assert len(ctx.taken) < 0.7 * ctx.received, (len(ctx.taken), ctx.received)


def test_feeding_is_not_blocked_by_slow_processing(slow_run):
    assert max(slow_run.late) < 0.1, max(slow_run.late)
