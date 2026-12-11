"""視角判定：只靠肩寬／軀幹長一個比值（docs/spec.md §6.1；門檻依 §2 實測）。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from groundedcoach.schema import KP, View

FRONT_MIN = 0.66  # calibrated：tracker crop 實測正面 0.716–0.753、非正面 0.515–0.611（spec §2）
SIDE_MAX = 0.30  # proposed：3/4 與側 0.43–0.50 落在中間帶（已知限制，spec §2 末）
CONF_SPAN = 0.15


@dataclass(frozen=True)
class ViewThresholds:
    """正面與側面的比值門檻；每個姿勢後端各給一組（PoseBackend.view_thresholds）。"""

    front_min: float = FRONT_MIN  # 比值 ≥ front_min ⇒ front
    side_max: float = SIDE_MAX  # 比值 ≤ side_max ⇒ side；中間 ⇒ "34"
    conf_span: float = CONF_SPAN  # 離最近門檻多遠算信心 1.0


DEFAULT_VIEW_THRESHOLDS = ViewThresholds()  # 期中 MoveNet 的值

_TORSO = ("left_shoulder", "right_shoulder", "left_hip", "right_hip")


def shoulder_torso_ratio(
    kp: np.ndarray, frame_w: int, frame_h: int, conf_min: float = 0.3
) -> float | None:
    """肩寬／軀幹長（像素距離）；軀幹四點任一 score < conf_min → None。"""
    idx = [KP[n] for n in _TORSO]
    if np.any(kp[idx, 2] < conf_min):
        return None
    px = np.stack([kp[idx, 1] * frame_w, kp[idx, 0] * frame_h], axis=1)
    shoulder_w = np.linalg.norm(px[0] - px[1])
    torso = np.linalg.norm((px[0] + px[1]) / 2 - (px[2] + px[3]) / 2)
    if torso <= 0:
        return None
    return float(shoulder_w / torso)


def classify_view(
    ratios: Sequence[float | None], thresholds: ViewThresholds = DEFAULT_VIEW_THRESHOLDS
) -> tuple[View, float]:
    th = thresholds
    vals = [r for r in ratios if r is not None]
    if not vals:
        return "unknown", 0.0
    r = float(np.median(vals))
    if r >= th.front_min:
        view: View = "front"
    elif r <= th.side_max:
        view = "side"
    else:
        view = "34"
    nearest = min((th.front_min, th.side_max), key=lambda t: abs(r - t))
    return view, min(1.0, abs(r - nearest) / th.conf_span)
