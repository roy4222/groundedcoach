"""AC-10 角度與幾何；features／counter_feature 的單元測試。"""

import math

import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.geometry import (
    angle,
    shin_tilt_deg,
    to_px,
    torso_length,
    trunk_tilt_deg,
    visible,
)
from groundedcoach.counting.rules import load_exercise
from groundedcoach.schema import KP, FramePose


def _px(**pts) -> np.ndarray:
    px = np.zeros((17, 2))
    for name, (x, y) in pts.items():
        px[KP[name]] = (x, y)
    return px


def test_angle_right_and_straight():
    assert angle((0, 0), (1, 0), (1, 1)) == pytest.approx(90, abs=1e-6)
    assert angle((0, 0), (1, 0), (2, 0)) == pytest.approx(180, abs=1e-6)
    assert angle((1, 0), (0, 0), (1, 0)) == pytest.approx(0, abs=1e-6)
    assert math.isnan(angle((0, 0), (0, 0), (1, 1)))


def test_torso_length():
    px = _px(left_shoulder=(0, 0), right_shoulder=(2, 0), left_hip=(0, 2), right_hip=(2, 2))
    assert torso_length(px) == pytest.approx(2.0)


def test_trunk_tilt_vertical_and_horizontal():
    upright = _px(left_shoulder=(5, 0), left_hip=(5, 10), right_shoulder=(7, 0), right_hip=(7, 10))
    assert trunk_tilt_deg(upright, "left") == pytest.approx(0.0, abs=1e-6)
    assert trunk_tilt_deg(upright, "both") == pytest.approx(0.0, abs=1e-6)
    flat = _px(left_shoulder=(0, 10), left_hip=(10, 10))
    assert trunk_tilt_deg(flat, "left") == pytest.approx(90.0, abs=1e-6)
    lean = _px(right_shoulder=(10, 0), right_hip=(0, 10))
    assert trunk_tilt_deg(lean, "right") == pytest.approx(45.0, abs=1e-6)


def test_shin_tilt():
    px = _px(left_knee=(10, 0), left_ankle=(0, 10))
    assert shin_tilt_deg(px, "left") == pytest.approx(45.0, abs=1e-6)


def test_to_px_and_visible():
    kp = np.zeros((17, 3))
    kp[KP["left_elbow"]] = (0.5, 0.25, 0.9)  # y, x, score
    px = to_px(kp, 400, 200)
    assert tuple(px[KP["left_elbow"]]) == (100.0, 100.0)
    assert visible(kp, ["left_elbow"], 0.3)
    assert not visible(kp, ["left_elbow", "left_wrist"], 0.3)


def _curl_pose(elbow_deg: float, score_left: float = 0.1) -> FramePose:
    """右臂：肩 (x=0.5,y=0.3)、肘在正下方、腕繞肘轉 elbow_deg；左側 score 低。"""
    kp = np.full((17, 3), 0.0)
    kp[:, 2] = score_left
    sh, el = np.array([0.3, 0.5]), np.array([0.5, 0.5])
    rad = math.radians(elbow_deg)
    # 肘→肩向量是 (−0.2, 0)（y 向上）；腕在肘角 elbow_deg 處
    wr = el + 0.2 * np.array([-math.cos(rad), math.sin(rad)])
    for name, (y, x) in {
        "right_shoulder": sh,
        "right_elbow": el,
        "right_wrist": wr,
        "right_hip": (0.7, 0.5),
        "left_shoulder": (0.3, 0.45),
        "left_hip": (0.7, 0.45),
    }.items():
        kp[KP[name]] = (y, x, 0.9 if name.startswith("right") else score_left)
    return FramePose(frame_idx=0, t_sec=0.0, keypoints=kp, frame_w=100, frame_h=100)


def test_frame_features_curl_and_counter_feature():
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    f = frame_features(_curl_pose(60.0), "bicep_curl", 0.3)
    assert f["elbow_angle_right"] == pytest.approx(60.0, abs=1e-6)
    assert f["elbow_angle_left"] is None  # 左側 score 0.1 看不到
    assert f["upper_arm_angle_right"] == pytest.approx(0.0, abs=1e-6)
    assert f["trunk_tilt"] == pytest.approx(0.0, abs=1e-6)
    assert f["torso_len"] == pytest.approx(40.0)
    assert counter_feature(f, rules) == (pytest.approx(60.0), "right")
    blind = frame_features(_curl_pose(60.0), "bicep_curl", 0.95)
    assert blind["elbow_angle_right"] is None
    assert counter_feature(blind, rules) == (None, "both")


def test_counter_feature_policies():
    rules = load_exercise("squat", EXERCISES_DIR)  # deepest：信心差 0.4 > margin，結果同 best
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0, "side_conf_left": 0.4}
    f["side_conf_right"] = 0.8
    assert counter_feature(f, rules) == (140.0, "right")
    rules.counter["side_policy"] = "min"
    assert counter_feature(f, rules) == (100.0, "left")
