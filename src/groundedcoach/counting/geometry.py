"""幾何：關節角、軀幹長、傾角。全部用像素座標（form_standards §0.2）。"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

from groundedcoach.schema import KP


def to_px(kp: np.ndarray, frame_w: int, frame_h: int) -> np.ndarray:
    """(17,3) [y,x,score] 相對座標 → (17,2) [x,y] 像素。寬高為 0（未知）時當 1。"""
    w = frame_w or 1
    h = frame_h or 1
    kp = np.asarray(kp, dtype=np.float64)
    return np.stack([kp[:, 1] * w, kp[:, 0] * h], axis=1)


def angle(a: Sequence[float], b: Sequence[float], c: Sequence[float]) -> float:
    """以 b 為頂點、向量 ba 與 bc 的夾角（度，0–180）。任一向量長度 0 ⇒ nan。"""
    ba = np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    bc = np.asarray(c, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    n = float(np.linalg.norm(ba) * np.linalg.norm(bc))
    if n == 0.0:
        return math.nan
    cos = float(np.dot(ba, bc)) / n
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def _mid(px: np.ndarray, a: str, b: str) -> np.ndarray:
    return (px[KP[a]] + px[KP[b]]) / 2.0


def torso_length(px: np.ndarray) -> float:
    """肩中點到髖中點的距離。"""
    sh = _mid(px, "left_shoulder", "right_shoulder")
    hp = _mid(px, "left_hip", "right_hip")
    return float(np.linalg.norm(sh - hp))


def _tilt_from_vertical(top: np.ndarray, bottom: np.ndarray) -> float:
    """bottom→top 向量與「向上」(0,-1) 的夾角（影像 y 向下）。"""
    return angle(bottom + np.array([0.0, -1.0]), bottom, top)


def trunk_tilt_deg(px: np.ndarray, side: str) -> float:
    """肩-髖連線對垂直的角度。side 為 left／right 用該側；其他（both）用兩側中點。"""
    if side in ("left", "right"):
        return _tilt_from_vertical(px[KP[f"{side}_shoulder"]], px[KP[f"{side}_hip"]])
    return _tilt_from_vertical(
        _mid(px, "left_shoulder", "right_shoulder"), _mid(px, "left_hip", "right_hip")
    )


def shin_tilt_deg(px: np.ndarray, side: str) -> float:
    """膝-踝連線對垂直的角度。"""
    return _tilt_from_vertical(px[KP[f"{side}_knee"]], px[KP[f"{side}_ankle"]])


def visible(kp: np.ndarray, joints: list[str], conf_min: float) -> bool:
    """joints 全部 score ≥ conf_min。"""
    return all(float(kp[KP[j], 2]) >= conf_min for j in joints)
