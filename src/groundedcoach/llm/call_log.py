"""LLM 呼叫紀錄 runs/llm_calls.jsonl：一次呼叫一列，key 順序＝LLM_CALL_FIELDS（docs/spec.md §5）。

守門（§10）：任何欄位含 api key 或 `data:image` 就拒寫（GCError），寫入用 flock（§11）。
X16 起欄位只增不改；舊檔讀回時，缺的新欄補 None。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked
from groundedcoach.schema import LLM_CALL_FIELDS


def refuse_secrets_and_images(text: str, secrets: Iterable[str | None], what: str) -> None:
    """text 含任一把金鑰或 `data:image` 就丟 GCError；訊息不帶金鑰本身。

    呼叫紀錄與 experiments 的 raw 檔寫入前都走這一道。
    """
    for key in secrets:
        if key and key in text:
            raise GCError(f"{what}: refusing to write a row that contains the API key")
    if "data:image" in text:
        raise GCError(f"{what}: refusing to write image data (data:image)")


class CallLogger:
    def __init__(self, path: Path | None = None, settings: Settings | None = None):
        if path is None:
            path = (settings.runs_dir if settings else Path("runs")) / "llm_calls.jsonl"
        self.path = Path(path)
        self.settings = settings
        self._extra_secrets: set[str] = set()

    def add_secret(self, secret: str | None) -> None:
        """用途改用別的金鑰變數時，client 把那把金鑰也登記進守門。"""
        if secret:
            self._extra_secrets.add(secret)

    def _secrets(self) -> list[str | None]:
        return [self.settings.api_key if self.settings else None, *self._extra_secrets]

    def append(self, row: dict[str, Any]) -> None:
        extra = set(row) - set(LLM_CALL_FIELDS)
        if extra:
            raise GCError(f"llm call log: unknown fields {sorted(extra)}")
        ordered = {k: row.get(k) for k in LLM_CALL_FIELDS}
        line = json.dumps(ordered, ensure_ascii=False)
        refuse_secrets_and_images(line, self._secrets(), "llm call log")
        append_locked(self.path, line + "\n")

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        # 期中的列只有前 14 欄：新欄補 None，順序照 LLM_CALL_FIELDS
        return [{**dict.fromkeys(LLM_CALL_FIELDS), **row} for row in rows]
