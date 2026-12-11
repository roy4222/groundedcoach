"""取景檢查（D2d 步驟 1）：頭、髖、腳各有幾成的幀落在畫面內；不夠就提醒「手機放遠一點」。

掛在逐幀核心上的觀察者（analysis.frame_processor.OBSERVER_REGISTRY 預先登記）。每幀看三個部位：

- 頭：鼻子在畫面內，或兩耳都在畫面內。
- 髖：左髖或右髖在畫面內。
- 腳：左踝或右踝在畫面內。

「在畫面內」用 `FramePose.in_frame`（MediaPipe 有）。後端分不出來（in_frame 是 None，
MoveNet、假後端）才退回「score 不低於後端的 conf_min」。可信度高不代表點在畫面內
（12/10 實測：髖點可信度 0.72–0.89，卻只有 35–57% 的幀在畫面內），所以有 in_frame 就只看它。

三個部位的比例都不低於 `GC_FRAMING_MIN_RATIO`（proposed 0.8，未校正）⇒ ok。
不 ok ⇒ hint_code＝move_camera_back。後端只給代碼，提示文字由前端照代碼顯示。
取景不合格不擋分析：計次照算，只在 session 多一個 `framing`。

提前提醒：分析到第 EARLY_FRAMES 幀起，`progress_note()` 回暫時的提示代碼（到目前為止的比例
不夠時），上傳流程經進度回呼的 note 送出（pipeline.analyze_video）。
"""

from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import KP

ENV_MIN_RATIO = "GC_FRAMING_MIN_RATIO"
DEFAULT_MIN_RATIO = 0.8  # proposed，未校正（票面提案值）
EARLY_FRAMES = 15  # 分析到第幾幀起送暫時的提示
HINT_MOVE_CAMERA_BACK = "move_camera_back"
BASIS = "proposed"
PARTS = ("head", "hips", "feet")


def framing_min_ratio() -> float:
    """GC_FRAMING_MIN_RATIO（0–1）；沒設 ⇒ 0.8。"""
    raw = os.environ.get(ENV_MIN_RATIO)
    if not raw:
        return DEFAULT_MIN_RATIO
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if not 0.0 <= v <= 1.0:
        raise GCError(f"{ENV_MIN_RATIO} must be a number between 0 and 1, got {raw!r}")
    return v


def points_in_frame(pose, conf_min: float) -> np.ndarray:
    """(17,) bool：每個點在不在畫面內。有 in_frame 用它；沒有才退回 score ≥ conf_min。"""
    if pose.in_frame is not None:
        return np.asarray(pose.in_frame, dtype=bool)
    return np.asarray(pose.keypoints, dtype=np.float64)[:, 2] >= conf_min


def parts_in_frame(pose, conf_min: float) -> dict[str, bool]:
    """這一幀頭、髖、腳各在不在畫面內。"""
    inf = points_in_frame(pose, conf_min)

    def on(name: str) -> bool:
        return bool(inf[KP[name]])

    return {
        "head": on("nose") or (on("left_ear") and on("right_ear")),
        "hips": on("left_hip") or on("right_hip"),
        "feet": on("left_ankle") or on("right_ankle"),
    }


class FramingObserver:
    """逐幀核心的觀察者：累計頭、髖、腳在畫面內的幀數；finish 回 session 的 `framing`。

    ctx：analysis.frame_processor.AnalysisContext（登記的觀察者用 `FramingObserver(ctx)` 建）。
    conf_min：只在後端沒給 in_frame 時用；沒給 ⇒ ctx.pose_conf_min（後端的），再沒有 ⇒ 規則檔的。
    """

    def __init__(
        self,
        ctx: Any = None,
        *,
        min_ratio: float | None = None,
        conf_min: float | None = None,
    ):
        self.min_ratio = framing_min_ratio() if min_ratio is None else float(min_ratio)
        if conf_min is None and ctx is not None:
            conf_min = getattr(ctx, "pose_conf_min", None)
            rules = getattr(ctx, "rules", None)
            if conf_min is None and rules is not None:
                conf_min = rules.counter.get("conf_min")
        self.conf_min = float(conf_min) if conf_min is not None else 0.3
        self.n_frames = 0
        self._hits = dict.fromkeys(PARTS, 0)

    # ---- FrameObserver ----
    def on_frame(self, rgb, out) -> None:
        self.n_frames += 1
        for part, ok in parts_in_frame(out.pose, self.conf_min).items():
            self._hits[part] += int(ok)

    def on_rep(self, event, row) -> None:
        """取景只看每幀，不看每一下。"""

    def finish(self) -> dict:
        """一幀都沒分析到 ⇒ framing 是 null（沒有東西可判，不提醒）。"""
        return {"framing": self.summary() if self.n_frames else None}

    # ---- 查詢 ----
    def _raw(self) -> dict[str, float]:
        n = self.n_frames
        return {p: self._hits[p] / n if n else 0.0 for p in PARTS}

    def ratios(self) -> dict[str, float]:
        """各部位在畫面內的比例（三位小數，輸出用）。"""
        return {p: round(v, 3) for p, v in self._raw().items()}

    def summary(self) -> dict[str, Any]:
        """合約 C1 的 framing：parts、ok、hint_code、min_ratio、basis。合不合格用沒四捨五入的比例判。"""
        ok = self.n_frames > 0 and all(v >= self.min_ratio for v in self._raw().values())
        return {
            "ok": ok,
            "parts": self.ratios(),
            "hint_code": None if ok else HINT_MOVE_CAMERA_BACK,
            "min_ratio": self.min_ratio,
            "basis": BASIS,
        }

    def progress_note(self) -> str | None:
        """暫時的提示：分析到第 EARLY_FRAMES 幀起，到目前為止不合格 ⇒ 提示代碼；否則 None。"""
        if self.n_frames < EARLY_FRAMES:
            return None
        return self.summary()["hint_code"]
