"""計次界線（D2d 步驟 3）：彎腰拿起、放下啞鈴這類「組外」的動作不算一下（outside_set）。

逐幀核心的每下把關（analysis.frame_processor.GATE_REGISTRY 預先登記），同時是觀察者
（每幀記肩高與上臂長）。不用髖點（近拍時常在畫面外，12/10 實測）。做法（proposed，未校正）：
一下要「兩個條件都成立」才不算，門檻都是 GC_SET_SHOULDER_SHIFT 個上臂長（proposed 0.5）：

1. 肩膀在這一下裡上下移動得多：每幀肩高取 p90 − p10（像素）> 門檻 × 這一下的上臂長（中位數）。
2. 這一下的肩高（每幀中位數）離整組的基準遠：基準 ＝ 已經算進去的下的肩高中位數；
   |肩高 − 基準| > 門檻 × 那些下的上臂長中位數。

只看 1 會誤殺：近拍時姿勢模型在彎舉最高點那幾幀會把整個骨架放錯位置（肩點跳一千多像素、
可信度照樣 0.99，固定測試片 full 實測），移動量很大，但只占一下的一小段，中位數不受影響。
只看 2 也會誤殺：剪接、運鏡、拉近的片子，整個人在畫面上的位置跟著鏡頭換（期中 CC BY 片
3 支誤殺 4 下），但那一下裡肩膀幾乎不動。彎腰拿起、放下時兩個都大。

什麼時候判：
- 上傳模式：每下先算，finish 前用整組（所有還算數的下）的基準一次判完（RepGate 的 finalize）。
  逐下判的話，開頭拿啞鈴那兩下會把前幾下的基準拉到彎腰的高度，後面的彎舉全被誤殺
  （固定測試片 full 實測）；整組的中位數只要拿放的下不過半就不受影響。
- 即時模式（source.type＝live）：一下做完當下判，基準用已經算進去的下；滿 MIN_BASELINE_REPS 下
  （中位數至少 3 個）才有基準，之前的下先算、之後不改。開頭兩下以上是拿放時基準會偏（已知限制）。

肩膀本來就會大幅上下的動作（深蹲）在動作外掛寫 `SET_BOUNDARY = None` 關掉；沒寫 ⇒ 用這個做法。
點可不可用：score ≥ 後端的 conf_min，且後端有給 in_frame 時要在畫面內。
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from statistics import median
from typing import Any

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import KP

ENV_SHOULDER_SHIFT = "GC_SET_SHOULDER_SHIFT"
DEFAULT_SHOULDER_SHIFT = 0.5  # 上臂長的倍數；proposed，未校正（票面提案值）
MIN_BASELINE_REPS = 3
MIN_FRAMES = 3  # 一下裡至少要有幾幀量得到肩高才判
REASON = "outside_set"
METHOD = "shoulder_travel_and_height"
BASIS = "proposed"
SIDES = ("left", "right")

Point = tuple[float, float] | None  # 一側的 (肩 y, 上臂長或 nan)，像素；肩不可用 ⇒ None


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
    """這一幀左右各一組 (肩 y, 上臂長)；肩不可用 ⇒ None，肘不可用 ⇒ 上臂長是 nan。"""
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
        arm = math.dist(sh, px(f"{s}_elbow")) if usable(f"{s}_elbow") else math.nan
        out[s] = (sh[1], arm)
    return out


@dataclass(frozen=True)
class RepShoulder:
    """一下的肩膀量測（像素）：移動量 p90 − p10、肩高中位數、上臂長中位數。"""

    travel: float
    height: float
    arm: float


def rep_shoulder(frames: list[dict[str, Point]], side: str) -> RepShoulder | None:
    """side 是 left／right ⇒ 只看那一側；both ⇒ 兩側平均。量不到 ⇒ None。"""
    sides = (side,) if side in SIDES else SIDES
    ys, arms = [], []
    for f in frames:
        pts = [p for p in (f.get(s) for s in sides) if p is not None]
        if len(pts) < len(sides):
            continue
        ys.append(float(np.mean([p[0] for p in pts])))
        a = [p[1] for p in pts if not math.isnan(p[1])]
        if a:
            arms.append(max(a))
    if len(ys) < MIN_FRAMES or not arms:
        return None
    travel = float(np.percentile(ys, 90) - np.percentile(ys, 10))
    return RepShoulder(travel=travel, height=float(median(ys)), arm=float(median(arms)))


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
        live: bool | None = None,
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
        if live is None:
            source = getattr(ctx, "source", None) or {}
            live = source.get("type") == "live"
        self.live = bool(live)
        self._frames: dict[float, dict[str, Point]] = {}  # t → 左右的 (肩高, 上臂長)
        self._reps: dict[int, RepShoulder | None] = {}  # 進來時還算數的下
        self._rejected: set[int] = set()  # 這個把關退掉的下（不進基準）
        self._pending: list[
            int
        ] = []  # 先算、等 finalize 判的下（上傳全部；即時是還沒有基準時的下）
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

    # ---- 量測 ----
    def measure(self, event) -> RepShoulder | None:
        """這一下的肩膀量測（把關用；測試也拿來看數字）。"""
        frames = [self._frames[t] for t, _ in event.window if t in self._frames]
        return rep_shoulder(frames, event.side)

    def baseline(self, reps) -> tuple[float, float] | None:
        """(基準肩高, 上臂長)：reps 裡量得到的下取中位數；不滿 MIN_BASELINE_REPS 下 ⇒ None。"""
        got = [m for r in reps if (m := self._reps.get(r)) is not None]
        if len(got) < MIN_BASELINE_REPS:
            return None
        return median(m.height for m in got), median(m.arm for m in got)

    def _outside(self, m: RepShoulder | None, base: tuple[float, float]) -> bool:
        if m is None or m.arm <= 0:
            return False  # 量不到就不擋（不確定就不退）
        b_height, b_arm = base
        moved = m.travel > self.shift * m.arm
        away = b_arm > 0 and abs(m.height - b_height) > self.shift * b_arm
        return moved and away

    # ---- RepGate ----
    def review(self, event, ctx) -> tuple[bool, str | None]:
        if not self.enabled:
            return True, None
        self._record(ctx.frame)  # 完成這一下的那一幀，on_frame 還沒收到
        if not event.counted:
            return True, None  # 已經被退的下不進基準
        rep = event.rep_index
        counted = [r for r in self._reps if r not in self._rejected]
        self._reps[rep] = self.measure(event)
        base = self.baseline(counted) if self.live else None
        if base is None:  # 上傳：一律等 finalize；即時：還沒有基準
            self._pending.append(rep)
            return True, None
        if self._outside(self._reps[rep], base):
            self._rejected.add(rep)
            return False, REASON
        return True, None

    def finalize(self, rows) -> dict[int, str]:
        """上傳模式：用整組的基準（所有還算數的下）判每一下。即時模式不改（已經判過、先算的不回頭）。"""
        if not self.enabled or self.live or not self._pending:
            return {}
        still = {r.rep for r in rows if r.counted}
        base = self.baseline([r for r in self._reps if r in still])
        if base is None:
            return {}
        out = {
            r: REASON
            for r in self._pending
            if r in still and self._outside(self._reps.get(r), base)
        }
        self._rejected |= set(out)
        return out


def _plugin_method(ctx: Any) -> str | None:
    """動作外掛的 SET_BOUNDARY（沒寫 ⇒ METHOD；寫 None ⇒ 不把關）。沒有 ctx ⇒ METHOD。"""
    exercise = getattr(ctx, "exercise", None)
    if not exercise:
        return METHOD
    from groundedcoach.exercises import load_plugin

    settings = getattr(ctx, "settings", None)
    plugin = load_plugin(exercise, getattr(settings, "exercises_dir", None))
    return plugin.set_boundary
