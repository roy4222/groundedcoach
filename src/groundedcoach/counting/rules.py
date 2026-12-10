"""動作規則檔 exercises/<name>/rules.json 讀取與欄位檢查（spec §5）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.schema import (
    COUNTER_FIELDS,
    EXERCISE_FILE_FIELDS,
    FORM_CHECK_FIELDS,
    VALUE_STATUS,
)

COUNTER_MODES = ("hysteresis", "single_threshold")
DIRECTIONS = ("down_then_up",)


@dataclass
class ExerciseRules:
    exercise: str
    rules_version: str
    counter: dict[str, Any]
    form_checks: list[dict[str, Any]] = field(default_factory=list)
    unobservable: list[str] = field(default_factory=list)


def _missing(d: dict, keys: tuple[str, ...]) -> list[str]:
    return [k for k in keys if k not in d]


def validate_exercise(data: Any, where: str) -> list[str]:
    """回傳問題清單（空＝合法）。多的 key 不擋。"""
    if not isinstance(data, dict):
        return [f"{where}: top level must be an object"]
    problems = [f"{where}: missing {k}" for k in _missing(data, EXERCISE_FILE_FIELDS)]
    counter = data.get("counter")
    if isinstance(counter, dict):
        problems += [f"{where}: counter missing {k}" for k in _missing(counter, COUNTER_FIELDS)]
        if "mode" in counter and counter["mode"] not in COUNTER_MODES:
            problems.append(f"{where}: counter.mode {counter['mode']!r} not in {COUNTER_MODES}")
        if "direction" in counter and counter["direction"] not in DIRECTIONS:
            problems.append(
                f"{where}: counter.direction {counter['direction']!r} not in {DIRECTIONS}"
            )
    elif "counter" in data:
        problems.append(f"{where}: counter must be an object")
    checks = data.get("form_checks", [])
    if not isinstance(checks, list):
        problems.append(f"{where}: form_checks must be a list")
        checks = []
    for i, fc in enumerate(checks):
        tag = f"{where}: form_checks[{i}]({fc.get('id', '?') if isinstance(fc, dict) else '?'})"
        if not isinstance(fc, dict):
            problems.append(f"{tag} must be an object")
            continue
        problems += [f"{tag} missing {k}" for k in _missing(fc, FORM_CHECK_FIELDS)]
        if "value_status" in fc and fc["value_status"] not in VALUE_STATUS:
            problems.append(f"{tag} value_status {fc['value_status']!r} not in {VALUE_STATUS}")
        if "source" in fc and not str(fc["source"]).startswith("http"):
            problems.append(f"{tag} source must be an http(s) URL")
        msg = fc.get("message")
        if "message" in fc and not (isinstance(msg, dict) and "zh" in msg and "en" in msg):
            problems.append(f"{tag} message must have zh and en")
    return problems


def exercise_rules_path(name: str, exercises_dir: Path) -> Path:
    """一個動作一個資料夾：<exercises_dir>/<name>/rules.json。"""
    return Path(exercises_dir) / name / "rules.json"


def load_exercise(name: str, exercises_dir: Path) -> ExerciseRules:
    path = exercise_rules_path(name, exercises_dir)
    if not path.is_file():
        raise GCError(f"unknown exercise: {name} (looked in {path}; set GC_EXERCISES_DIR)")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"invalid exercise file {path}: {e}") from e
    problems = validate_exercise(data, str(path))
    if problems:
        raise GCError("invalid exercise file: " + "; ".join(problems))
    return ExerciseRules(
        exercise=data["exercise"],
        rules_version=str(data["rules_version"]),
        counter=dict(data["counter"]),
        form_checks=list(data["form_checks"]),
        unobservable=list(data["unobservable"]),
    )


def list_exercises(exercises_dir: Path) -> list[str]:
    d = Path(exercises_dir)
    if not d.is_dir():
        return []
    return sorted(p.parent.name for p in d.glob("*/rules.json"))
