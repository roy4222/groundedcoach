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


# ---- 腿被擋住（ROY-731）----
# 主角（R=255）從頭到腳畫成一條直的方塊，G 通道照身體比例 f 漸層（頭 f=0、腳 f=1），假模型從看得到的
# 那段反推整個人的位置：被擋住或被裁在 crop 外的點照樣回位置、信心低（真的 MoveNet 也是這樣）。
# 倒影（R=128）在右緣；假模型只要在輸入裡看得到倒影就改回倒影（最壞情況：一被框到就被帶走）。

OCC_MAIN = (0.15, 0.46, 0.9, 0.54)  # 主角 (y0,x0,y1,x1)
OCC_MIRROR = (0.25, 0.88, 0.95, 0.96)  # 倒影／旁人
HIDE_FROM = 0.58  # 擋住的那幀：身體比例 0.58 以下（膝、踝）塗黑
_FRAC = {
    "nose": 0.03, "left_eye": 0.02, "right_eye": 0.02, "left_ear": 0.03, "right_ear": 0.03,
    "left_shoulder": 0.15, "right_shoulder": 0.15, "left_elbow": 0.35, "right_elbow": 0.35,
    "left_wrist": 0.5, "right_wrist": 0.5, "left_hip": 0.55, "right_hip": 0.55,
    "left_knee": 0.78, "right_knee": 0.78, "left_ankle": 0.99, "right_ankle": 0.99,
}  # fmt: skip


Box = tuple[float, float, float, float]


def _box(box: Box | None) -> Box:
    assert box is not None
    return box


def _occ_scene(hidden: bool, main: Box = OCC_MAIN, mirror: bool = True) -> np.ndarray:
    img = np.zeros((H, W, 3), dtype=np.uint8)
    people = [(main, WHITE)] + ([(OCC_MIRROR, GRAY)] if mirror else [])
    for (y0, x0, y1, x1), r in people:
        r0, r1 = int(y0 * H), int(y1 * H)
        img[r0:r1, int(x0 * W) : int(x1 * W), 0] = r
        f = (np.arange(r0, r1) - r0) / (r1 - r0)
        img[r0:r1, int(x0 * W) : int(x1 * W), 1] = (50 + 200 * f)[:, None].astype(np.uint8)
    if hidden:
        y0, x0, y1, x1 = main
        img[int((y0 + HIDE_FROM * (y1 - y0)) * H) :, int(x0 * W) - 4 : int(x1 * W) + 4] = 0
    return img


class FakeOcclusionModel:
    input_size = 192

    def __init__(self):
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        self.calls += 1
        r = rgb_square[..., 0].astype(int)
        g = rgb_square[..., 1].astype(float)
        main = r > 200
        mirror = (r > 90) & (r < 170)
        cols = np.nonzero(main.any(axis=0))[0]
        if cols.size:  # 主角縮放後的模糊邊不算倒影
            mirror[:, max(0, cols.min() - 3) : cols.max() + 4] = False
        pick = mirror if self.calls > 1 and mirror.sum() >= 20 else main
        rows = [y for y in range(pick.shape[0]) if pick[y].sum() >= 2]
        if len(rows) < 8:
            return np.zeros((17, 3), dtype=np.float32)
        inner = rows[2:-2]  # 上下緣和黑色混過，G 不準
        f = np.array([(np.median(g[y][pick[y]]) - 50) / 200 for y in inner])
        a, b = np.polyfit(f, np.array(inner, dtype=float), 1)  # y = a·f + b（輸入像素）
        xs = np.nonzero(pick.any(axis=0))[0]
        x0, x1 = xs.min(), xs.max() + 1
        kp = np.zeros((17, 3), dtype=np.float32)
        for name, fr in _FRAC.items():
            y = a * fr + b
            side = 0.9 if name.startswith("left") else 0.1 if name.startswith("right") else 0.5
            seen = rows[0] - 1 <= y <= rows[-1] + 1
            kp[KP[name]] = (y, x0 + side * (x1 - x0), 0.9 if seen else 0.05)
        kp[:, :2] /= self.input_size
        return kp


def _run_occlusion(cfg: TrackerConfig, hidden_frames: range, n: int = 60, fps: float = 30.0):
    tr = PrimaryPersonTracker(FakeOcclusionModel(), cfg)
    shown, hidden = _occ_scene(False), _occ_scene(True)
    poses = [tr.process(hidden if i in hidden_frames else shown, i, i / fps) for i in range(n)]
    return tr, poses


ANKLES = [KP["left_ankle"], KP["right_ankle"]]


