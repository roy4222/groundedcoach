"""切每一下：把快取的關鍵點重播進 ROY-684 的 FrameProcessor（和上傳、即時同一份計次核心）。

不重跑姿勢模型：ReplayBackend 依 frame_idx 交回快取裡的那一幀；conf_min、view_thresholds、meta
照抄當初算快取的那個後端，計次結果才和直接分析影片一樣（tests/evalkit/test_segment.py）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from groundedcoach.analysis.frame_processor import FrameProcessor
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.evalkit.cache import PoseTrack
from groundedcoach.schema import FramePose, RepRow
from groundedcoach.vision.backends import PoseBackend
from groundedcoach.vision.view import ViewThresholds

_NO_IMAGE = np.zeros((1, 1, 3), np.uint8)  # 重播不需要影像；FrameProcessor 只把它轉給觀察者


class ReplayBackend:
    """PoseBackend 的形狀（ROY-674）；like＝當初算快取的後端（只讀它的設定，不呼叫）。"""

    def __init__(self, track: PoseTrack, *, like: PoseBackend):
        self.name: str = like.name
        self.conf_min: float = like.conf_min
        self.view_thresholds: ViewThresholds = like.view_thresholds
        self._meta = dict(like.meta())
        self._poses = {p.frame_idx: p for p in track.poses()}

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        pose = self._poses.get(frame_idx)
        if pose is None:
            raise GCError(f"快取裡沒有第 {frame_idx} 幀（t={t_sec:.3f}s）")
        return pose

    def meta(self) -> dict[str, Any]:
        return dict(self._meta)

    def close(self) -> None:
        pass


def count_reps(
    track: PoseTrack, exercise: str, rules: ExerciseRules, like: PoseBackend, exercises_dir: Path
) -> list[RepRow]:
    """一支影片的每一下（含被退的；counted 欄分得出來）。"""
    fp = FrameProcessor(
        exercise, rules, ReplayBackend(track, like=like), exercises_dir=exercises_dir
    )
    for pose in track.poses():
        fp.push(_NO_IMAGE, pose.frame_idx, pose.t_sec)
    return fp.rows
