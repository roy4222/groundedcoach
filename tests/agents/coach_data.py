"""D6a（ROY-654）測試共用的資料：合約範例 session、judge 結果、規則檔、policy、休息建議。

test_claims.py、test_coach.py 用 `from tests.agents.coach_data import …` 匯入。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SESSION = ROOT / "contracts/fixtures/session/bicep_curl.json"
JUDGE_DIR = ROOT / "contracts/fixtures/judge_result"
RULES = ROOT / "src/groundedcoach/exercises/bicep_curl/rules.json"
FIX = ROOT / "tests/fixtures/coach"


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def policy(name: str) -> dict:
    """tests/fixtures/coach/policy_<name>.json：beginner、injured、advanced。"""
    return load(FIX / f"policy_{name}.json")


def rest() -> dict:
    return load(FIX / "rest_advice.json")


def contract_session() -> dict:
    return load(SESSION)


def judge_results() -> list[dict]:
    return [load(p) for p in sorted(JUDGE_DIR.glob("*.json"))]