def test_occluded_legs_stay_in_crop_and_come_back():
    """腿被擋 20 幀（0.67 秒）：框不縮到上半身；擋的東西拿開後腳踝馬上回來，全程沒被倒影帶走。"""
    _, poses = _run_occlusion(TrackerConfig(), range(10, 30))
    ankle_y = OCC_MAIN[0] + 0.99 * (OCC_MAIN[2] - OCC_MAIN[0])
    for p in poses[1:]:
        y0, x0, y1, x1 = _box(p.crop_box)
        assert y0 < OCC_MAIN[0] and y1 > ankle_y, (p.frame_idx, p.crop_box)  # 頭到腳都在框裡
        assert x1 < OCC_MIRROR[1], (p.frame_idx, p.crop_box)  # 框沒碰到倒影
        assert 0.45 <= _torso_x(p.keypoints) <= 0.55, p.frame_idx
    assert all(p.keypoints[ANKLES, 2].min() < 0.3 for p in poses[10:30])  # 真的擋住了
    assert all(p.keypoints[ANKLES, 2].min() >= 0.3 for p in poses[31:])  # 拿開後下一幀就回來
    assert np.allclose([p.keypoints[KP["left_ankle"], 0] for p in poses[35:]], ankle_y, atol=0.02)


@pytest.mark.parametrize("hold", [0, -1])
def test_occluded_legs_known_failure_without_hold(hold):
    """已知會失敗的輸入：hold_sec ≤ 0（只看當幀＝改前的行為）框縮到上半身，擋的東西拿開後腿也回不來。"""
    _, poses = _run_occlusion(TrackerConfig(hold_sec=hold), range(10, 30))
    ankle_y = OCC_MAIN[0] + 0.99 * (OCC_MAIN[2] - OCC_MAIN[0])
    assert _box(poses[29].crop_box)[2] < ankle_y  # 框的下緣在腳踝上面
    assert all(p.keypoints[ANKLES, 2].max() < 0.3 for p in poses[31:])


def test_occlusion_longer_than_hold_falls_back_to_visible_points():
    """擋得比 hold_sec 久：記住的腿位置過期，框照看得到的點算（不會無限期留著舊位置）。"""
    tr, poses = _run_occlusion(TrackerConfig(hold_sec=0.5), range(10, 60), n=60)
    ankle_y = OCC_MAIN[0] + 0.99 * (OCC_MAIN[2] - OCC_MAIN[0])
    assert _box(poses[20].crop_box)[2] > ankle_y  # 0.33 秒：還留著
    assert _box(tr.crop_box)[2] < ankle_y  # 1.67 秒：過期，縮回看得到的部分


def _run_squats(cfg: TrackerConfig, n: int = 120, fps: float = 30.0):
    """連續深蹲，一下 40 幀（1.33 秒）：腳不動，頭從 0.15 降到 0.5 再回來，身體跟著變矮。"""
    tr = PrimaryPersonTracker(FakeOcclusionModel(), cfg)
    poses = []
    for i in range(n):
        top = OCC_MAIN[0] + 0.35 * (1 - np.cos(2 * np.pi * i / 40)) / 2
        scene = _occ_scene(False, (top, *OCC_MAIN[1:]))
        poses.append(tr.process(scene, i, i / fps))
    return poses


def test_box_spans_the_whole_rep():
    """框涵蓋最近一下的範圍：蹲到底時不跟著縮，站直時的頭和腳一直在框裡，也不碰倒影。"""
    poses = _run_squats(TrackerConfig())
    for p in poses[1:]:
        y0, x0, y1, x1 = _box(p.crop_box)
        assert y0 < OCC_MAIN[0] and y1 > OCC_MAIN[2], (p.frame_idx, p.crop_box)
        assert x1 < OCC_MIRROR[1], (p.frame_idx, p.crop_box)
        assert 0.45 <= _torso_x(p.keypoints) <= 0.55, p.frame_idx
    assert all(p.keypoints[ANKLES, 2].min() >= 0.3 for p in poses)


def test_box_shrinks_at_the_bottom_without_hold():
    """對照：hold_sec=0（改前的行為）框跟著蹲下縮，蹲到底時站直的頭的位置在框外。"""
    poses = _run_squats(TrackerConfig(hold_sec=0))
    bottoms = [p for p in poses if p.frame_idx % 40 == 20]
    assert all(_box(p.crop_box)[0] > OCC_MAIN[0] for p in bottoms), [p.crop_box for p in bottoms]


class _Stray:
    """包一個模型：指定的那幾次推論把 point 放到輸入的右緣、信心 0.9（模型偶爾一兩幀抓錯點）。

    rare=True：其他幀這個點信心 0.05（例如側面時遠側的耳朵，平常不過門檻）。
    """

    input_size = 192

    def __init__(self, inner, frames, point: str = "left_wrist", rare: bool = False):
        self.inner, self.frames, self.calls = inner, set(frames), -1
        self.point, self.rare = KP[point], rare

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        self.calls += 1
        kp = self.inner.infer(rgb_square).copy()
        if self.calls in self.frames:
            kp[self.point] = (0.5, 0.99, 0.9)
        elif self.rare:
            kp[self.point, 2] = 0.05
        return kp


