"""D4 載入：讀一個動作資料夾的 rules.json、questions.json，檢查通過才建物件。

資料夾：<exercises_dir>/<exercise>/rules.json（必有）、questions.json（可沒有，等內容票補）。
任何一條不合格就丟 GCError，訊息列出每個問題，路徑只寫「<動作>/<檔名>」，不帶主機目錄。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.standards.models import ExerciseStandards, Question, Rule, Source
from groundedcoach.standards.validate import (
    ID_RE,
    RULE_FIELDS,
    validate_questions,
    validate_rules,
)

RULES_FILE = "rules.json"
QUESTIONS_FILE = "questions.json"
_RULE_KNOWN = set(RULE_FIELDS)


def list_exercises(exercises_dir: Path) -> list[str]:
    """有 rules.json 的動作資料夾名稱，照字母排序。"""
    d = Path(exercises_dir)
    if not d.is_dir():
        return []
    return sorted(p.parent.name for p in d.glob(f"*/{RULES_FILE}"))


def load_standards(exercise: str, exercises_dir: Path) -> ExerciseStandards:
    """讀一個動作的規則與題目；不合格丟 GCError。"""
    folder = Path(exercises_dir) / exercise
    if (
        not (isinstance(exercise, str) and ID_RE.match(exercise))
        or not (folder / RULES_FILE).is_file()
    ):
        raise GCError(f"unknown exercise: {exercise}")
    rules_data, questions_data, problems = _read_and_check(exercise, folder)
    if problems:
        raise GCError(f"invalid standards for {exercise}: " + "; ".join(problems))
    return _build(exercise, rules_data, questions_data)


def validate_all(exercises_dir: Path) -> list[str]:
    """檢查每個動作資料夾，回傳全部問題（空＝都合格）。內容票用這個當閘門。"""
    problems: list[str] = []
    for exercise in list_exercises(exercises_dir):
        if not ID_RE.match(exercise):
            problems.append(f"{exercise}/: folder name must match {ID_RE.pattern}")
            continue
        problems += _read_and_check(exercise, Path(exercises_dir) / exercise)[2]
    return problems


def _read_and_check(exercise: str, folder: Path) -> tuple[Any, Any, list[str]]:
    rules_at = f"{exercise}/{RULES_FILE}"
    questions_at = f"{exercise}/{QUESTIONS_FILE}"
    rules_data, problems = _read_json(folder / RULES_FILE, rules_at)
    if problems:
        return None, None, problems
    problems = validate_rules(rules_data, rules_at, exercise)
    questions_path = folder / QUESTIONS_FILE
    if not questions_path.is_file():
        return rules_data, None, problems
    questions_data, read_problems = _read_json(questions_path, questions_at)
    if read_problems:
        return rules_data, None, problems + read_problems
    rule_ids = {
        fc["id"]
        for fc in (rules_data.get("form_checks") if isinstance(rules_data, dict) else None) or []
        if isinstance(fc, dict) and isinstance(fc.get("id"), str)
    }
    problems += validate_questions(questions_data, questions_at, exercise, rule_ids)
    return rules_data, questions_data, problems


def _read_json(path: Path, where: str) -> tuple[Any, list[str]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), []
    except json.JSONDecodeError as e:
        return None, [f"{where}: invalid JSON ({e.msg} at line {e.lineno})"]
    except UnicodeDecodeError:
        return None, [f"{where}: not UTF-8"]


def _build(
    exercise: str, rules_data: dict[str, Any], questions_data: dict[str, Any] | None
) -> ExerciseStandards:
    rules = tuple(
        Rule(
            rule_id=fc["id"],
            feature=fc["feature"],
            op=fc["op"],
            value=fc["value"],
            value_status=fc["value_status"],
            source=Source(url=fc["source"], read_at=fc["source_read_at"]),
            applicable_views=tuple(fc["applicable_views"]),
            required_joints=tuple(fc["required_joints"]),
            message=dict(fc["message"]),
            extra={k: v for k, v in fc.items() if k not in _RULE_KNOWN},
        )
        for fc in rules_data["form_checks"]
    )
    questions = tuple(
        Question(
            question_id=q["id"],
            type=q["type"],
            instructions=q["instructions"],
            criteria=q["criteria"],
            maps_to_rule=q["maps_to_rule"],
            source=Source(url=q["source"], read_at=q["source_read_at"]),
            applicable_views=tuple(q["applicable_views"]),
        )
        for q in (questions_data or {}).get("questions", [])
    )
    return ExerciseStandards(
        exercise=exercise,
        rules_version=rules_data["rules_version"],
        rules=rules,
        unobservable=tuple(rules_data.get("unobservable", [])),
        questions_version=questions_data["questions_version"] if questions_data else None,
        questions=questions,
    )
