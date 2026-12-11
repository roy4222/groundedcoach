"""ROY-675（D5a）合併前的假存檔層：照它票面的介面，寫在 $GC_DATA_DIR/users/<user_id>/reports/。

會落檔（重啟測試要用），不是記憶體裡的 dict。ROY-675 合併後刪掉這個檔，
tests/api/conftest.py 改用真的 groundedcoach.store.sessions。
"""

from __future__ import annotations

import importlib.machinery
import json
import os
import sys
import types
from pathlib import Path

MODULE = "groundedcoach.store.sessions"
calls: list[tuple[str, str]] = []  # (user_id, session_id)


def _users() -> Path:
    return Path(os.environ["GC_DATA_DIR"]) / "users"


def save_report(user_id: str, session_id: str, report: dict) -> None:
    calls.append((user_id, session_id))
    path = _users() / user_id / "reports" / f"{session_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def get_report(session_id: str) -> dict | None:
    hits = sorted(_users().glob(f"*/reports/{session_id}.json"))
    return json.loads(hits[0].read_text(encoding="utf-8")) if hits else None


def modules() -> dict[str, types.ModuleType]:
    pkg = types.ModuleType("groundedcoach.store")
    pkg.__path__ = []
    pkg.__spec__ = importlib.machinery.ModuleSpec("groundedcoach.store", None, is_package=True)
    mod = types.ModuleType(MODULE)
    mod.__spec__ = importlib.machinery.ModuleSpec(MODULE, None)
    mod.save_report = save_report
    mod.get_report = get_report
    return {"groundedcoach.store": pkg, MODULE: mod}


def install() -> None:
    """子程序用：在 import groundedcoach.api 之前呼叫。"""
    sys.modules.update(modules())
