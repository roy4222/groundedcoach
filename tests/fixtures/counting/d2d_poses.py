"""D2d 測試用的合成姿勢：手機太近（髖、腳在畫面外）、髖點亂跳、彎腰拿放啞鈴。

座標是 0–1 的相對座標（y 大於 1 ＝ 在畫面下方外面），畫面 1000×1000 像素。
score 一律 0.9：模型對畫面外的點也給高可信度（12/10 實測髖點 0.72–0.89），所以不能拿它當閘門。
in_frame 照座標算（模擬 MediaPipe）；`in_frame_known=False` 給 None（模擬 MoveNet、假後端）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from groundedcoach.analysis.frame_processor import (
    GATE_REGISTRY,
    OBSERVER_REGISTRY,
    AnalysisContext,
    AnalysisResult,
    FrameProcessor,
    load_registered,
)
from groundedcoach.config import Settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.schema import KP, FramePose
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS

FPS = 30.0
SIZE = 1000  # 畫面寬高（像素）
SCORE = 0.9
FOREARM = 0.10
TOP_DEG, BOTTOM_DEG = 170.0, 40.0

# 站姿（y, x）：和假後端（vision/fake_pose.py）相同；肩寬／軀幹長 0.5 ⇒ 視角 "34"
STAND = {
    "nose": (0.27, 0.50),
    "left_eye": (0.26, 0.51),
    "right_eye": (0.26, 0.49),
    "left_ear": (0.27, 0.52),
    "right_ear": (0.27, 0.48),
    "left_shoulder": (0.35, 0.55),
    "right_shoulder": (0.35, 0.45),
    "left_elbow": (0.47, 0.55),
    "right_elbow": (0.47, 0.45),
    "left_hip": (0.55, 0.54),
    "right_hip": (0.55, 0.46),
    "left_knee": (0.66, 0.54),
    "right_knee": (0.66, 0.46),
    "left_ankle": (0.77, 0.54),
    "right_ankle": (0.77, 0.46),
}
UPPER = ("nose", "eye", "ear", "shoulder", "elbow")  # 彎腰時跟著肩膀一起動的點
# 手機太近：髖、膝、踝在畫面下方外面（y > 1）；肩寬／軀幹長 0.10／0.75 ⇒ 視角 "side"
CLOSE_LOWER = {"hip": 1.10, "knee": 1.45, "ankle": 1.80}
BEND_DY, BEND_DX = 0.15, 0.12  # 彎腰到底時肩膀往下、往前移多少（上臂長 0.12）


@dataclass(frozen=True)
class Frame:
    elbow_deg: float
    bend: float = 0.0  # 彎腰程度 0–1
    close: bool = False  # 手機太近：髖、膝、踝在畫面外
    hip_dx: float = 0.0  # 髖點左右偏移（畫面外的髖點不可信，會亂跳）
    cam_dy: float = 0.0  # 鏡頭上下移動：所有點一起往下移（剪接片的運鏡）


def keypoints(fr: Frame) -> np.ndarray:
    """(17, 3) 的 (y, x, score)。"""
    kp = np.zeros((17, 3), dtype=np.float32)
    for name, (y, x) in STAND.items():
        joint = name.split("_", 1)[-1]
        if joint in UPPER:
            y, x = y + BEND_DY * fr.bend, x + BEND_DX * fr.bend
        elif fr.close:
            y = CLOSE_LOWER[joint]
        if joint == "hip":
            x += fr.hip_dx
        kp[KP[name]] = (y, x, SCORE)
    th = math.radians(fr.elbow_deg)
    for s in ("left", "right"):
        ey, ex = kp[KP[f"{s}_elbow"], 0], kp[KP[f"{s}_elbow"], 1]
        kp[KP[f"{s}_wrist"]] = (ey - FOREARM * math.cos(th), ex + FOREARM * math.sin(th), SCORE)
    kp[:, 0] += fr.cam_dy
    return kp


def in_frame(kp: np.ndarray) -> np.ndarray:
    """(17,) bool：y、x 都在 0–1（含邊界），和 MediaPipe 後端（keypoint_adapter）同一個判法。"""
    return (kp[:, 0] >= 0) & (kp[:, 0] <= 1) & (kp[:, 1] >= 0) & (kp[:, 1] <= 1)


def _curl_angles(rep_sec: float) -> list[float]:
    n = round(rep_sec * FPS)
    mid, amp = (TOP_DEG + BOTTOM_DEG) / 2, (TOP_DEG - BOTTOM_DEG) / 2
    return [mid + amp * math.cos(2 * math.pi * i / n) for i in range(n)]


def hold(sec: float, **kw) -> list[Frame]:
    """手臂伸直站著（計次停在 TOP）。"""
    return [Frame(TOP_DEG, **kw) for _ in range(round(sec * FPS))]


def curls(n: int, rep_sec: float = 2.0, *, jitter: float = 0.0, **kw) -> list[Frame]:
    """n 下彎舉（手肘 170→40→170）。jitter：髖點每 3 幀偏 jitter、不偏交替（軀幹傾角亂跳）。

    傾角不分左右（和垂直線的夾角），所以是「偏、不偏」交替，不是左右對稱擺。
    """
    out = []
    for _ in range(n):
        for i, deg in enumerate(_curl_angles(rep_sec)):
            dx = jitter if (i // 3) % 2 == 0 else 0.0
            out.append(Frame(deg, hip_dx=dx, **kw))
    return out


def bend_rep(rep_sec: float = 2.0) -> list[Frame]:
    """彎腰拿起／放下啞鈴：肩膀往下再回來，同時手肘也彎到過門檻（計次會當成一下）。"""
    angles = _curl_angles(rep_sec)
    n = len(angles)
    return [Frame(deg, bend=math.sin(math.pi * i / n)) for i, deg in enumerate(angles)]


class ScriptBackend:
    """照 frames 一幀一幀回姿勢的後端（不看影像）；用完之後停在最後一幀。"""

    name = "synthetic_d2d"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, frames: Sequence[Frame], *, in_frame_known: bool = True):
        self.frames = list(frames)
        self.in_frame_known = in_frame_known
        self.calls = 0

    def process(self, rgb_frame, frame_idx: int, t_sec: float) -> FramePose:
        fr = self.frames[min(self.calls, len(self.frames) - 1)]
        self.calls += 1
        kp = keypoints(fr)
        return FramePose(
            frame_idx=frame_idx,
            t_sec=t_sec,
            keypoints=kp,
            frame_w=SIZE,
            frame_h=SIZE,
            in_frame=in_frame(kp) if self.in_frame_known else None,
        )

    def meta(self) -> dict:
        return {"pose": self.name, "onnx": None, "threads": None}

    def close(self) -> None:
        """沒有要釋放的東西。"""


def sequence(*parts: Sequence[Frame], close: bool = False) -> list[Frame]:
    """前後各站 1 秒（close：手機太近），中間接起來。"""
    return [*hold(1.0, close=close), *(f for p in parts for f in p), *hold(1.0, close=close)]


def run_frames(
    frames: Sequence[Frame],
    *,
    exercise: str = "bicep_curl",
    in_frame_known: bool = True,
    observers: Sequence | None = None,
    rep_gates: Sequence | None = None,
    source_type: str = "upload",
) -> AnalysisResult:
    """用逐幀核心跑一段合成序列。observers／rep_gates：None ⇒ 預先登記的那些；[] ⇒ 不掛。"""
    settings = Settings()
    rules = load_exercise(exercise, settings.exercises_dir)
    backend = ScriptBackend(frames, in_frame_known=in_frame_known)
    source = {"type": source_type, "path_or_url": "synthetic.mp4", "license": None}
    ctx = AnalysisContext(
        session_id="d2d-synth",
        exercise=exercise,
        rules=rules,
        counter_mode="hysteresis",
        fps=FPS,
        settings=settings,
        source=source,
        pose_conf_min=backend.conf_min,
    )
    if observers is None:
        observers = load_registered(OBSERVER_REGISTRY, ctx)
    if rep_gates is None:
        rep_gates = load_registered(GATE_REGISTRY, ctx)
    proc = FrameProcessor(
        exercise,
        rules,
        backend,
        observers=observers,
        rep_gates=rep_gates,
        session_id="d2d-synth",
        exercises_dir=settings.exercises_dir,
    )
    blank = np.zeros((2, 2, 3), np.uint8)
    for i in range(len(frames)):
        proc.push(blank, i, i / FPS)
    return proc.finish(source, len(frames) / FPS)
