"""姿勢後端的設定。config.Settings 已凍結（ROY-635），新設定都放這裡。

環境變數（範例見 env.d/D2a1.env、env.d/D2b.env）：
- GC_POSE_BACKEND：用哪個後端（vision/backends/<名>.py），預設 mediapipe（ROY-670）。
- GC_MOVENET_VARIANT：thunder｜lightning，預設 thunder（12/10 實測 Lightning 漏算）。
- GC_FAKE_REPS：假後端要做幾下，預設 5。
- 舊變數 GC_POSE_MODEL=fake｜lightning｜thunder 仍可用；有設就以它為準，蓋過上面兩個
  （蓋掉有設的新變數時，stderr 印一行 warning）。
- 後端自己的設定（例如 GC_MEDIAPIPE_MODEL）由後端模組自己讀；重跑要帶的變數由後端模組的
  rerun_env(ps) 提供（ROY-670）。
"""

from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError

DEFAULT_BACKEND = "mediapipe"  # ROY-670：MediaPipe 主用，MoveNet Thunder 備援
MOVENET_VARIANTS = ("thunder", "lightning")
DEFAULT_MOVENET_VARIANT = "thunder"
DEFAULT_FAKE_REPS = 5

# 舊變數 GC_POSE_MODEL 的值 → (後端, MoveNet 版本)
LEGACY_POSE_MODELS: dict[str, tuple[str, str | None]] = {
    "fake": ("fake", None),
    "lightning": ("movenet", "lightning"),
    "thunder": ("movenet", "thunder"),
}
# config.Settings.pose_model 沒設環境變數時的值（期中預設）；分不出「沒設」和「設成 lightning」
LEGACY_UNSET_VALUE = "lightning"


@dataclass(frozen=True)
class PoseSettings:
    base: Settings  # 模型資料夾、ORT 執行緒、GC_POSE_ONNX 照舊從這裡讀
    backend: str
    movenet_variant: str = DEFAULT_MOVENET_VARIANT
    fake_reps: int = DEFAULT_FAKE_REPS


def legacy_pose_model(base: Settings) -> str | None:
    """舊變數 GC_POSE_MODEL 有設 ⇒ 它的值；沒設 ⇒ None。

    base.pose_model 沒設環境變數時是 "lightning"，所以要看環境變數本身。
    程式直接建 Settings(pose_model="fake") 這類非預設值，也算有設。空字串算沒設。
    """
    explicit = bool(os.environ.get("GC_POSE_MODEL")) or base.pose_model != LEGACY_UNSET_VALUE
    return (base.pose_model or None) if explicit else None


def _fake_reps() -> int:
    raw = os.environ.get("GC_FAKE_REPS")
    if not raw:
        return DEFAULT_FAKE_REPS
    try:
        reps = int(raw)
    except ValueError:
        reps = -1
    if reps < 0:
        raise GCError(f"GC_FAKE_REPS must be a non-negative integer, got {raw!r}")
    return reps


_warned: set[str] = set()


def _warn_legacy_override(legacy: str, backend: str, variant: str) -> None:
    """舊變數 GC_POSE_MODEL 蓋掉有設的新變數 ⇒ stderr 一行 warning（同一個程序只印一次）。"""
    ignored = []
    new_backend = os.environ.get("GC_POSE_BACKEND")
    if new_backend and new_backend != backend:
        ignored.append(f"GC_POSE_BACKEND={new_backend}")
    new_variant = os.environ.get("GC_MOVENET_VARIANT")
    if backend == "movenet" and new_variant and new_variant != variant:
        ignored.append(f"GC_MOVENET_VARIANT={new_variant}")
    if not ignored:
        return
    msg = (
        f"warning: GC_POSE_MODEL={legacy} overrides {', '.join(ignored)}; "
        "unset GC_POSE_MODEL (check .env) to use the new settings"
    )
    if msg not in _warned:
        _warned.add(msg)
        print(msg, file=sys.stderr)


def load_pose_settings(base: Settings | None = None) -> PoseSettings:
    """讀環境變數；設定值不合法 ⇒ GCError（CLI 算使用錯誤，結束碼 2）。"""
    base = base if base is not None else load_settings()
    backend = os.environ.get("GC_POSE_BACKEND") or DEFAULT_BACKEND
    variant = os.environ.get("GC_MOVENET_VARIANT") or DEFAULT_MOVENET_VARIANT
    legacy = legacy_pose_model(base)
    if legacy is not None:
        if legacy not in LEGACY_POSE_MODELS:
            raise GCError(
                f"unknown GC_POSE_MODEL: {legacy} (known: {', '.join(LEGACY_POSE_MODELS)}; "
                "or unset it and use GC_POSE_BACKEND)"
            )
        backend, legacy_variant = LEGACY_POSE_MODELS[legacy]
        variant = legacy_variant or variant
        _warn_legacy_override(legacy, backend, variant)
    if variant not in MOVENET_VARIANTS:
        raise GCError(
            f"unknown GC_MOVENET_VARIANT: {variant} (known: {', '.join(MOVENET_VARIANTS)})"
        )
    return PoseSettings(base=base, backend=backend, movenet_variant=variant, fake_reps=_fake_reps())


def rerun_env(ps: PoseSettings) -> dict[str, str]:
    """重跑指令要寫的環境變數，重現同一個後端（eval/flaw_run.py 用）。

    能用舊變數 GC_POSE_MODEL 表達就寫它：它蓋過其他姿勢設定，命令列的值 .env 也蓋不掉。
    其他後端寫 GC_POSE_BACKEND，並把 GC_POSE_MODEL 設成空字串，擋掉 .env 裡的舊值。
    """
    if ps.backend == "fake":
        return {"GC_POSE_MODEL": "fake", "GC_FAKE_REPS": str(ps.fake_reps)}
    if ps.backend == "movenet":
        return {"GC_POSE_MODEL": ps.movenet_variant}
    env = {"GC_POSE_MODEL": "", "GC_POSE_BACKEND": ps.backend}
    try:
        mod = importlib.import_module(f"groundedcoach.vision.backends.{ps.backend}")
    except ImportError:
        return env  # 後端檔不在：make_backend 會先擋下，這裡不重複報錯
    own = getattr(mod, "rerun_env", None)  # 後端自己的設定（例如 GC_MEDIAPIPE_MODEL）
    if callable(own):
        env.update(own(ps))
    return env
