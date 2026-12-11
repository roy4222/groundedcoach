"""ROY-713：深蹲選邊 side_policy="deepest"，不再選到朝鏡頭、被縮短的那條腿。

ROY-670 的比對裡 barbelllogic 這支 MediaPipe 少算 8 下：兩腿信心都約 1.0，"best" 一直選到
朝鏡頭的右腿（2D 膝角一直約 170°）。這裡用合成的 17 點 (y, x, score) 重現兩種情況：
- 像 MediaPipe：兩腿信心都接近 1.0，左腿側面彎到 69°，右腿朝鏡頭、2D 膝角一直在 166–174°。
- 像 MoveNet 側拍：近的腿信心 0.8、正常彎；遠的腿信心 0.4，膝角在站著時亂跳。
真影片的重跑要在 Mac mini 做（這台沒有影片和模型檔），見 experiments/D2b_squat_side/。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.analysis import FrameProcessor
from groundedcoach.config import EXERCISES_DIR, Settings
from groundedcoach.counting.features import (
    DEFAULT_SIDE_CONF_MARGIN,
    counter_feature,
    frame_features,
)
from groundedcoach.counting.rules import ExerciseRules, load_exercise, validate_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, FramePose
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS
from tests.fixtures.counting.synth import squat_sequence

W, H, FPS = 640, 480, 30.0
REPS = 5
# 左腿（側面）的膝角：175→69→175，每下 2 秒，前後各停 1 秒
LEFT_KNEE = squat_sequence(REPS, FPS, 69.0, 175.0, 2.0)


def _rules(policy: str | None = None, **counter) -> ExerciseRules:
    rules = load_exercise("squat", EXERCISES_DIR)
    if policy is not None:
        rules.counter["side_policy"] = policy
    rules.counter.update(counter)
    return rules


def _leg(kp: np.ndarray, side: str, knee_px, deg: float, thigh: float, score: float) -> None:
    """小腿垂直往下，大腿和小腿夾 deg 度；寫進 kp（相對座標 y, x, score）。"""
    kx, ky = knee_px
    r = math.radians(deg)
    pts = {
        "hip": (kx + thigh * math.sin(r), ky + thigh * math.cos(r)),  # y 向下：deg>90 髖在膝上
        "knee": (kx, ky),
        "ankle": (kx, ky + 90.0),
    }
    for joint, (x, y) in pts.items():
        kp[KP[f"{side}_{joint}"]] = (y / H, x / W, score)


def _pose(i: int, left_deg: float, right_deg: float, conf_l: float, conf_r: float, right_thigh):
    kp = np.zeros((17, 3), np.float32)
    kp[:, 2] = 0.99  # 頭、手臂：都看得到
    _leg(kp, "left", (300.0, 330.0), left_deg, 90.0, conf_l)
    _leg(kp, "right", (330.0, 330.0), right_deg, right_thigh, conf_r)
    for s in ("left", "right"):  # 肩在髖正上方 120 px
        hy, hx = kp[KP[f"{s}_hip"], 0] * H, kp[KP[f"{s}_hip"], 1] * W
        kp[KP[f"{s}_shoulder"]] = ((hy - 120.0) / H, hx / W, 0.99)
    return FramePose(frame_idx=i, t_sec=i / FPS, keypoints=kp, frame_w=W, frame_h=H)


def mediapipe_like() -> list[FramePose]:
    """兩腿信心都接近 1.0（右腿略高，"best" 會選它）；右腿朝鏡頭，2D 看起來幾乎打直。"""
    out = []
    for i, (_, deg) in enumerate(LEFT_KNEE):
        assert deg is not None  # 序列沒有 gap
        depth = (175.0 - deg) / (175.0 - 69.0)  # 0 站直 → 1 最低
        right = 170.0 + 4.0 * math.sin(i / 7.0)
        out.append(_pose(i, deg, right, 0.990, 0.995, 90.0 * (1.0 - 0.7 * depth)))
    return out


def movenet_like() -> list[FramePose]:
    """近的左腿信心 0.8 正常彎；遠的右腿信心 0.4（≥ conf_min 0.3，算看得到），站著時亂跳到 100°。"""
    out = []
    for i, (t, deg) in enumerate(LEFT_KNEE):
        assert deg is not None
        right = 100.0 if 0.1 <= t < 0.9 else deg  # 開頭站著的 0.8 秒，被擋的腿亂跳
        out.append(_pose(i, deg, right, 0.8, 0.4, 90.0))
    return out


def count(poses: list[FramePose], rules: ExerciseRules) -> tuple[int, list[str]]:
    """frame_features → counter_feature → RepCounter（和 pipeline 同一條）；回 (算到幾下, 每幀選的側)。"""
    rc = RepCounter(rules)
    conf_min = float(rules.counter["conf_min"])
    n, sides = 0, []
    for p in poses:
        feats = frame_features(p, "squat", conf_min)
        value, side = counter_feature(feats, rules)
        sides.append(side)
        ev = rc.update(p.t_sec, value, side, feats)
        n += bool(ev is not None and ev.counted)
    return n, sides


# ---- 規則檔 ----


def test_squat_rules_use_deepest():
    rules = load_exercise("squat", EXERCISES_DIR)
    assert rules.counter["side_policy"] == "deepest"
    assert rules.counter["side_conf_margin"] == pytest.approx(DEFAULT_SIDE_CONF_MARGIN)
    assert rules.rules_version == "0.2.0"


# ---- counter_feature 單元 ----


def test_deepest_picks_bent_leg_when_conf_close():
    f = {"knee_angle_left": 69.0, "knee_angle_right": 170.0}
    f.update(side_conf_left=0.990, side_conf_right=0.995)
    assert counter_feature(f, _rules("best")) == (170.0, "right")  # 改前：選到朝鏡頭的腿
    assert counter_feature(f, _rules("deepest")) == (69.0, "left")


def test_deepest_keeps_confident_side_when_conf_far_apart():
    # 期中 test_counter_feature_policies 的同一組數字：信心差 0.4，結果和 "best" 一樣
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0}
    f.update(side_conf_left=0.4, side_conf_right=0.8)
    assert counter_feature(f, _rules("deepest")) == (140.0, "right")
    assert counter_feature(f, _rules("best")) == (140.0, "right")


@pytest.mark.parametrize(
    ("margin", "want"),
    [(0.05, (140.0, "right")), (0.1, (140.0, "right")), (0.2, (100.0, "left"))],
)
def test_deepest_margin_from_rules(margin, want):
    """左側信心 0.65、右側 0.8：差 0.15，margin 0.2 才把左側算進來。"""
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0}
    f.update(side_conf_left=0.65, side_conf_right=0.8)
    assert counter_feature(f, _rules("deepest", side_conf_margin=margin)) == want


def test_deepest_margin_defaults_when_missing():
    rules = _rules("deepest")
    del rules.counter["side_conf_margin"]
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0}
    f.update(side_conf_left=0.71, side_conf_right=0.8)  # 差 0.09 < 預設 0.1
    assert counter_feature(f, rules) == (100.0, "left")
    f["side_conf_left"] = 0.69  # 差 0.11
    assert counter_feature(f, rules) == (140.0, "right")


@pytest.mark.parametrize(("lo", "hi"), [(0.7, 0.8), (0.8, 0.9), (0.89, 0.99)])
def test_deepest_margin_boundary_is_inclusive(lo, hi):
    """剛好差 0.1 也算「一樣可信」；不因浮點誤差（0.8 - 0.1 = 0.7000000000000001）而不同。"""
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0}
    f.update(side_conf_left=lo, side_conf_right=hi)
    assert counter_feature(f, _rules("deepest")) == (100.0, "left")


@pytest.mark.parametrize(
    ("counter", "msg"),
    [
        ({"side_policy": "deepst"}, "counter.side_policy 'deepst' not in"),
        ({"side_conf_margin": "0.1x"}, "counter.side_conf_margin must be a number >= 0"),
        ({"side_conf_margin": -0.1}, "counter.side_conf_margin must be a number >= 0"),
        ({"side_conf_margin": True}, "counter.side_conf_margin must be a number >= 0"),
    ],
)
def test_rules_file_rejects_bad_side_settings(tmp_path, counter, msg):
    """打錯字不會默默變成 "min"；margin 不是數字在載入時就擋，不是跑到一半才出錯。"""
    data = json.loads((EXERCISES_DIR / "squat" / "rules.json").read_text(encoding="utf-8"))
    assert validate_exercise(data, "squat") == []
    data["counter"].update(counter)
    assert any(msg in p for p in validate_exercise(data, "squat"))
    d = tmp_path / "squat"
    d.mkdir()
    (d / "rules.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(GCError, match="invalid exercise file"):
        load_exercise("squat", tmp_path)


def test_deepest_one_side_or_none():
    rules = _rules("deepest")
    f = {"knee_angle_left": None, "knee_angle_right": 150.0}
    f.update(side_conf_left=0.99, side_conf_right=0.2)  # 看不到的側信心再高也不選
    assert counter_feature(f, rules) == (150.0, "right")
    f["knee_angle_right"] = None
    assert counter_feature(f, rules) == (None, "both")


def test_deepest_missing_side_conf_counts_as_zero():
    f = {"knee_angle_left": 90.0, "knee_angle_right": 120.0, "side_conf_right": 0.9}
    assert counter_feature(f, _rules("deepest")) == (120.0, "right")


def test_deepest_up_then_down_takes_larger_value():
    """先變大再變小的動作（肩推那種），做得較深＝值較大。"""
    f = {"knee_angle_left": 100.0, "knee_angle_right": 140.0}
    f.update(side_conf_left=0.9, side_conf_right=0.9)
    assert counter_feature(f, _rules("deepest", direction="up_then_down")) == (140.0, "right")
    assert counter_feature(f, _rules("deepest")) == (100.0, "left")


# ---- 合成關鍵點走 frame_features → counter_feature → RepCounter ----


def test_mediapipe_like_best_counts_nothing_deepest_counts_all():
    poses = mediapipe_like()
    n_best, sides_best = count(poses, _rules("best"))
    assert n_best == 0  # 重現 barbelllogic：一直選右腿
    assert set(sides_best) == {"right"}
    n_new, sides_new = count(poses, _rules())  # 規則檔現在的設定
    assert n_new == REPS


def test_movenet_like_deepest_same_as_best():
    """信心差很多時，"deepest" 每一幀都和 "best" 選同一側，次數也一樣；"min" 會被亂跳的腿騙。"""
    poses = movenet_like()
    n_best, sides_best = count(poses, _rules("best"))
    n_new, sides_new = count(poses, _rules())
    assert sides_new == sides_best == ["left"] * len(poses)
    assert n_new == n_best == REPS
    n_min, _ = count(poses, _rules("min"))
    assert n_min > REPS  # 這就是不直接改用 "min" 的原因


# ---- 走產品流程：ROY-684 的逐幀核心 FrameProcessor 與 analyze_video（姿勢後端換成回放）----


class ReplayBackend:
    """照 PoseBackend 的介面回放一串 FramePose；FrameProcessor 用後端的 conf_min（ROY-684）。"""

    name = "replay_mediapipe_like"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.5

    def __init__(self, poses: list[FramePose]):
        self.poses = poses

    def process(self, rgb_frame, frame_idx: int, t_sec: float) -> FramePose:
        p = self.poses[min(frame_idx, len(self.poses) - 1)]
        return FramePose(frame_idx, t_sec, p.keypoints, p.frame_w, p.frame_h)

    def meta(self) -> dict:
        return {"pose": self.name, "onnx": None, "threads": None}

    def close(self) -> None:
        """沒有要釋放的東西。"""


def _video(path: Path, n_frames: int) -> Path:
    """畫面內容不重要（回放後端不看影像）；只要幀數和 fps 對。"""
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    for _ in range(n_frames):
        w.write(np.full((H, W, 3), 40, np.uint8))
    w.release()
    return path


@pytest.mark.parametrize(("policy", "want"), [(None, REPS), ("best", 0)])
def test_frame_processor_mediapipe_like(policy, want):
    """即時模式也走這條：一幀一幀 push，不經過影片檔。"""
    poses = mediapipe_like()
    proc = FrameProcessor("squat", _rules(policy), ReplayBackend(poses), observers=(), rep_gates=())
    blank = np.zeros((H, W, 3), np.uint8)
    outs = [proc.push(blank, p.frame_idx, p.t_sec) for p in poses]
    reps = [o.rep for o in outs if o.rep is not None and o.rep.counted]
    assert len(reps) == want
    if policy is None:
        bottom = min(outs, key=lambda o: o.value if o.value is not None else 999.0)
        assert bottom.side == "left" and bottom.value == pytest.approx(69.0, abs=0.5)


@pytest.mark.parametrize(("policy", "want"), [(None, REPS), ("best", 0)])
def test_pipeline_mediapipe_like(tmp_path, policy, want):
    poses = mediapipe_like()
    video = _video(tmp_path / "squat.mp4", len(poses))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(
        video, "squat", settings=settings, backend=ReplayBackend(poses), rules=_rules(policy)
    )
    s = res.session
    assert s["summary"]["reps_counted"] == want
    if policy is None:
        assert s["rules_version"] == "0.2.0"
        assert [r.side for r in res.rows if r.counted] == ["left"] * REPS
