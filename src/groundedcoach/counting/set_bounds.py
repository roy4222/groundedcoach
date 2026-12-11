"""計次界線（D2d 步驟 3）：彎腰拿起、放下啞鈴這類「組外」的動作不算一下（outside_set）。

逐幀核心的每下把關（analysis.frame_processor.GATE_REGISTRY 預先登記），同時是觀察者
（每幀記肩、髖的高度與上臂長）。做法（proposed，未校正）：

- 一下裡肩膀上下移動了多少：這一下每幀的肩高取 p90 − p10（像素，擋掉偶發的跳點）。
  髖在這一下有 HIP_REF_MIN_RATIO 以上的幀看得到 ⇒ 改量「肩高 − 髖高」，鏡頭移動或拉近時
  肩、髖一起動，不會被當成彎腰；髖看不到（近拍）⇒ 量肩高本身（手機固定不動）。
- 移動量 > GC_SET_SHOULDER_SHIFT × 上臂長（這一下的中位數；proposed 0.5）⇒ 不算，原因 outside_set。
  彎舉做對時肩膀幾乎不動；彎腰拿起、放下時肩膀相對髖往下一大段。

票面原本的提案是「和已經算進去的下的肩高中位數比」，改成這個做法的原因（實測，PR 有表）：
期中 9 支 CC BY 片有剪接、鏡頭移動與拉近，整組的基準會跟著跳，3 支片誤殺 4 下；
每下自己量移動量就沒有這個問題，也不用等基準，上傳與即時行為相同（不必回頭補判）。

肩膀本來就會大幅上下的動作（深蹲）在動作外掛寫 `SET_BOUNDARY = None` 關掉；沒寫 ⇒ 用這個做法。
點可不可用：score ≥ 後端的 conf_min，且後端有給 in_frame 時要在畫面內。
"""

from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import KP

ENV_SHOULDER_SHIFT = "GC_SET_SHOULDER_SHIFT"
DEFAULT_SHOULDER_SHIFT = 0.5  # 上臂長的倍數；proposed，未校正（票面提案值）
HIP_REF_MIN_RATIO = 0.8  # 髖看得到的幀達到這個比例，才拿髖當參考點
MIN_FRAMES = 3  # 一下裡至少要有幾幀量得到肩高才判
REASON = "outside_set"
METHOD = "shoulder_travel_in_rep"
BASIS = "proposed"
SIDES = ("left", "right")

Point = tuple[float, float, float] | None  # 一側的 (肩 y, 髖 y 或 nan, 上臂長或 nan)，像素


def shoulder_shift() -> float:
    """GC_SET_SHOULDER_SHIFT（> 0，上臂長的倍數）；沒設 ⇒ 0.5。"""
    raw = os.environ.get(ENV_SHOULDER_SHIFT)
    if not raw:
        return DEFAULT_SHOULDER_SHIFT
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if not v > 0:
        raise GCError(f"{ENV_SHOULDER_SHIFT} must be a positive number, got {raw!r}")
    return v


def side_points(pose, conf_min: float) -> dict[str, Point]:
    """這一幀左右各一組 (肩 y, 髖 y, 上臂長)；肩不可用 ⇒ None，髖或肘不可用 ⇒ 該欄 nan。"""
    kp = pose.keypoints
    w = pose.frame_w or 1
    h = pose.frame_h or 1
    inf = pose.in_frame

    def usable(name: str) -> bool:
        i = KP[name]
        return float(kp[i, 2]) >= conf_min and (inf is None or bool(inf[i]))

    def px(name: str) -> tuple[float, float]:
        i = KP[name]
        return float(kp[i, 1]) * w, float(kp[i, 0]) * h

    out: dict[str, Point] = {}
    for s in SIDES:
        if not usable(f"{s}_shoulder"):
            out[s] = None
            continue
        sh = px(f"{s}_shoulder")
        hip = px(f"{s}_hip")[1] if usable(f"{s}_hip") else math.nan
        arm = math.dist(sh, px(f"{s}_elbow")) if usable(f"{s}_elbow") else math.nan
        out[s] = (sh[1], hip, arm)
    return out


