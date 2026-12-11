"""姿勢後端：換模型只改一個設定（GC_POSE_BACKEND），加模型只加一個檔。

加一個後端 ＝ 在這個資料夾放 `<名>.py`，裡面要有：
- `NAME = "<名>"`（和檔名相同）
- `create(settings: PoseSettings, fps: float) -> PoseBackend`

檔名開頭是底線的不算後端。`available_backends()` 只列檔名、不 import，
所以某個後端缺選用套件時，其他後端照樣能列出、能用。
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Protocol

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose
from groundedcoach.vision.settings import PoseSettings, load_pose_settings
from groundedcoach.vision.view import ViewThresholds


class PoseBackend(Protocol):
    """一律輸出期中的 17 點 (y, x, score)，原始幀相對座標（schema.FramePose）。"""

    name: str  # 寫進 session.model.pose，例如 movenet_thunder
    view_thresholds: ViewThresholds  # 這個後端的正面與側面比值門檻
    conf_min: float  # 這個後端自己的關節可信門檻；建構時用 vision.calibration.backend_conf_min 取（ROY-714）

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        """一幀 RGB（H, W, 3）uint8 → FramePose；人物鎖定與平滑都在後端裡。"""
        ...

    def meta(self) -> dict:
        """session.model 的內容：{"pose", "onnx", "threads"}；不放絕對路徑。"""
        ...

    def close(self) -> None: ...


def available_backends() -> list[str]:
    """這個資料夾裡的後端名稱（排序）。"""
    return sorted(m.name for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))


def make_backend(
    name: str | None = None, *, settings: PoseSettings | None = None, fps: float = 30.0
) -> PoseBackend:
    """name 沒給 ⇒ 用設定（GC_POSE_BACKEND，或舊變數 GC_POSE_MODEL）。找不到 ⇒ GCError 列出可用的。"""
    settings = settings if settings is not None else load_pose_settings()
    name = name or settings.backend
    available = available_backends()
    if name not in available:
        raise GCError(
            f"unknown pose backend: {name} (available: {', '.join(available)}; set GC_POSE_BACKEND)"
        )
    mod = importlib.import_module(f"{__name__}.{name}")
    if getattr(mod, "NAME", None) != name or not callable(getattr(mod, "create", None)):
        raise GCError(
            f"pose backend {name}.py must define NAME = {name!r} and create(settings, fps)"
        )
    return mod.create(settings, fps)
