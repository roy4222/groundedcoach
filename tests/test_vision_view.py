"""AC-08 視角判定：合成比值＋真影片（slow）。"""

from __future__ import annotations

import numpy as np
import pytest

from groundedcoach.schema import KP
from groundedcoach.vision.view import FRONT_MIN, classify_view, shoulder_torso_ratio


def _kp_with_ratio(ratio: float, w: int = 1000, h: int = 1000, torso_px: float = 300) -> np.ndarray:
    kp = np.full((17, 3), 0.9, dtype=np.float32)
    half = ratio * torso_px / 2
    cx, sy, hy = 500, 300, 300 + torso_px
    kp[KP["left_shoulder"]] = (sy / h, (cx + half) / w, 0.9)
    kp[KP["right_shoulder"]] = (sy / h, (cx - half) / w, 0.9)
    kp[KP["left_hip"]] = (hy / h, (cx + half * 0.8) / w, 0.9)
    kp[KP["right_hip"]] = (hy / h, (cx - half * 0.8) / w, 0.9)
    return kp


@pytest.mark.parametrize(("ratio", "view"), [(0.8, "front"), (0.45, "34"), (0.15, "side")])
def test_synthetic_ratios(ratio, view):
    r = shoulder_torso_ratio(_kp_with_ratio(ratio), 1000, 1000)
    assert r == pytest.approx(ratio, abs=1e-4)
    got, conf = classify_view([r] * 5)
    assert got == view
    assert 0.0 < conf <= 1.0


def test_ratio_uses_pixels_not_relative():
    """非正方形畫面：相對座標要乘寬高才比得對。"""
    kp = _kp_with_ratio(0.7, w=1280, h=720)
    assert shoulder_torso_ratio(kp, 1280, 720) == pytest.approx(0.7, abs=1e-4)


def test_low_conf_torso_gives_none():
    kp = _kp_with_ratio(0.7)
    kp[KP["left_hip"], 2] = 0.1
    assert shoulder_torso_ratio(kp, 1000, 1000) is None


def test_all_none_is_unknown():
    assert classify_view([None, None]) == ("unknown", 0.0)
    assert classify_view([]) == ("unknown", 0.0)


def test_median_and_confidence():
    view, conf = classify_view([0.9, 0.9, 0.1, None])  # 中位數 0.9
    assert view == "front"
    assert conf == pytest.approx(1.0)
    view, conf = classify_view([FRONT_MIN + 0.02])
    assert view == "front" and conf == pytest.approx(0.02 / 0.15)
    assert FRONT_MIN == 0.66  # calibrated（spec §2）
    assert classify_view([0.611])[0] == "34"  # kimmerle crop 中位數


# ---- 真影片（slow）----

REAL = [
    ("bicep_curl/bicep_curl_front_half_full_isohold_emily_yt-4FVoeYP6ywM.mp4", True),
    ("bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4", False),
    ("squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4", False),
]


@pytest.mark.slow
@pytest.mark.parametrize(("rel", "is_front"), REAL, ids=["emily", "kimmerle", "coachmisch"])
def test_real_video_view(rel, is_front, video_path, pose_onnx, settings):
    from groundedcoach.vision.pose import MoveNetORT
    from groundedcoach.vision.tracker import PrimaryPersonTracker
    from groundedcoach.vision.video import iter_frames

    tr = PrimaryPersonTracker(MoveNetORT(pose_onnx, settings))
    ratios = []
    for i, t, rgb in iter_frames(video_path(rel), max_fps=10):
        p = tr.process(rgb, i, t)
        ratios.append(shoulder_torso_ratio(p.keypoints, p.frame_w, p.frame_h))
    view, conf = classify_view(ratios)
    med = np.median([r for r in ratios if r is not None])
    print(f"{rel}: view={view} conf={conf:.2f} median_ratio={med:.3f}")
    assert (view == "front") is is_front
