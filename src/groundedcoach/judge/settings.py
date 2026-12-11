"""Form Judge 的設定（config.Settings 已凍結，judge 的設定放這裡）。

門檻都是提案值、還沒校正（X1b 會校正），可用環境變數覆寫：

| 變數 | 預設 | 意思 |
|---|---|---|
| GC_JUDGE_PROVIDER | fake | 用哪個 provider（providers/ 底下的檔，見 providers/__init__.py） |
| GC_JUDGE_YES_MIN | 0.7 | 選中的選項機率 ≥ 這個值才算確定（是非題：「是」的機率） |
| GC_JUDGE_NO_MAX | 0.3 | 是非題「是」的機率 ≤ 這個值算「否」 |
| GC_JUDGE_VISIBLE_MIN | 0.5 | 可見性題「是」的機率低於這個值，整下不可判 |
| GC_JUDGE_TIMEOUT_S | 10 | 一次模型呼叫最多等幾秒；逾時整下不可判 |
| GC_JUDGE_FAKE_SCRIPT | （空） | 假模型的腳本 JSON（格式見 providers/fake.py） |

測試用 JudgeSettings(...) 直接建，不碰環境變數。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise GCError(f"{name} 要是數字，拿到 {raw!r}") from None


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else None


@dataclass(frozen=True)
class JudgeSettings:
    provider: str = field(default_factory=lambda: os.environ.get("GC_JUDGE_PROVIDER") or "fake")
    yes_min: float = field(default_factory=lambda: _env_float("GC_JUDGE_YES_MIN", 0.7))
    no_max: float = field(default_factory=lambda: _env_float("GC_JUDGE_NO_MAX", 0.3))
    visible_min: float = field(default_factory=lambda: _env_float("GC_JUDGE_VISIBLE_MIN", 0.5))
    timeout_s: float = field(default_factory=lambda: _env_float("GC_JUDGE_TIMEOUT_S", 10.0))
    fake_script: Path | None = field(default_factory=lambda: _env_path("GC_JUDGE_FAKE_SCRIPT"))
    # session、關鍵幀、呼叫紀錄的資料夾；題庫的資料夾。預設同 config.Settings
    runs_dir: Path = field(default_factory=lambda: load_settings().runs_dir)
    exercises_dir: Path = field(default_factory=lambda: load_settings().exercises_dir)

    def __post_init__(self) -> None:
        if not 0.0 <= self.no_max < self.yes_min <= 1.0:
            raise GCError(
                f"門檻要 0 ≤ GC_JUDGE_NO_MAX < GC_JUDGE_YES_MIN ≤ 1，"
                f"拿到 no_max={self.no_max}、yes_min={self.yes_min}"
            )
        if not 0.0 <= self.visible_min <= 1.0:
            raise GCError(f"GC_JUDGE_VISIBLE_MIN 要在 0 到 1 之間，拿到 {self.visible_min}")
        if not self.timeout_s > 0:
            raise GCError(f"GC_JUDGE_TIMEOUT_S 要大於 0，拿到 {self.timeout_s}")


def load_judge_settings() -> JudgeSettings:
    return JudgeSettings()
