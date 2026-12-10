"""AC-06 主要人物鎖定（假模型）、AC-07 Sandburg 鏡子影片（slow）。"""

from __future__ import annotations

import numpy as np
import pytest

from groundedcoach.schema import KP
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig

W, H = 640, 360
MAIN_BOX = (0.2, 0.45, 0.8, 0.55)  # (y0,x0,y1,x1) 原始幀相對：主角，白色
MIRROR_BOX = (0.2, 0.88, 0.8, 0.96)  # 右緣倒影，灰色
WHITE, GRAY = 255, 128


def _draw_scene() -> np.ndarray:
    img = np.zeros((H, W, 3), dtype=np.uint8)
    for (y0, x0, y1, x1), v in ((MAIN_BOX, WHITE), (MIRROR_BOX, GRAY)):
        img[int(y0 * H) : int(y1 * H), int(x0 * W) : int(x1 * W)] = v
    return img


def _blob(mask: np.ndarray, min_px: int = 20):
    ys, xs = np.nonzero(mask)
    if ys.size < min_px:
        return None
    return ys.min(), xs.min(), ys.max() + 1, xs.max() + 1


def _person(box, s: int) -> np.ndarray:
    """方塊 (y0,x0,y1,x1)（輸入正方形像素）→ 17 點，相對正方形。"""
    y0, x0, y1, x1 = box
    hh, ww = y1 - y0, x1 - x0
    kp = np.zeros((17, 3), dtype=np.float32)
    kp[:, 2] = 0.9
    kp[:, 1] = (x0 + x1) / 2
    kp[:, 0] = y0 + 0.05 * hh
    for name, fy, fx in (
        ("left_shoulder", 0.15, 0.9), ("right_shoulder", 0.15, 0.1),
        ("left_elbow", 0.35, 1.0), ("right_elbow", 0.35, 0.0),
        ("left_wrist", 0.5, 1.0), ("right_wrist", 0.5, 0.0),
        ("left_hip", 0.55, 0.8), ("right_hip", 0.55, 0.2),
        ("left_knee", 0.78, 0.8), ("right_knee", 0.78, 0.2),
        ("left_ankle", 1.0, 0.8), ("right_ankle", 1.0, 0.2),
    ):  # fmt: skip
        kp[KP[name]] = (y0 + fy * hh, x0 + fx * ww, 0.9)
    kp[:, :2] /= s
    return kp


class FakeTwoPersonModel:
    """用影像內容分辨全幀或 crop：兩個方塊都看得到＝全幀。

    第 1 次全幀回中央人（白），之後全幀都回右緣倒影（灰）；crop 裡只有哪個就回哪個。
    """

    input_size = 192

    def __init__(self):
        self.full_calls = 0
        self.last_run_ms = 1.25

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        v = rgb_square[..., 0].astype(int)
        white = _blob(v > 200)
        gray_mask = (v > 90) & (v < 170)
        if white is not None:  # 白塊縮放後的模糊邊不算灰塊
            gray_mask[:, max(0, white[1] - 3) : white[3] + 3] = False
        gray = _blob(gray_mask)
        if white is not None and gray is not None:
            self.full_calls += 1
            pick = white if self.full_calls == 1 else gray
        else:
            pick = white or gray
        if pick is None:
            return np.zeros((17, 3), dtype=np.float32)
        return _person(pick, self.input_size)


def _torso_x(kp: np.ndarray) -> float:
    idx = [KP["left_shoulder"], KP["right_shoulder"], KP["left_hip"], KP["right_hip"]]
    return float(kp[idx, 1].mean())


def _run(cfg: TrackerConfig, n: int = 31):
    tr = PrimaryPersonTracker(FakeTwoPersonModel(), cfg)
    img = _draw_scene()
    poses = [tr.process(img, i, i / 30) for i in range(n)]
    return tr, poses


def test_lock_on_primary_person_default_config():
    tr, poses = _run(TrackerConfig())
    y0, x0, y1, x1 = tr.crop_box
    assert x0 < 0.5 < x1 and y0 < 0.5 < y1
    assert x1 < MIRROR_BOX[1]  # crop 不含倒影
    xs = [_torso_x(p.keypoints) for p in poses[1:]]
    assert len(xs) == 30
    assert all(0.45 <= x <= 0.55 for x in xs), xs
    assert poses[0].crop_box is None and poses[1].crop_box is not None
    assert all(p.pose_ms == 1.25 for p in poses)
    assert (poses[0].frame_w, poses[0].frame_h) == (W, H)


