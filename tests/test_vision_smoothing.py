"""AC-05：5 幀中位數吃掉單幀尖峰；score 不平滑。"""

from __future__ import annotations

import numpy as np

from groundedcoach.vision.smoothing import KeypointSmoother


def _kp(x: float, score: float = 0.9) -> np.ndarray:
    kp = np.zeros((17, 3), dtype=np.float32)
    kp[:, 0] = 0.3
    kp[:, 1] = x
    kp[:, 2] = score
    return kp


def test_median_removes_single_spike():
    sm = KeypointSmoother(window=5)
    xs = [0.5, 0.5, 0.9, 0.5, 0.5]
    outs = [sm.push(_kp(x))[:, 1] for x in xs]
    assert np.allclose(outs[2], 0.5)  # 尖峰那幀當下就被壓掉
    assert np.allclose(outs[4], 0.5)  # 窗滿（中心是尖峰那幀）輸出 0.5


def test_partial_window_uses_available_frames():
    sm = KeypointSmoother(window=5)
    seq = [0.1, 0.2, 0.9, 0.4]
    for i, x in enumerate(seq):
        out = sm.push(_kp(x))
        assert np.allclose(out[:, 1], np.median(seq[: i + 1]))


def test_window_slides():
    sm = KeypointSmoother(window=5)
    for x in [0.9, 0.9, 0.9, 0.1, 0.1, 0.1, 0.1, 0.1]:
        out = sm.push(_kp(x))
    assert np.allclose(out[:, 1], 0.1)


def test_score_not_smoothed():
    sm = KeypointSmoother(window=5)
    for s in [0.9, 0.9, 0.9]:
        sm.push(_kp(0.5, s))
    out = sm.push(_kp(0.5, 0.1))
    assert np.allclose(out[:, 2], 0.1)
