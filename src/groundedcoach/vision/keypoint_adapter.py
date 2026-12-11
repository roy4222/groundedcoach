"""MediaPipe Pose Landmarker 的 33 點 → 期中 MoveNet 的 17 點 (y, x, score)。

期中的規則、計次、視角判定都建立在 17 點上（schema.KEYPOINT_NAMES）。MediaPipe 的座標順序是
x、y，可信度叫 visibility；這裡換成期中的格式，其餘 16 點（臉、手指、腳跟、腳尖）放
extra_keypoints。座標不夾到 0–1：落在畫面外的點 in_frame 是 False，值原樣保留。

33 點的編號：https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker
不 import mediapipe：輸入是 (33, 4|5) 的陣列，欄位 x, y, z, visibility[, presence]。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from groundedcoach.schema import KEYPOINT_NAMES

# MediaPipe 的 33 點（官方編號順序）
MP_NAMES: tuple[str, ...] = (
    "nose", "left_eye_inner", "left_eye", "left_eye_outer",
    "right_eye_inner", "right_eye", "right_eye_outer", "left_ear", "right_ear",
    "mouth_left", "mouth_right", "left_shoulder", "right_shoulder",
    "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_pinky", "right_pinky", "left_index", "right_index", "left_thumb", "right_thumb",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
    "left_heel", "right_heel", "left_foot_index", "right_foot_index",
)  # fmt: skip

# 期中 17 點依序對到的 MediaPipe 編號（名字相同；左右都是「被拍的人」的左右）
MP_TO_COCO17: tuple[int, ...] = tuple(MP_NAMES.index(n) for n in KEYPOINT_NAMES)
_EXTRA_IDX: tuple[int, ...] = tuple(i for i in range(len(MP_NAMES)) if i not in MP_TO_COCO17)
EXTRA_NAMES: tuple[str, ...] = tuple(MP_NAMES[i] for i in _EXTRA_IDX)

# 輸入欄位
X, Y, VISIBILITY = 0, 1, 3


@dataclass
class AdaptedPose:
    keypoints: np.ndarray  # (17, 3) float32：y, x, score（score＝visibility）
    in_frame: np.ndarray  # (17,) bool：x、y 都在 0–1（含邊界）
    extra_keypoints: dict[str, tuple[float, float, float]] | None  # 名稱 → (y, x, score)


def landmarks_to_array(landmarks) -> np.ndarray:
    """mediapipe 的 NormalizedLandmark 清單 → (33, 5)：x, y, z, visibility, presence。

    visibility／presence 是 None 時當 0（沒有可信度，就不可信）。
    """
    return np.array(
        [(lm.x, lm.y, lm.z, lm.visibility or 0.0, lm.presence or 0.0) for lm in landmarks],
        dtype=np.float64,
    )


def adapt_landmarks(lm: np.ndarray) -> AdaptedPose:
    """(33, 4|5) 的 MediaPipe 點 → AdaptedPose。形狀不對 ⇒ ValueError。"""
    lm = np.asarray(lm, dtype=np.float64)
    if lm.ndim != 2 or lm.shape[0] != len(MP_NAMES) or lm.shape[1] < 4:
        raise ValueError(f"expected MediaPipe landmarks of shape (33, 4|5), got {lm.shape}")
    sel = lm[list(MP_TO_COCO17)]
    keypoints = np.stack([sel[:, Y], sel[:, X], sel[:, VISIBILITY]], axis=1).astype(np.float32)
    in_frame = (sel[:, X] >= 0) & (sel[:, X] <= 1) & (sel[:, Y] >= 0) & (sel[:, Y] <= 1)
    extra = {
        MP_NAMES[i]: (float(lm[i, Y]), float(lm[i, X]), float(lm[i, VISIBILITY]))
        for i in _EXTRA_IDX
    }
    return AdaptedPose(keypoints=keypoints, in_frame=in_frame, extra_keypoints=extra)


def empty_pose() -> AdaptedPose:
    """這一幀沒抓到人：17 點全 0（score 0），全部不在畫面內，沒有額外點。"""
    return AdaptedPose(
        keypoints=np.zeros((len(KEYPOINT_NAMES), 3), dtype=np.float32),
        in_frame=np.zeros(len(KEYPOINT_NAMES), dtype=bool),
        extra_keypoints=None,
    )
