"""設定：全部從環境變數（或 .env）讀，不寫死任何主機路徑。

各主機的實際值見 docs/brief.md §7 與 docs/spec.md §3。
只讀取、不驗證存在；要不要擋「檔案不存在」由呼叫端決定（見 docs/spec.md §9 錯誤處理）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent  # src/groundedcoach
REPO_ROOT = PACKAGE_DIR.parent.parent  # 套件在 src/ 底下，往上三層才是 repo 根
EXERCISES_DIR = PACKAGE_DIR / "exercises"  # <id>/rules.json

# 從 GC_ENV_FILE（預設 ./.env）載入；已存在的環境變數優先，不覆蓋。
load_dotenv(os.environ.get("GC_ENV_FILE", ".env"), override=False)

DEFAULT_LLM_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_LLM_BASE_URL = "https://openrouter.ai/api/v1"
# USD per 1M tokens（brief D8）；OpenRouter 有尖峰／離峰價，實際成本以 usage × 這兩個數算，寫進 log。
DEFAULT_PRICE_IN_PER_M = 0.15
DEFAULT_PRICE_OUT_PER_M = 0.60

POSE_MODEL_SUBDIR = {"lightning": "115L", "thunder": "115T"}


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else default


@dataclass(frozen=True)
class Settings:
    """一次讀完所有設定；測試用 Settings(...) 直接建，不碰環境變數。

    欄位在 ROY-635 之後凍結（tests/test_config_frozen.py）：新設定寫在各套件的 settings.py。
    """

    data_dir: Path = field(default_factory=lambda: _env_path("GC_DATA_DIR", REPO_ROOT / "data"))
    video_dir: Path | None = None
    model_dir: Path | None = None
    pose_model: str = field(default_factory=lambda: os.environ.get("GC_POSE_MODEL", "lightning"))
    pose_onnx: Path | None = field(
        default_factory=lambda: (
            Path(os.environ["GC_POSE_ONNX"]).expanduser()
            if os.environ.get("GC_POSE_ONNX")
            else None
        )
    )
    runs_dir: Path = field(default_factory=lambda: _env_path("GC_RUNS_DIR", REPO_ROOT / "runs"))
    exercises_dir: Path = field(
        default_factory=lambda: _env_path("GC_EXERCISES_DIR", EXERCISES_DIR)
    )
    ort_intra_threads: int = field(
        default_factory=lambda: int(os.environ.get("GC_ORT_THREADS", "4"))
    )
    llm_model: str = field(
        default_factory=lambda: os.environ.get("GC_LLM_MODEL", DEFAULT_LLM_MODEL)
    )
    llm_base_url: str = field(
        default_factory=lambda: os.environ.get("GC_LLM_BASE_URL", DEFAULT_LLM_BASE_URL)
    )
    price_in_per_m: float = field(
        default_factory=lambda: float(os.environ.get("GC_LLM_PRICE_IN", DEFAULT_PRICE_IN_PER_M))
    )
    price_out_per_m: float = field(
        default_factory=lambda: float(os.environ.get("GC_LLM_PRICE_OUT", DEFAULT_PRICE_OUT_PER_M))
    )
    lang: str = field(default_factory=lambda: os.environ.get("GC_LANG", "en"))

    @property
    def resolved_video_dir(self) -> Path:
        return self.video_dir or _env_path("GC_VIDEO_DIR", self.data_dir / "test_videos")

    @property
    def resolved_model_dir(self) -> Path:
        """放 115L/、115T/ 的那一層（各主機實際值見 docs/spec.md §3）。"""
        return self.model_dir or _env_path("GC_MODEL_DIR", self.data_dir / "models" / "models")

    @property
    def resolved_pose_onnx(self) -> Path:
        if self.pose_onnx:
            return self.pose_onnx
        sub = POSE_MODEL_SUBDIR.get(self.pose_model, self.pose_model)
        return self.resolved_model_dir / sub / "model_float32.onnx"

    @property
    def api_key(self) -> str | None:
        """只在這裡讀；絕不印、不寫 log、不進 session JSON。"""
        return os.environ.get("OPENROUTER_API_KEY") or None


def load_settings() -> Settings:
    return Settings()