def rep_travel(frames: list[dict[str, Point]], side: str) -> tuple[float, float, bool] | None:
    """一下的 (移動量, 上臂長, 有沒有拿髖當參考)，像素；量不到 ⇒ None。

    side 是 left／right ⇒ 只看那一側；both ⇒ 兩側平均（髖要兩側都在才算有）。
    """
    sides = (side,) if side in SIDES else SIDES
    sh, hip, arm = [], [], []
    for f in frames:
        pts = [p for p in (f.get(s) for s in sides) if p is not None]
        if len(pts) < len(sides):
            continue
        sh.append(float(np.mean([p[0] for p in pts])))
        hip.append(float(np.mean([p[1] for p in pts])))
        arms = [p[2] for p in pts if not math.isnan(p[2])]
        if arms:
            arm.append(max(arms))
    if len(sh) < MIN_FRAMES or not arm:
        return None
    ys = np.array(sh)
    hips = np.array(hip)
    use_hip = bool(np.mean(~np.isnan(hips)) >= HIP_REF_MIN_RATIO)
    if use_hip:
        keep = ~np.isnan(hips)
        ys = ys[keep] - hips[keep]
    travel = float(np.percentile(ys, 90) - np.percentile(ys, 10))
    return travel, float(np.median(arm)), use_hip


class SetBoundary:
    """每下把關＋觀察者。finish 回 session 的 `set_bounds`（算進去的第一下開始到最後一下結束）。

    ctx：analysis.frame_processor.AnalysisContext（登記的把關用 `SetBoundary(ctx)` 建）。
    動作外掛寫 `SET_BOUNDARY = None` ⇒ 不把關，set_bounds 填 null。
    """

    def __init__(
        self,
        ctx: Any = None,
        *,
        shift: float | None = None,
        conf_min: float | None = None,
        enabled: bool | None = None,
    ):
        self.shift = shoulder_shift() if shift is None else float(shift)
        if conf_min is None and ctx is not None:
            conf_min = getattr(ctx, "pose_conf_min", None)
            rules = getattr(ctx, "rules", None)
            if conf_min is None and rules is not None:
                conf_min = rules.counter.get("conf_min")
        self.conf_min = float(conf_min) if conf_min is not None else 0.3
        if enabled is None:
            enabled = _plugin_method(ctx) is not None
        self.enabled = bool(enabled)
        self._frames: dict[float, dict[str, Point]] = {}  # t → 左右的 (肩, 髖, 上臂)
        self._rows: list = []  # on_rep 收到的 RepRow（finish 算 set_bounds）

    # ---- FrameObserver ----
    def _record(self, out) -> None:
        if self.enabled and out.t_sec not in self._frames:
            self._frames[out.t_sec] = side_points(out.pose, self.conf_min)

    def on_frame(self, rgb, out) -> None:
        self._record(out)

    def on_rep(self, event, row) -> None:
        self._rows.append(row)

    def finish(self) -> dict:
        counted = [r for r in self._rows if r.counted]
        if not self.enabled or not counted:
            return {"set_bounds": None}
        return {
            "set_bounds": {
                "t_start": min(r.t_start for r in counted),
                "t_end": max(r.t_end for r in counted),
                "method": METHOD,
                "basis": BASIS,
            }
        }

    # ---- RepGate ----
    def travel(self, event) -> tuple[float, float, bool] | None:
        """這一下的 (移動量, 上臂長, 有沒有拿髖當參考)；給測試與實驗看數字用。"""
        frames = [self._frames[t] for t, _ in event.window if t in self._frames]
        return rep_travel(frames, event.side)

    def review(self, event, ctx) -> tuple[bool, str | None]:
        if not self.enabled:
            return True, None
        self._record(ctx.frame)  # 完成這一下的那一幀，on_frame 還沒收到
        got = self.travel(event)
        if got is None:
            return True, None  # 量不到就不擋（不確定就不退）
        travel, arm, _ = got
        if arm > 0 and travel > self.shift * arm:
            return False, REASON
        return True, None


def _plugin_method(ctx: Any) -> str | None:
    """動作外掛的 SET_BOUNDARY（沒寫 ⇒ METHOD；寫 None ⇒ 不把關）。沒有 ctx ⇒ METHOD。"""
    exercise = getattr(ctx, "exercise", None)
    if not exercise:
        return METHOD
    from groundedcoach.exercises import load_plugin

    settings = getattr(ctx, "settings", None)
    plugin = load_plugin(exercise, getattr(settings, "exercises_dir", None))
    return plugin.set_boundary
