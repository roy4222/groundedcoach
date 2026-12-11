"""API 的設定：全部從環境變數讀（變數清單見 env.d/D1e.env）。

只綁 127.0.0.1：這張的 API 不能直接對外（對外入口是 C 區塊 D7a1、X4a 的事）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.config import REPO_ROOT, load_settings
from groundedcoach.errors import GCError

HOST = "127.0.0.1"
DEFAULT_PORT = 8080
RUNNERS = ("fixture", "orchestrator")
LANGS = ("en", "zh")


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise GCError(f"{name} must be an integer, got {raw!r}") from None


@dataclass(frozen=True)
class ApiSettings:
    """測試用 ApiSettings(...) 直接建；正式用 load_api_settings()。"""

    runs_dir: Path
    exercises_dir: Path
    port: int = DEFAULT_PORT
    runner: str = "fixture"
    open: bool = False  # GC_API_OPEN=1：允許沒有守門模組（groundedcoach.api.security）就啟動
    default_lang: str = "en"
    contracts_dir: Path = field(default_factory=lambda: REPO_ROOT / "contracts")
    fixture_delay_ms: int = 0  # fixture runner 每則事件之間等多久（測重啟要讓 job 停在 running）
    orch_mode: str = "parallel"  # 交給總管的 GC_ORCH_MODE

    def __post_init__(self) -> None:
        if self.runner not in RUNNERS:
            raise GCError(f"GC_API_RUNNER must be one of {RUNNERS}, got {self.runner!r}")
        if self.default_lang not in LANGS:
            raise GCError(f"GC_LANG must be one of {LANGS}, got {self.default_lang!r}")
        if not 0 < self.port < 65536:
            raise GCError(f"GC_API_PORT out of range: {self.port}")


def load_api_settings() -> ApiSettings:
    base = load_settings()
    contracts = os.environ.get("GC_CONTRACTS_DIR")
    return ApiSettings(
        runs_dir=base.runs_dir,
        exercises_dir=base.exercises_dir,
        port=_env_int("GC_API_PORT", DEFAULT_PORT),
        runner=os.environ.get("GC_API_RUNNER", "fixture"),
        open=os.environ.get("GC_API_OPEN") == "1",
        default_lang=base.lang,
        contracts_dir=Path(contracts).expanduser() if contracts else REPO_ROOT / "contracts",
        fixture_delay_ms=_env_int("GC_API_FIXTURE_DELAY_MS", 0),
        orch_mode=os.environ.get("GC_ORCH_MODE", "parallel"),
    )
