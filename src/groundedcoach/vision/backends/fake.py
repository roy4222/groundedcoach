"""假後端 ＝ 期中的 FakeSinePose ＋ PrimaryPersonTracker(lost_frames=0) ＋ 5 幀平滑。

不看影像，回合成的 N 下彎舉（GC_FAKE_REPS，預設 5）；走路骨架、CI、Pi 部署都靠它。
FakeSinePose 回的是全幀座標：tracker 永遠全幀、不建 crop（spec §6.1 lost_frames=0）。
"""

from __future__ import annotations

import numpy as np

from groundedcoach.schema import FramePose
from groundedcoach.vision.fake_pose import FakeSinePose
from groundedcoach.vision.settings import PoseSettings
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS

NAME = "fake"


class FakeBackend:
    name = "fake_sine"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3  # 和 MoveNet 相同；假姿勢的 score 全是 0.9

    def __init__(self, settings: PoseSettings, fps: float = 30.0):
        self.model = FakeSinePose(fps=fps or 30.0, reps=settings.fake_reps)
        self.tracker = PrimaryPersonTracker(
            self.model, TrackerConfig(lost_frames=0), KeypointSmoother()
        )
        self._threads = settings.base.ort_intra_threads

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        return self.tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict:
        return {"pose": self.name, "onnx": None, "threads": self._threads}

    def close(self) -> None:
        """沒有要釋放的東西。"""


def create(settings: PoseSettings, fps: float) -> FakeBackend:
    return FakeBackend(settings, fps)