def _run_stray(cfg: TrackerConfig, frames, n: int = 150, **kw):
    tr = PrimaryPersonTracker(_Stray(FakeOcclusionModel(), frames, **kw), cfg)
    scene = _occ_scene(False)
    return [tr.process(scene, i, i / 30) for i in range(n)]


def _right_edges(poses) -> np.ndarray:
    """每幀用的框的右緣；第一幀全幀推論、沒有框 ⇒ nan。"""
    return np.array([np.nan if p.crop_box is None else p.crop_box[3] for p in poses])


def test_stray_points_do_not_stretch_the_box():
    """一兩幀抓到框邊的錯點（倒影常在那裡）：框不往那邊撐大，也不會一路撐到倒影。"""
    poses = _run_stray(TrackerConfig(), {60, 61})
    right = _box(poses[59].crop_box)[3]
    assert all(_box(p.crop_box)[3] <= right + 0.01 for p in poses[60:]), right


def test_stray_point_right_after_lock_is_trimmed():
    """剛鎖定、記住的樣本還少（第 3 幀）時抓錯一幀：照名次去掉，框和沒抓錯時一樣。"""
    base = _right_edges(_run_stray(TrackerConfig(), set(), n=30)[1:])
    edges = _right_edges(_run_stray(TrackerConfig(), {2}, n=30)[1:])
    assert np.abs(edges - base).max() <= 0.01, (edges - base).round(3)


def test_rarely_confident_point_does_not_hold_the_box():
    """平常不過門檻的點只有一幀被抓到框邊：那一幀照用（同改前），之後照 EMA 縮回，不撐住 hold_sec 秒。"""
    base = _right_edges(_run_stray(TrackerConfig(), set(), point="right_ear", rare=True))
    poses = _run_stray(TrackerConfig(), {60}, point="right_ear", rare=True)
    edges = _right_edges(poses)
    assert edges[61] > base[61] + 0.01  # 真的撐開過
    assert np.abs(edges[68:] - base[68:]).max() <= 0.01, (edges - base)[68:].round(3)
    assert all(0.45 <= _torso_x(p.keypoints) <= 0.55 for p in poses)


@pytest.mark.parametrize("cfg", [TrackerConfig(), TrackerConfig(hold_sec=0)])
def test_stray_points_do_not_lead_to_the_mirror(cfg):
    """預設和改前（hold_sec=0）：抓錯兩幀之後軀幹都留在主角身上。"""
    poses = _run_stray(cfg, {60, 61})
    assert all(0.45 <= _torso_x(p.keypoints) <= 0.55 for p in poses), cfg


def test_stray_points_known_failure_without_trim():
    """已知會失敗的輸入：trim_pct=0 時錯點留在 hold_sec 裡，框一路撐到倒影、被倒影帶走。"""
    poses = _run_stray(TrackerConfig(trim_pct=0), {60, 61})
    assert _torso_x(poses[-1].keypoints) > 0.85


def test_time_going_back_forgets_old_points():
    """同一個追蹤器接著跑下一支片（t 從 0 重來）：上一支片看過的腿不留在框裡。"""
    tr = PrimaryPersonTracker(FakeOcclusionModel(), TrackerConfig())
    for i in range(60):  # 第一支片 10–12 秒：全身
        tr.process(_occ_scene(False), i, 10 + i / 30)
    for i in range(10):  # 第二支片從 0 秒起：腿一直被擋
        tr.process(_occ_scene(True), i, i / 30)
    ankle_y = OCC_MAIN[0] + 0.99 * (OCC_MAIN[2] - OCC_MAIN[0])
    assert _box(tr.crop_box)[2] < ankle_y  # 只照第二支片看得到的上半身算


def test_frame_size_change_starts_over():
    """同一個追蹤器換一支大小不同的片（t 照樣往後）：舊的像素座標不留，框和新開的追蹤器一樣。"""

    def big(img: np.ndarray) -> np.ndarray:
        return np.repeat(np.repeat(img, 2, axis=0), 2, axis=1)

    tr = PrimaryPersonTracker(FakeOcclusionModel(), TrackerConfig())
    for i in range(60):
        tr.process(_occ_scene(False, mirror=False), i, i / 30)
    fresh = PrimaryPersonTracker(FakeOcclusionModel(), TrackerConfig())
    for i in range(60, 70):
        tr.process(big(_occ_scene(True, mirror=False)), i, i / 30)
        fresh.process(big(_occ_scene(True, mirror=False)), i, i / 30)
    assert np.allclose(_box(tr.crop_box), _box(fresh.crop_box), atol=0.02), (
        tr.crop_box,
        fresh.crop_box,
    )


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