def test_lock_known_failure_without_crop():
    """已知會失敗的輸入：lost_frames=0 永遠全幀 → 被倒影帶走、出現大跳動。"""
    tr, poses = _run(TrackerConfig(lost_frames=0))
    assert tr.crop_box is None
    xs = np.array([_torso_x(p.keypoints) for p in poses])
    assert np.isclose(xs[0], 0.5, atol=0.05)
    assert np.any(xs > 0.85)
    assert np.max(np.abs(np.diff(xs))) > 0.3


def test_lock_crop_maps_back_to_frame_coords():
    """crop 內推論的關鍵點換回全幀後，要落在主角方塊上（兩段換算）。"""
    _, poses = _run(TrackerConfig(), n=5)
    kp = poses[-1].keypoints
    ls, rh = kp[KP["left_shoulder"]], kp[KP["right_ankle"]]
    assert abs(ls[0] - (MAIN_BOX[0] + 0.15 * 0.6)) < 0.02
    assert abs(rh[0] - MAIN_BOX[2]) < 0.02
    assert MAIN_BOX[1] - 0.02 < kp[:, 1].min() and kp[:, 1].max() < MAIN_BOX[3] + 0.02


class _ScriptedModel:
    """依序回固定的 17 點（相對正方形）；給丟失／跳動邏輯用。"""

    input_size = 192

    def __init__(self, seq):
        self.seq = list(seq)

    def infer(self, rgb_square):
        return self.seq.pop(0)


def _kp_at(x: float, score: float = 0.9) -> np.ndarray:
    return _person((60, x * 192 - 5, 140, x * 192 + 5), 192) * [1, 1, 0] + [0, 0, score]


def test_lock_lost_frames_returns_to_full_frame():
    seq = [_kp_at(0.5)] + [_kp_at(0.5, score=0.05)] * 3
    tr = PrimaryPersonTracker(_ScriptedModel(seq), TrackerConfig(lost_frames=3))
    img = np.zeros((192, 192, 3), dtype=np.uint8)
    tr.process(img, 0, 0.0)
    assert tr.crop_box is not None
    tr.process(img, 1, 0.1)
    tr.process(img, 2, 0.2)
    assert tr.crop_box is not None  # 丟失 2 幀還留著
    tr.process(img, 3, 0.3)
    assert tr.crop_box is None  # 第 3 幀放棄


def test_lock_jump_does_not_move_crop():
    """軀幹中心跳超過 jump_max × 軀幹長 ⇒ 視為丟失，crop 不動。"""
    tr = PrimaryPersonTracker(
        _ScriptedModel([_kp_at(0.5), _kp_at(0.95)]), TrackerConfig(lost_frames=15)
    )
    img = np.zeros((192, 192, 3), dtype=np.uint8)
    tr.process(img, 0, 0.0)
    box = tr.crop_box
    tr.process(img, 1, 0.1)
    assert tr.crop_box == box


# ---- AC-07（slow）----

SANDBURG = "squat/squat_34front_air_squat_sandburg_yt-_cejdPlc4qw.mp4"


@pytest.mark.slow
def test_sandburg_mirror_not_followed(video_path, pose_onnx, settings):
    from groundedcoach.vision.pose import MoveNetORT
    from groundedcoach.vision.video import iter_frames

    path = video_path(SANDBURG)
    tr = PrimaryPersonTracker(MoveNetORT(pose_onnx, settings))
    idx = [KP["left_shoulder"], KP["right_shoulder"], KP["left_hip"], KP["right_hip"]]
    total, xs = 0, []
    for i, t, rgb in iter_frames(path):
        kp = tr.process(rgb, i, t).keypoints
        total += 1
        if kp[idx, 2].mean() >= 0.3:
            xs.append(float(kp[idx, 1].mean()))
    xs = np.array(xs)
    jump = float(np.max(np.abs(np.diff(xs)))) if xs.size > 1 else 0.0
    p95 = float(np.percentile(xs, 95))
    print(f"sandburg frames={total} conf_ok={xs.size} max_jump={jump:.4f} x_p95={p95:.3f}")
    assert xs.size >= 0.8 * total
    assert jump <= 0.15
    assert p95 < 0.70
