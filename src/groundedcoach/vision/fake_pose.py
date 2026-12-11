"""假姿勢模型：合成「N 下彎舉」的 17 點，讓 pipeline／CLI 不需真模型（spec §12、AC-30）。

肘角序列來自套件內的 `vision/_synth.py:curl_sequence`（裝成 wheel 也讀得到）；再反推座標：
肩、肘固定，腕繞肘轉。座標是正方形輸入的相對座標，score 全 0.9。
`PoseModel.infer` 只收影像，所以用內建的呼叫計數當 frame_idx；要配
`TrackerConfig(lost_frames=0)`（永遠全幀），座標才不會被 crop 換算漂移（見 vision/backends/fake.py）。
"""

from __future__ import annotations

import math

import numpy as np

from groundedcoach.config import PACKAGE_DIR
from groundedcoach.schema import KP
from groundedcoach.vision._synth import curl_sequence

SYNTH_PATH = (
    PACKAGE_DIR / "vision" / "_synth.py"
)  # 合成序列在套件裡（期中在 tests/，裝成 wheel 就找不到）
SCORE = 0.9
FOREARM = 0.10  # 前臂長（正方形相對）

# 站姿（y, x），正方形相對座標；肩寬／軀幹長 = 0.10／0.20 = 0.5（判成 "34"）
_BODY = {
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


def curl_keypoints(elbow_deg: float) -> np.ndarray:
    """肘角 → (17,3)。上臂垂直向下；腕方向＝從「肘→肩」(向上) 轉 elbow_deg 度、往 +x 方向。"""
    kp = np.zeros((17, 3), dtype=np.float32)
    for name, (y, x) in _BODY.items():
        kp[KP[name]] = (y, x, SCORE)
    th = math.radians(elbow_deg)
    for s in ("left", "right"):
        ey, ex = _BODY[f"{s}_elbow"]
        kp[KP[f"{s}_wrist"]] = (ey - FOREARM * math.cos(th), ex + FOREARM * math.sin(th), SCORE)
    return kp


class FakeSinePose:
    """對任何影像回傳第 k 次呼叫對應的合成彎舉姿勢；序列結束後停在 top。"""

    def __init__(
        self,
        fps: float = 30.0,
        reps: int = 5,
        rep_sec: float = 2.0,
        bottom_deg: float = 40.0,
        top_deg: float = 170.0,
        input_size: int = 192,
    ):
        seq = curl_sequence(reps, fps, bottom_deg, top_deg, rep_sec)
        self.angles = [top_deg if v is None else float(v) for _, v in seq]
        self.top_deg = float(top_deg)
        self.input_size = input_size
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        k = self.calls
        self.calls += 1
        deg = self.angles[k] if k < len(self.angles) else self.top_deg
        return curl_keypoints(deg)
