"""儲存層的設定（config.Settings 已凍結，store 的設定放這裡）。

變數名與說明見 env.d/D5a.env；測試用 StoreSettings(...) 直接建，不碰環境變數。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError

DEFAULT_LOCK_TIMEOUT = 10.0  # 秒；等檔案鎖超過這麼久就報錯，不搶


def _env_seconds(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise GCError(f"{name} 要是秒數，拿到 {raw!r}") from None
    if value <= 0:
        raise GCError(f"{name} 要大於 0，拿到 {value}")
    return value


@dataclass(frozen=True)
class StoreSettings:
    """data_dir：使用者資料（背景、報告、索引）；runs_dir：分析輸出（Vision 寫，這裡只讀）。"""

    data_dir: Path = field(default_factory=lambda: load_settings().data_dir)  # GC_DATA_DIR
    runs_dir: Path = field(default_factory=lambda: load_settings().runs_dir)  # GC_RUNS_DIR
    lang: str = field(default_factory=lambda: load_settings().lang)  # GC_LANG
    lock_timeout: float = field(
        default_factory=lambda: _env_seconds("GC_STORE_LOCK_TIMEOUT", DEFAULT_LOCK_TIMEOUT)
    )

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def owners_dir(self) -> Path:
        return self.data_dir / "session_owners"

    @property
    def sessions_dir(self) -> Path:
        return self.runs_dir / "sessions"


def load_store_settings() -> StoreSettings:
    return StoreSettings()
