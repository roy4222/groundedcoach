"""ROY-670：MediaPipe 33 點 → 期中 17 點 (y, x, score) 的轉接。不需要裝 mediapipe。"""

from __future__ import annotations

import numpy as np
import pytest

from groundedcoach.schema import KEYPOINT_NAMES
from groundedcoach.vision.keypoint_adapter import (
    EXTRA_NAMES,
    MP_NAMES,
    MP_TO_COCO17,
    AdaptedPose,
    adapt_landmarks,
    empty_pose,
)

# 票面寫死的順序：期中 17 點依序對到 MediaPipe 的這些編號
TICKET_ORDER = (0, 2, 5, 7, 8, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)


def _fake_landmarks() -> np.ndarray:
    """33 點假資料，欄位照 MediaPipe：x, y, z, visibility, presence。每個點的值都不同。"""
    i = np.arange(33, dtype=np.float64)
    return np.stack(
        [
            0.10 + i * 0.02,  # x：0.10–0.74，全在畫面內
            0.05 + i * 0.025,  # y：0.05–0.85
            -i * 0.01,  # z
            0.30 + i * 0.02,  # visibility：0.30–0.94
            0.99 - i * 0.01,  # presence
        ],
        axis=1,
    )


def test_index_table_matches_ticket():
    assert MP_TO_COCO17 == TICKET_ORDER
    assert len(MP_NAMES) == 33


def test_names_line_up_with_midterm_17():
    """MediaPipe 的名字和期中的名字逐一相同（nose、left_eye…right_ankle）。"""
    assert tuple(MP_NAMES[i] for i in MP_TO_COCO17) == KEYPOINT_NAMES


def test_adapt_picks_17_in_order_and_swaps_to_yx_score():
    lm = _fake_landmarks()
    out = adapt_landmarks(lm)
    assert isinstance(out, AdaptedPose)
    assert out.keypoints.shape == (17, 3)
    assert out.keypoints.dtype == np.float32
    for k, mp_idx in enumerate(TICKET_ORDER):
        y, x, score = out.keypoints[k]
        assert y == pytest.approx(lm[mp_idx, 1], abs=1e-6)  # 第 0 欄是 y
        assert x == pytest.approx(lm[mp_idx, 0], abs=1e-6)  # 第 1 欄是 x
        assert score == pytest.approx(lm[mp_idx, 3], abs=1e-6)  # score 用 visibility，不是 presence


def test_left_stays_left():
    """MediaPipe 的 left_shoulder（11）→ 期中的 left_shoulder（5），沒有左右對調。"""
    lm = _fake_landmarks()
    out = adapt_landmarks(lm)
    for name, mp_idx in (
        ("left_shoulder", 11),
        ("right_shoulder", 12),
        ("left_hip", 23),
        ("right_hip", 24),
    ):
        k = KEYPOINT_NAMES.index(name)
        assert out.keypoints[k, 1] == pytest.approx(lm[mp_idx, 0], abs=1e-6)


def test_in_frame_false_outside_0_1():
    lm = _fake_landmarks()
    lm[15, 1] = 1.2  # 左腕 y 超出下緣
    lm[16, 0] = -0.05  # 右腕 x 超出左緣
    lm[27, 0] = 1.0  # 左踝剛好在邊上：算在畫面內
    lm[27, 1] = 0.0
    lm[15, 3] = 0.99  # 可信度高也一樣是畫面外
    out = adapt_landmarks(lm)
    assert out.in_frame.shape == (17,)
    assert out.in_frame.dtype == bool
    outside = {KEYPOINT_NAMES[k] for k in np.flatnonzero(~out.in_frame)}
    assert outside == {"left_wrist", "right_wrist"}
    # 座標原樣保留，不夾到 0–1（D2d 要看原值判斷）
    assert out.keypoints[KEYPOINT_NAMES.index("left_wrist"), 0] == pytest.approx(1.2)
    # 可信度不因畫面外而改
    assert out.keypoints[KEYPOINT_NAMES.index("left_wrist"), 2] == pytest.approx(0.99)


def test_extra_keypoints_hold_the_other_16():
    lm = _fake_landmarks()
    out = adapt_landmarks(lm)
    assert set(out.extra_keypoints) == set(EXTRA_NAMES)
    assert len(EXTRA_NAMES) == 16
    assert {"left_heel", "right_heel", "left_foot_index", "right_foot_index"} <= set(EXTRA_NAMES)
    assert not set(EXTRA_NAMES) & set(KEYPOINT_NAMES)
    heel = MP_NAMES.index("left_heel")
    assert heel == 29
    y, x, score = out.extra_keypoints["left_heel"]
    assert (y, x, score) == pytest.approx((lm[heel, 1], lm[heel, 0], lm[heel, 3]))
    assert all(isinstance(v, float) for v in out.extra_keypoints["left_heel"])


def test_accepts_four_columns_without_presence():
    out = adapt_landmarks(_fake_landmarks()[:, :4])
    assert out.keypoints.shape == (17, 3)


@pytest.mark.parametrize("shape", [(17, 5), (33, 3), (33,)])
def test_rejects_wrong_shape(shape):
    with pytest.raises(ValueError):
        adapt_landmarks(np.zeros(shape))


def test_empty_pose_when_nobody_found():
    out = empty_pose()
    assert out.keypoints.shape == (17, 3)
    assert not out.keypoints.any()
    assert not out.in_frame.any()
    assert out.extra_keypoints is None
