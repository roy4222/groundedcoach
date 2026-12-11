"""每幀特徵（spec §6.2）。看不到（score < conf_min）的特徵填 None。

動作相關的特徵由動作外掛算（`exercises/<id>/features.py` 的 `frame_features`，見
`groundedcoach.exercises`）；這裡只算共用的部分：軀幹長與傾角、信心與每側信心。

除 spec 列出的 key 外，另有輔助 key（下游可用，不是合約）：
`side_conf_left/right`（該側計次關節平均 score，side_policy="best"／"deepest" 用）、
`conf_<關鍵點名>`（相關關節的 score，rep row 的 visible_joints 用）、
`inframe_<側>_<關節>`（D2d：這個點落在畫面內 1.0、畫面外 0.0；後端分不出來 None，
來自 `FramePose.in_frame`；規則逐條判定用它把關，見 counting/rule_checks.py）、
squat 的 `body_line_left/right`（angle(肩,髖,踝)）。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from groundedcoach.counting.geometry import (
    angle,
    to_px,
    torso_length,
    trunk_tilt_deg,
    visible,
)
from groundedcoach.counting.rule_checks import PAIRED_JOINTS
from groundedcoach.exercises import load_plugin
from groundedcoach.schema import KP, FramePose

SIDES = ("left", "right")
# side_policy="deepest"：兩側 side_conf 差距在這以內算「一樣可信」（提案值，ROY-713）
DEFAULT_SIDE_CONF_MARGIN = 0.1


def _torso(kp: np.ndarray, px: np.ndarray, conf_min: float) -> tuple[float | None, str | None]:
    """回 (軀幹長, 用哪一側)。四點都看得到用中點（side="both"）；否則用看得到的單側。"""
    if visible(kp, ["left_shoulder", "right_shoulder", "left_hip", "right_hip"], conf_min):
        return torso_length(px), "both"
    for s in SIDES:
        if visible(kp, [f"{s}_shoulder", f"{s}_hip"], conf_min):
            return float(np.linalg.norm(px[KP[f"{s}_shoulder"]] - px[KP[f"{s}_hip"]])), s
    return None, None


def _point(kp: np.ndarray, px: np.ndarray, joint: str, conf_min: float) -> np.ndarray | None:
    """兩側都看得到取中點，只看得到一側取那側，都看不到 None。"""
    vis = [s for s in SIDES if visible(kp, [f"{s}_{joint}"], conf_min)]
    if not vis:
        return None
    return np.mean([px[KP[f"{s}_{joint}"]] for s in vis], axis=0)


def _nz(x: float | None) -> float | None:
    """torso_len 為 0 時避免除 0。"""
    return x if x else None


@dataclass(frozen=True)
class FrameHelpers:
    """外掛 `frame_features(kp, px, helpers)` 的第三個參數：引擎算好的共用量與小工具。"""

    kp: np.ndarray  # (17, 3) y, x, score
    px: np.ndarray  # (17, 2) 像素 x, y
    conf_min: float
    torso_len: float | None  # 軀幹長（像素）；看不到 None
    torso_norm: float | None  # 拿來正規化的軀幹長：看不到或為 0 時 None
    trunk_tilt: float | None  # 軀幹與垂直線的夾角（度）
    sides: tuple[str, str] = SIDES

    def visible(self, names: list[str]) -> bool:
        return visible(self.kp, names, self.conf_min)

    def angle(self, a: str, b: str, c: str) -> float | None:
        """∠abc（頂點 b，度）；三點有一點看不到 ⇒ None。"""
        if not self.visible([a, b, c]):
            return None
        return angle(self.px[KP[a]], self.px[KP[b]], self.px[KP[c]])

    def point(self, joint: str) -> np.ndarray | None:
        """兩側都看得到取中點，只看得到一側取那側，都看不到 None。"""
        return _point(self.kp, self.px, joint, self.conf_min)


def frame_features(
    pose: FramePose, exercise: str, conf_min: float, *, exercises_dir: Path | None = None
) -> dict[str, float | None]:
    """exercises_dir 沒給時外掛從 GC_EXERCISES_DIR 找（見 groundedcoach.exercises）。"""
    plugin = load_plugin(exercise, exercises_dir)
    kp = np.asarray(pose.keypoints, dtype=np.float64)
    px = to_px(kp, pose.frame_w, pose.frame_h)
    torso_len, torso_side = _torso(kp, px, conf_min)
    helpers = FrameHelpers(
        kp=kp,
        px=px,
        conf_min=conf_min,
        torso_len=torso_len,
        torso_norm=_nz(torso_len),
        trunk_tilt=trunk_tilt_deg(px, torso_side) if torso_side else None,
    )
    f: dict[str, float | None] = dict(plugin.frame_features(kp, px, helpers))

    # 以下是引擎的鍵：寫在外掛的鍵之後，同名就蓋掉
    f["trunk_tilt"] = helpers.trunk_tilt
    f["torso_len"] = torso_len
    names = [f"{s}_{j}" for j in plugin.joints for s in SIDES]
    f["conf_mean"] = float(np.mean([kp[KP[n], 2] for n in names]))
    for n in names:
        f[f"conf_{n}"] = float(kp[KP[n], 2])
    for s in SIDES:
        f[f"side_conf_{s}"] = float(np.mean([kp[KP[f"{s}_{j}"], 2] for j in plugin.counter_joints]))
    inf = pose.in_frame
    for j in PAIRED_JOINTS:
        for s in SIDES:
            f[f"inframe_{s}_{j}"] = None if inf is None else float(bool(inf[KP[f"{s}_{j}"]]))
    return f


def counter_feature(feats: dict, rules) -> tuple[float | None, str]:
    """依 side_policy 取計次用的值。

    "min"：兩側看得到的最小值；"best"：看得到的側中 side_conf 較高者；"left"／"right"：固定一側。
    "deepest"：先留 side_conf 和最高那側差不到 counter.side_conf_margin（預設 0.1）的側，
    再取動作做得較深的一側（down_then_up 取值小的，up_then_down 取值大的）。
    兩側都看不到 ⇒ (None, "both")。

    "deepest" 的理由（ROY-713）：MediaPipe 兩腿的信心都接近 1.0，"best" 只看信心，會一直選到
    朝鏡頭、被縮短的那條腿（2D 膝角一直約 170°，一下都不算）。蹲下時兩腿一起彎，2D 看起來
    彎得較深的那條就是比較接近側面、沒被縮短的腿。信心差很多時（MoveNet 側拍，後面那條腿被擋），
    只剩可信的那側，和 "best" 相同，不會被亂跳的那條腿騙去多算。
    """
    name = rules.counter["feature"]
    policy = rules.counter.get("side_policy", "min")
    vals = {s: feats.get(f"{name}_{s}") for s in SIDES}
    avail = [s for s in SIDES if vals[s] is not None]
    if policy in SIDES:
        avail = [s for s in avail if s == policy]
    if not avail:
        return None, "both"
    if policy == "best":
        side = max(avail, key=lambda s: feats.get(f"side_conf_{s}") or 0.0)
    elif policy == "deepest":
        seen = {s: float(v) for s in avail if (v := vals[s]) is not None}
        conf = {s: feats.get(f"side_conf_{s}") or 0.0 for s in seen}
        margin = float(rules.counter.get("side_conf_margin", DEFAULT_SIDE_CONF_MARGIN))
        top = max(conf.values())
        close = [s for s in seen if top - conf[s] <= margin + 1e-9]  # 剛好差 margin 也算
        deeper = max if rules.counter.get("direction", "down_then_up") == "up_then_down" else min
        side = deeper(close, key=seen.__getitem__)
    else:
        side = min(avail, key=lambda s: vals[s])
    return vals[side], side
