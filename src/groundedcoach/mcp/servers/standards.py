"""Standards 子 server（D4）：每個動作的規則、題目、出處總表，只有 Resource、沒有工具。

主 server 掃描 mcp/servers/ 時讀 NAMESPACE 與 server，`mount(server, namespace=NAMESPACE)`（D1a）。
這裡寫本地 URI，掛載後 FastMCP 會在 scheme 後面插入 namespace（正本：contracts/mcp/standards.json）：

    gc://rules/{exercise}      → gc://standards/rules/{exercise}
    gc://questions/{exercise}  → gc://standards/questions/{exercise}
    gc://sources/{exercise}    → gc://standards/sources/{exercise}

每次讀都重新載入並檢查（規則檔很小）；有一條不合格就回錯誤，訊息指出是哪一條。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ResourceError

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.standards.loader import load_standards
from groundedcoach.standards.models import ExerciseStandards

NAMESPACE = "standards"
MIME = "application/json"


def make_server(exercises_dir: Path | None = None) -> FastMCP:
    """建一個 standards server。exercises_dir 為 None 時，每次讀都看設定（GC_EXERCISES_DIR）。"""
    srv = FastMCP(NAMESPACE)

    def read(exercise: str, doc: Callable[[ExerciseStandards], dict[str, Any]]) -> str:
        folder = exercises_dir if exercises_dir is not None else load_settings().exercises_dir
        try:
            std = load_standards(exercise, folder)
        except GCError as e:
            raise ResourceError(str(e)) from None
        return json.dumps(doc(std), ensure_ascii=False, indent=2)

    @srv.resource(
        "gc://rules/{exercise}",
        name="rules",
        mime_type=MIME,
        description=(
            "Form rules of one exercise: rule_id, feature, op, value, value_status "
            "(source/proposed/calibrated), source {url, read_at}, applicable_views."
        ),
    )
    def rules(exercise: str) -> str:
        return read(exercise, ExerciseStandards.rules_doc)

    @srv.resource(
        "gc://questions/{exercise}",
        name="questions",
        mime_type=MIME,
        description=(
            "Judge questions of one exercise (noul/choice/score), each mapped to a rule "
            "and a source. Empty list until the exercise has questions.json."
        ),
    )
    def questions(exercise: str) -> str:
        return read(exercise, ExerciseStandards.questions_doc)

    @srv.resource(
        "gc://sources/{exercise}",
        name="sources",
        mime_type=MIME,
        description="Source table of one exercise: every cited URL, read date, and the "
        "rule_ids / question_ids that cite it.",
    )
    def sources(exercise: str) -> str:
        return read(exercise, ExerciseStandards.sources_doc)

    return srv


server = make_server()
