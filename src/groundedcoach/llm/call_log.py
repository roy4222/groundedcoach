"""LLM 呼叫紀錄 runs/llm_calls.jsonl：一次呼叫一列，key 順序＝LLM_CALL_FIELDS（docs/spec.md §5）。

守門（§10）：任何欄位含 api key 或 `data:image` 就拒寫（GCError），寫入用 flock（§11）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked
from groundedcoach.schema import LLM_CALL_FIELDS


class CallLogger:
    def __init__(self, path: Path | None = None, settings: Settings | None = None):
        if path is None:
            path = (settings.runs_dir if settings else Path("runs")) / "llm_calls.jsonl"
        self.path = Path(path)
        self.settings = settings

    def append(self, row: dict[str, Any]) -> None:
        extra = set(row) - set(LLM_CALL_FIELDS)
        if extra:
            raise GCError(f"llm call log: unknown fields {sorted(extra)}")
        ordered = {k: row.get(k) for k in LLM_CALL_FIELDS}
        line = json.dumps(ordered, ensure_ascii=False)
        key = self.settings.api_key if self.settings else None
        if key and key in line:
            # 訊息不能帶 key 本身
            raise GCError("llm call log: refusing to write a row that contains the API key")
        if "data:image" in line:
            raise GCError("llm call log: refusing to write image data (data:image)")
        append_locked(self.path, line + "\n")

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
