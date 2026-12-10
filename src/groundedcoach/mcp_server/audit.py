"""MCP 稽核：每次 tool／resource 呼叫一列到 runs/mcp_audit.jsonl（AC-29）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked

AUDIT_FIELDS = ("ts", "kind", "name", "args", "ok", "ms")
WRITE_PREFIXES = ("write_", "delete_", "set_")


def audit_path() -> Path:
    return load_settings().runs_dir / "mcp_audit.jsonl"


def append(row: dict) -> None:
    missing = [k for k in AUDIT_FIELDS if k not in row]
    if missing:
        raise GCError(f"audit row 缺欄位: {missing}")
    line = json.dumps({k: row[k] for k in AUDIT_FIELDS}, ensure_ascii=False, default=str)
    append_locked(audit_path(), line + "\n")


def assert_readonly_toolnames(names) -> None:
    bad = [n for n in names if n.startswith(WRITE_PREFIXES)]
    if bad:
        raise GCError(f"MCP 工具必須唯讀，禁止名稱: {bad}")


def audited(kind: str, name: str, args: dict):
    """Context manager 用的記錄器；見 server.py。"""
    return _Audit(kind, name, args)


class _Audit:
    def __init__(self, kind: str, name: str, args: dict):
        self.kind, self.name, self.args = kind, name, args

    def __enter__(self):
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb):
        append(
            {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                "kind": self.kind,
                "name": self.name,
                "args": self.args,
                "ok": exc_type is None,
                "ms": round((time.perf_counter() - self._t0) * 1000, 2),
            }
        )
        return False
