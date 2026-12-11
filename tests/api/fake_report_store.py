"""ROY-675（D5a）合併前的假存檔層：照它票面的介面，寫在 $GC_DATA_DIR/users/<user_id>/reports/。

會落檔（重啟測試要用），不是記憶體裡的 dict。只在真的存檔層不存在時才裝：
- 真的 groundedcoach.store.sessions 在 → 什麼都不裝，測試直接打真的；
- 只有 groundedcoach.store 套件、還沒有 sessions → 只補 sessions，不蓋掉整個套件。
ROY-675 合併後刪掉這個檔。
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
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


def _on_disk(name: str) -> bool:
    """name 是磁碟上真的模組或套件（不是這裡的替身、也不是 sys.modules 裡的 None）。"""
    try:
        spec = importlib.util.find_spec(name)
    except (ModuleNotFoundError, ValueError):  # 上層套件不存在
        return False
    if spec is None or getattr(sys.modules.get(name), "FAKE", False):
        return False
    return bool(spec.origin or spec.submodule_search_locations)


def real_store_exists() -> bool:
    return _on_disk(MODULE)


def is_active() -> bool:
    """現在用的是不是替身（真的存檔層在時是 False）。"""
    return getattr(sys.modules.get(MODULE), "FAKE", False)


def modules() -> dict[str, types.ModuleType]:
    """要放進 sys.modules 的替身；真的存檔層在時回 {}。"""
    if real_store_exists():
        return {}
    out: dict[str, types.ModuleType] = {}
    if not _on_disk("groundedcoach.store"):
        pkg = types.ModuleType("groundedcoach.store")
        pkg.__path__ = []
        pkg.__spec__ = importlib.machinery.ModuleSpec("groundedcoach.store", None, is_package=True)
        pkg.FAKE = True
        out["groundedcoach.store"] = pkg
    mod = types.ModuleType(MODULE)
    mod.__spec__ = importlib.machinery.ModuleSpec(MODULE, None)
    mod.save_report = save_report
    mod.get_report = get_report
    mod.FAKE = True
    out[MODULE] = mod
    return out


def install() -> None:
    """子程序用：在 import groundedcoach.api 之前呼叫；真的存檔層在時什麼都不做。"""
    sys.modules.update(modules())
