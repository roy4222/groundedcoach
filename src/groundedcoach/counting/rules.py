"""動作規則檔 exercises/<name>/rules.json 讀取與欄位檢查（spec §5）。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard

from groundedcoach.errors import GCError
from groundedcoach.schema import (
    COUNTER_FIELDS,
    EXERCISE_FILE_FIELDS,
    FORM_CHECK_FIELDS,
    VALUE_STATUS,
)

COUNTER_MODES = ("hysteresis", "single_threshold")
# down_then_up：角度先變小再變大（彎舉、深蹲）；up_then_down：先變大再變小（肩推、側平舉）
DIRECTIONS = ("down_then_up", "up_then_down")
# 計次取哪一側（counting.features.counter_feature）；"deepest" 另讀 side_conf_margin（選填，≥ 0）
SIDE_POLICIES = ("min", "best", "deepest", "left", "right")
# 依使用者程度給不同門檻：不做（門檻不因使用者而變），規則檔出現就擋
LEVEL_KEYS = ("value_by_level", "for_level")


@dataclass
class ExerciseRules:
    exercise: str
    rules_version: str
    counter: dict[str, Any]
    form_checks: list[dict[str, Any]] = field(default_factory=list)
    unobservable: list[str] = field(default_factory=list)
    # 選填：unobservable 代號 → 關鍵字（Verifier C2 用，優先於 c2_unobservable.py 的全域表）
    unobservable_keywords: dict[str, list[str]] = field(default_factory=dict)


def _missing(d: dict, keys: tuple[str, ...]) -> list[str]:
    return [k for k in keys if k not in d]


def _is_num(x: Any) -> TypeGuard[float]:
    return isinstance(x, int | float) and not isinstance(x, bool)


def _level_paths(obj: Any, path: str = "") -> list[str]:
    """obj 裡所有 LEVEL_KEYS 的位置（例 "form_checks[0].value_by_level"）。"""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if k in LEVEL_KEYS:
                found.append(p)
            found += _level_paths(v, p)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += _level_paths(v, f"{path}[{i}]")
    return found


def _keyword_problems(data: dict, where: str) -> list[str]:
    """選填 unobservable_keywords：{代號: [關鍵字, …]}。代號要在 unobservable 裡（不然永遠用不到，
    多半是打錯字）；關鍵字是非空字串（空清單＝這個動作不擋，同全域表的 knee_valgus_from_side）。"""
    kws = data["unobservable_keywords"]
    if not isinstance(kws, dict):
        return [f"{where}: unobservable_keywords must be an object (code -> list of keywords)"]
    codes = data.get("unobservable") if isinstance(data.get("unobservable"), list) else []
    problems = []
    for code, words in kws.items():
        if code not in codes:
            problems.append(f"{where}: unobservable_keywords.{code} is not in unobservable")
        if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
            problems.append(
                f"{where}: unobservable_keywords.{code} must be a list of non-empty strings"
            )
    return problems


def validate_exercise(data: Any, where: str) -> list[str]:
    """回傳問題清單（空＝合法）。多的 key 不擋；LEVEL_KEYS 例外（門檻不因使用者而變）。"""
    if not isinstance(data, dict):
        return [f"{where}: top level must be an object"]
    problems = [f"{where}: missing {k}" for k in _missing(data, EXERCISE_FILE_FIELDS)]
    problems += [
        f"{where}: {p} not allowed: thresholds are the same for every user (no per-level values)"
        for p in _level_paths(data)
    ]
    counter = data.get("counter")
    if isinstance(counter, dict):
        problems += [f"{where}: counter missing {k}" for k in _missing(counter, COUNTER_FIELDS)]
        if "mode" in counter and counter["mode"] not in COUNTER_MODES:
            problems.append(f"{where}: counter.mode {counter['mode']!r} not in {COUNTER_MODES}")
        if "direction" in counter and counter["direction"] not in DIRECTIONS:
            problems.append(
                f"{where}: counter.direction {counter['direction']!r} not in {DIRECTIONS}"
            )
        if "side_policy" in counter and counter["side_policy"] not in SIDE_POLICIES:
            problems.append(
                f"{where}: counter.side_policy {counter['side_policy']!r} not in {SIDE_POLICIES}"
            )
        margin = counter.get("side_conf_margin")
        if "side_conf_margin" in counter and not (_is_num(margin) and margin >= 0):
            problems.append(f"{where}: counter.side_conf_margin must be a number >= 0")
        enter, exit_ = counter.get("enter_threshold"), counter.get("exit_threshold")
        if (
            counter.get("direction") == "up_then_down"
            and _is_num(enter)
            and _is_num(exit_)
            and enter < exit_
        ):
            problems.append(
                f"{where}: counter.direction up_then_down needs enter_threshold >= exit_threshold"
                f" (got {enter} < {exit_}; enter is the top of the rep, exit the start)"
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
    if "unobservable_keywords" in data:
        problems += _keyword_problems(data, where)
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
        unobservable_keywords={
            code: list(words) for code, words in data.get("unobservable_keywords", {}).items()
        },
    )


def list_exercises(exercises_dir: Path) -> list[str]:
    d = Path(exercises_dir)
    if not d.is_dir():
        return []
    return sorted(p.parent.name for p in d.glob("*/rules.json"))
