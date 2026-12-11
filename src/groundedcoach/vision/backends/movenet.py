"""MoveNet 後端 ＝ 期中的 MoveNetORT ＋ PrimaryPersonTracker ＋ 5 幀平滑包起來。

vision/pose.py、tracker.py、smoothing.py 都不改。版本由 GC_MOVENET_VARIANT（或舊變數
GC_POSE_MODEL）決定；onnx 路徑照期中規則：GC_POSE_ONNX 有設就用它，否則
<GC_MODEL_DIR>/115T|115L/model_float32.onnx。
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose
from groundedcoach.vision.calibration import backend_conf_min
from groundedcoach.vision.pose import MoveNetORT
from groundedcoach.vision.settings import MOVENET_VARIANTS, PoseSettings
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS

NAME = "movenet"
CONF_MIN = 0.3  # 期中的值（exercises/bicep_curl/rules.json counter.conf_min）


def _onnx_label(onnx: Path, model_dir: Path) -> str:
    """session 不放絕對路徑（spec §5）：model_dir 底下 ⇒ 相對路徑，否則只留檔名。"""
    try:
        return Path(onnx).resolve().relative_to(Path(model_dir).resolve()).as_posix()
    except (ValueError, OSError):
        return Path(onnx).name


class MoveNetBackend:
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = CONF_MIN

    def __init__(self, settings: PoseSettings, fps: float = 30.0):
        variant = settings.movenet_variant
        if variant not in MOVENET_VARIANTS:
            raise GCError(
                f"unknown GC_MOVENET_VARIANT: {variant} (known: {', '.join(MOVENET_VARIANTS)})"
            )
        base = settings.base
        self.name = f"movenet_{variant}"
        # 校正檔（vision/backends/calibration.json）有這個模型就用那個值，沒有就是期中的 0.3；
        # 先讀（壞檔在載模型前就擋），人物追蹤也用同一個值
        self.conf_min = backend_conf_min(self.name, CONF_MIN)
        onnx = dataclasses.replace(base, pose_model=variant).resolved_pose_onnx
        self.model = MoveNetORT(onnx, base)  # onnx 不存在 ⇒ GCError
        self.tracker = PrimaryPersonTracker(
            self.model, TrackerConfig(conf_min=self.conf_min), KeypointSmoother()
        )
        self._meta = {
            "pose": self.name,
            "onnx": _onnx_label(onnx, base.resolved_model_dir),
            "threads": base.ort_intra_threads,
        }

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        return self.tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict:
        return dict(self._meta)

    def close(self) -> None:
        """ORT session 隨物件回收；這裡沒有要另外釋放的東西。"""


def create(settings: PoseSettings, fps: float) -> MoveNetBackend:
    return MoveNetBackend(settings, fps)
