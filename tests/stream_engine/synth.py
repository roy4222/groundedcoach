"""合成彎舉的影格：肘角寫在畫面的灰階裡，假後端看影像算姿勢（不靠呼叫次數）。

期中的假後端（FakeSinePose）用「第幾次呼叫」決定角度，丟幀時就對不上時間；即時模式會丟幀，
所以這裡改成看影像：灰階值＝肘角（度），全黑＝沒有人入鏡（17 點信心都是 0）。
人物鎖定與 5 幀平滑和假後端同一套（PrimaryPersonTracker＋KeypointSmoother）。
"""

from __future__ import annotations

import time
from pathlib import Path

import cv2
import numpy as np

from groundedcoach.schema import FramePose
from groundedcoach.vision._synth import curl_sequence
from groundedcoach.vision.fake_pose import curl_keypoints
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS

SIDE = 64  # 正方形：letterbox 不補邊


def angle_frame(deg: float | None) -> np.ndarray:
    level = 0 if deg is None else int(round(deg))
    return np.full((SIDE, SIDE, 3), level, np.uint8)


def curl_frames(
    reps: int,
    fps: float,
    *,
    rep_sec: float = 1.5,
    lead_sec: float = 1.0,
    tail_sec: float = 0.0,
) -> list[np.ndarray]:
    """N 下彎舉（170°→40°→170°）；前面 lead_sec、後面再站著不動 tail_sec。"""
    seq = curl_sequence(reps, fps, 40.0, 170.0, rep_sec, lead_sec=lead_sec)
    frames = [angle_frame(v) for _, v in seq]
    frames += [angle_frame(170.0)] * round(tail_sec * fps)
    return frames


def empty_frames(fps: float, seconds: float) -> list[np.ndarray]:
    """全程沒有人入鏡。"""
    return [angle_frame(None)] * round(seconds * fps)


class _AngleModel:
    input_size = SIDE

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        h, w = rgb_square.shape[:2]
        level = float(rgb_square[h // 2, w // 2, 0])
        if level < 10:
            return np.zeros((17, 3), np.float32)
        return curl_keypoints(level)


def _wait_until(deadline: float) -> None:
    """分小段睡到截止時間。macOS 對背景程序會合併計時器，一次 sleep(0.15) 實測睡了約 0.29 秒。"""
    while (left := deadline - time.perf_counter()) > 0:
        time.sleep(min(left, 0.002))


class AngleImageBackend:
    """PoseBackend：看影格灰階算肘角。delay_sec>0 時每幀故意拖慢（測不堆積）。"""

    name = "synthetic_angle"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, delay_sec: float = 0.0):
        self.delay_sec = delay_sec
        self.tracker = PrimaryPersonTracker(
            _AngleModel(), TrackerConfig(lost_frames=0), KeypointSmoother()
        )
        self.closed = False

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        if self.delay_sec:
            _wait_until(time.perf_counter() + self.delay_sec)
        return self.tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict:
        return {"pose": self.name, "onnx": None, "threads": 1}

    def close(self) -> None:
        self.closed = True


def write_video(path: Path, frames: list[np.ndarray], fps: float) -> Path:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (SIDE, SIDE))
    for f in frames:
        w.write(f)
    w.release()
    return path
