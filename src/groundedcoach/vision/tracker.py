"""主要人物鎖定：crop 追蹤法，不用偵測器（docs/spec.md §6.1）。

第一幀全幀推論；之後裁「上一次可信的人」附近的正方形再推論，倒影在 crop 外就不會被抓到。
參數全是 proposed 值，放 TrackerConfig。

框照「最近 hold_sec 秒內可信的點」的範圍算，不是只看當幀（ROY-731）：
- 信心掉下去的點（被擋住、打馬賽克）不代表人變小：腿暫時看不到時框不會縮到上半身、把腿裁掉。
- 一下動作的站直和蹲到底都在框裡：蹲到底時框不跟著縮，站起來頭、腳也不會被裁掉；
  模型在裁掉腳的框裡「很有信心」地把腳放錯位置時，前幾秒真的腳仍在框裡，下一幀就找得回來。
- 每個點在這段時間的位置去掉最外側 trim_pct %：一兩幀抓錯的點（例如抓到框邊的倒影）撐不大框。
- 代價：人走動時，框在 hold_sec 內會涵蓋走過的範圍（比較大），之後再縮回來。
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from groundedcoach.schema import KP, FramePose
from groundedcoach.vision.pose import PoseModel, letterbox, unletterbox
from groundedcoach.vision.smoothing import KeypointSmoother

TORSO = (KP["left_shoulder"], KP["right_shoulder"], KP["left_hip"], KP["right_hip"])


@dataclass
class TrackerConfig:
    conf_min: float = 0.3  # proposed
    expand: float = 1.3  # crop 邊長 = expand × 關鍵點 bbox 長邊，且 ≥ 1.5 × 軀幹長（proposed）
    jump_max: float = 1.0  # 軀幹中心相鄰位移 > jump_max × 軀幹長 ⇒ 視為丟失（proposed）
    lost_frames: int = 15  # 連續丟失幾幀放棄 crop 回全幀；0 ⇒ 永遠全幀、不建 crop（proposed）
    box_ema: float = 0.5  # 新 box = ema × 舊 + (1 − ema) × 量到的
    hold_sec: float = 3.0  # 框涵蓋最近幾秒的可信點（約一下）；≤ 0 ⇒ 只看當幀＝改前（proposed）
    trim_pct: float = 5.0  # 每個點在 hold_sec 內的位置，上下各去掉幾 %（proposed）


def _torso(kp: np.ndarray, w: int, h: int) -> tuple[np.ndarray, float, float]:
    """回 (軀幹中心 [x,y] 像素, 軀幹長 像素, 軀幹四點平均 score)。"""
    pts = kp[list(TORSO)]
    px = np.stack([pts[:, 1] * w, pts[:, 0] * h], axis=1)
    sh_mid = (px[0] + px[1]) / 2
    hip_mid = (px[2] + px[3]) / 2
    center = (sh_mid + hip_mid) / 2
    return center, float(np.linalg.norm(sh_mid - hip_mid)), float(pts[:, 2].mean())


def _crop_square(rgb: np.ndarray, box_px: tuple[int, int, int, int]) -> np.ndarray:
    """裁 (y0,x0,y1,x1) 像素框；超出畫面的部分補黑。"""
    h, w = rgb.shape[:2]
    y0, x0, y1, x1 = box_px
    out = np.zeros((y1 - y0, x1 - x0, 3), dtype=rgb.dtype)
    sy0, sx0, sy1, sx1 = max(y0, 0), max(x0, 0), min(y1, h), min(x1, w)
    if sy1 > sy0 and sx1 > sx0:
        out[sy0 - y0 : sy1 - y0, sx0 - x0 : sx1 - x0] = rgb[sy0:sy1, sx0:sx1]
    return out


class PrimaryPersonTracker:
    def __init__(
        self,
        model: PoseModel,
        cfg: TrackerConfig | None = None,
        smoother: KeypointSmoother | None = None,
    ):
        self.model = model
        self.cfg = cfg or TrackerConfig()
        self.smoother = smoother
        self._box: np.ndarray | None = None  # (cy, cx, side) 像素
        self._last_center: np.ndarray | None = None
        self._lost = 0
        self._frame_hw: tuple[int, int] = (0, 0)
        # (t_sec, (17,2) 像素 y,x；不可信＝nan)
        self._recent: deque[tuple[float, np.ndarray]] = deque()

    @property
    def crop_box(self) -> tuple[float, float, float, float] | None:
        """(y0, x0, y1, x1) 原始幀相對座標；None ＝ 下一幀用全幀。"""
        if self._box is None:
            return None
        h, w = self._frame_hw
        cy, cx, side = self._box
        half = side / 2
        return ((cy - half) / h, (cx - half) / w, (cy + half) / h, (cx + half) / w)

    def _box_px(self) -> tuple[int, int, int, int]:
        cy, cx, side = self._box
        half = int(round(side / 2))
        y0, x0 = int(round(cy)) - half, int(round(cx)) - half
        return y0, x0, y0 + 2 * half, x0 + 2 * half

    def _run(self, img: np.ndarray) -> tuple[np.ndarray, float]:
        t0 = time.perf_counter()
        kp = self.model.infer(img)
        wall_ms = (time.perf_counter() - t0) * 1000.0
        return np.asarray(kp, dtype=np.float32), getattr(self.model, "last_run_ms", wall_ms)

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        h, w = rgb_frame.shape[:2]
        self._frame_hw = (h, w)
        used_box = self.crop_box
        size = self.model.input_size
        if self._box is None:
            sq, info = letterbox(rgb_frame, size)
            kp_sq, pose_ms = self._run(sq)
            kp = unletterbox(kp_sq, info)
        else:
            y0, x0, y1, x1 = self._box_px()
            sq, info = letterbox(_crop_square(rgb_frame, (y0, x0, y1, x1)), size)
            kp_sq, pose_ms = self._run(sq)
            kp_c = unletterbox(kp_sq, info)  # crop 相對
            kp = kp_c.copy()  # 兩段換算：crop 相對 → 全幀像素 → 全幀相對
            kp[:, 0] = (kp_c[:, 0] * (y1 - y0) + y0) / h
            kp[:, 1] = (kp_c[:, 1] * (x1 - x0) + x0) / w
        kp = kp.astype(np.float32)
        self._update(kp, w, h, t_sec)
        out_kp = self.smoother.push(kp) if self.smoother is not None else kp
        return FramePose(
            frame_idx=frame_idx,
            t_sec=t_sec,
            keypoints=out_kp,
            frame_w=w,
            frame_h=h,
            crop_box=used_box,
            pose_ms=float(pose_ms),
        )

    def _update(self, kp: np.ndarray, w: int, h: int, t_sec: float) -> None:
        cfg = self.cfg
        if cfg.lost_frames <= 0:
            return
        center, torso_len, conf = _torso(kp, w, h)
        ok = conf >= cfg.conf_min and torso_len > 0
        if ok and self._last_center is not None:
            ok = np.linalg.norm(center - self._last_center) <= cfg.jump_max * torso_len
        if not ok:
            self._lost += 1
            if self._lost >= cfg.lost_frames:
                self._box = None
                self._last_center = None
                self._lost = 0
                self._recent.clear()
            return
        self._lost = 0
        self._last_center = center
        good = kp[:, 2] >= cfg.conf_min
        yx = np.stack([kp[:, 0] * h, kp[:, 1] * w], axis=1)
        if self._recent and not t_sec >= self._recent[-1][0]:  # 時間倒退（換一支片）或不是數字
            self._recent.clear()
        self._recent.append((t_sec, np.where(good[:, None], yx, np.nan)))
        while len(self._recent) > 1 and not self._recent[0][0] >= t_sec - cfg.hold_sec:
            self._recent.popleft()  # 這幀一定留著
        pts = np.stack([p for _, p in self._recent])  # (幀, 17, 2)
        pts = pts[:, ~np.isnan(pts[:, :, 0]).all(axis=0)]  # 這段時間可信過的點（這幀的一定在）
        y0, x0 = np.nanpercentile(pts, cfg.trim_pct, axis=0).min(axis=0)
        y1, x1 = np.nanpercentile(pts, 100 - cfg.trim_pct, axis=0).max(axis=0)
        side = max(cfg.expand * max(y1 - y0, x1 - x0), 1.5 * torso_len)
        measured = np.array([(y0 + y1) / 2, (x0 + x1) / 2, side])
        if self._box is None:
            self._box = measured
        else:
            self._box = cfg.box_ema * self._box + (1 - cfg.box_ema) * measured
