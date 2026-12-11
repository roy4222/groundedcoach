"""D14b 即時提示（骨架）：介面照 D14a 的插槽，行為是空的實作，先讓測試紅。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULTS_PATH = Path(__file__).with_name("cue_defaults.json")


@dataclass(frozen=True)
class CueSettings:
    max_cues_per_set: int = 3
    min_hits: int = 2
    max_lag_sec: float = 1.5


def load_cue_settings(env: Mapping[str, str] | None = None) -> CueSettings:
    env = os.environ if env is None else env
    return CueSettings()


def major_rules(exercise: str, rules_doc: dict) -> tuple[str, ...]:
    return ()


class CuePolicy:
    def __init__(self, exercise: str, rules_doc: dict, *, settings: CueSettings | None = None):
        self.exercise = exercise
        self.settings = settings or load_cue_settings()

    def on_rep(self, row: Any, *, now: float | None = None) -> list[dict]:
        return []

    def on_set_end(self) -> dict:
        return {"cues_suppressed": []}


def on_rep(row: Any, *, now: float | None = None) -> list[dict]:
    return []


def on_set_end() -> dict:
    return {"cues_suppressed": []}
