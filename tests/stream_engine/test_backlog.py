"""ROY-627 驗收 5：每幀處理拖慢到 150 毫秒、以每秒 15 幀輸入，落後時間不隨時間變大。

引擎每次只拿最新一幀（舊的由總機的「最新一幀位置」蓋掉並記 dropped），
姿勢分析丟到工作執行緒，不卡住收幀的事件迴圈。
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


def test_frame_lag_in_stats_does_not_grow(slow_run):
    stats = [e for e in slow_run.of_type("stats") if e.get("lag_ms_p95") is not None]
    assert len(stats) >= 8, len(stats)
    series = [e["lag_ms_p95"] for e in stats]
    k = len(series) // 3
    assert _p95(series[-k:]) <= _p95(series[:k]) + 100, series
    assert max(series) < 600, series


def test_stats_report_dropped_frames(slow_run):
    ctx = slow_run
    stats = ctx.of_type("stats")
    assert ctx.dropped > 0
    assert max(e["dropped"] for e in stats) > 0
    last = stats[-1]
    assert last["received"] == ctx.received and last["dropped"] == ctx.dropped
    # 處理得比收得慢：處理的幀數約為 1／(0.15 秒 × 15 幀)
    assert last["processed"] < 0.7 * last["received"], last


def test_feeding_is_not_blocked_by_slow_processing(slow_run):
    assert max(slow_run.late) < 0.1, max(slow_run.late)
