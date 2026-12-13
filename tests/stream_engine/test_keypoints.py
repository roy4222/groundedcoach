"""引擎送 keypoints 事件（盤點報告的 G1 缺口；畫面要拿 Pi 算的骨架疊圖）。

照 C1f（contracts/src/live.ts 的 Keypoints）：kp 剛好 17 點、COCO 順序、每點 [y, x, score]，
三個值都夾到 0–1；timing 和 rep_counted 同一套（GC_LIVE_TIMING=1 才有值）。
節流：相鄰兩則至少隔 1/KEYPOINTS_MAX_HZ 秒（每秒最多 10 則）。看不到人（17 點沒有一點的
score 到後端的 conf_min）就不送。合成後端：全黑的幀＝沒有人入鏡（17 點信心都是 0）。
"""

from __future__ import annotations

import asyncio
import math

import numpy as np
import pytest

from groundedcoach.stream.engine import KEYPOINTS_MAX_HZ, keypoints_payload
from tests.stream_engine.helpers import make_engine, run_live
from tests.stream_engine.synth import curl_frames, empty_frames

MIN_GAP = 1.0 / 10  # 每秒最多 10 則
# 引擎用送出前那一刻的時鐘節流；替身總機蓋章（emit_times）在那之後，中間可能被工作執行緒的
# GIL 切換插隊（切換間隔 5 毫秒），所以量到的間隔容許 5 毫秒誤差
JITTER = 0.005


def _kp_times(ctx) -> list[float]:
    return [t for e, t in zip(ctx.events, ctx.emit_times, strict=True) if e["type"] == "keypoints"]


def test_payload_is_17_points_y_x_score_clamped_to_0_1():
    kp = np.full((17, 3), 0.5, np.float32)
    kp[0] = (-0.2, 1.3, 0.9)  # 關節出畫面：模型給的座標略小於 0、大於 1
    kp[1] = (np.nan, 0.4, 1.2)
    got = keypoints_payload(kp, conf_min=0.3)
    assert got is not None and len(got) == 17 and all(len(p) == 3 for p in got)
    assert got[0] == [0.0, 1.0, 0.9]
    assert got[1] == [0.0, 0.4, 1.0]
    assert all(0.0 <= v <= 1.0 and math.isfinite(v) for p in got for v in p)
    assert all(isinstance(v, float) for p in got for v in p)  # json 送得出去（不是 numpy 型別）


def test_payload_is_none_when_nobody_is_seen_or_the_shape_is_wrong():
    assert keypoints_payload(np.zeros((17, 3), np.float32), conf_min=0.3) is None
    low = np.full((17, 3), 0.5, np.float32)
    low[:, 2] = 0.29  # 每一點都在 conf_min 之下
    assert keypoints_payload(low, conf_min=0.3) is None
    low[5, 2] = 0.3  # 有一點看得到就送
    assert keypoints_payload(low, conf_min=0.3) is not None
    assert keypoints_payload(np.full((16, 3), 0.5), conf_min=0.3) is None


def test_engine_sends_keypoints_at_most_10_per_second(runs_dir):
    assert KEYPOINTS_MAX_HZ == 10
    engine = make_engine(runs_dir, set_end_sec=30, timing=True)
    steps = [("frames", (curl_frames(2, 30, rep_sec=1.0, lead_sec=0.5), 30))]
    ctx = asyncio.run(run_live(engine, steps))  # run_live 會把整段事件照 C1f 驗一遍
    times = _kp_times(ctx)
    assert len(times) >= 15, f"keypoints={len(times)}"  # 每秒 30 幀、有人入鏡：有在送
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    span = times[-1] - times[0]
    print(f"[kp] 30fps 2.5s → keypoints={len(times)} span={span:.2f}s min_gap={min(gaps):.3f}s")
    assert min(gaps) >= MIN_GAP - JITTER  # 相鄰兩則至少隔 0.1 秒
    for i in range(len(times) - 10):  # 任何一秒內最多 10 則
        assert times[i + 10] - times[i] >= 1.0 - JITTER
    kps = ctx.of_type("keypoints")
    assert all(len(e["kp"]) == 17 for e in kps)
    assert all(
        e["timing"] is not None for e in kps
    )  # GC_LIVE_TIMING=1：和 rep_counted 一樣帶 timing
    assert ctx.of_type("rep_counted")  # 計次照常


def test_no_keypoints_while_nobody_is_in_frame(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=30)
    empty = empty_frames(15, 1.5)
    steps = [
        ("frames", (empty, 15)),
        ("frames", (curl_frames(1, 15, rep_sec=1.5, lead_sec=0.5), 15)),
    ]
    ctx = asyncio.run(run_live(engine, steps))
    # 送幀在 ctx.t0 之後才開始：最後一張空幀排在第 (n-1)/15 秒，之後才有人入鏡
    first_person = ctx.t0 + (len(empty) - 1) / 15
    times = _kp_times(ctx)
    assert times, "有人入鏡之後要送 keypoints"
    print(
        f"[kp] empty 1.5s then a person: keypoints={len(times)} first at +{times[0] - ctx.t0:.2f}s"
    )
    assert min(times) >= first_person  # 沒人的那 1.5 秒一則都沒送
    assert all(e["timing"] is None for e in ctx.of_type("keypoints"))  # 沒開 GC_LIVE_TIMING


def test_only_empty_frames_send_no_keypoints(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=30)
    ctx = asyncio.run(run_live(engine, [("frames", (empty_frames(15, 1.0), 15))]))
    assert len(ctx.taken) >= 10  # 引擎有拿到幀
    assert ctx.of_type("keypoints") == []


@pytest.mark.parametrize("bad", [np.zeros((17, 2)), np.zeros(51), None])
def test_payload_refuses_malformed_arrays(bad):
    assert keypoints_payload(bad, conf_min=0.3) is None
