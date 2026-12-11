"""姿勢：MoveNet 17 點、視角、左右邊、一幀的姿勢 FramePose。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

# ---- MoveNet 17 點（COCO 順序，form_standards §0.1） ----
KEYPOINT_NAMES: tuple[str, ...] = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
)  # fmt: skip
KP = {name: i for i, name in enumerate(KEYPOINT_NAMES)}

View = Literal["front", "side", "34", "unknown"]
Side = Literal["left", "right", "both"]


@dataclass
class FramePose:
    """一幀的姿勢。keypoints 形狀 (17, 3) = (y, x, score)，y／x 為 0–1 的影像相對座標。"""

    frame_idx: int
    t_sec: float
    keypoints: np.ndarray  # shape (17, 3), float32, columns y, x, score；y／x 是「原始幀」相對座標
    frame_w: int = 0  # 原始幀寬（像素）；算距離時 x*frame_w、y*frame_h
    frame_h: int = 0
    crop_box: tuple[float, float, float, float] | None = None  # (y0, x0, y1, x1) 相對座標
    pose_ms: float = 0.0  # 這一幀 ORT 推論耗時
    # 以下兩欄由 ROY-674（姿勢後端介面）新增；MoveNet 與 fake 都給 None。
    # extra_keypoints：17 點以外的點，名稱 → (y, x, score)，座標規則同 keypoints。
    extra_keypoints: dict[str, tuple[float, float, float]] | None = None
    # in_frame：shape (17,) bool，這個點有沒有落在畫面內；後端分不出來 ⇒ None。
    # 可信度高不代表點在畫面內（12/10 MediaPipe 實測），所以另外給這欄，不拿 score 當閘門。
    in_frame: np.ndarray | None = None
