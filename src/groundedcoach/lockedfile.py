"""跨程序 append：鎖檔案本身（flock），一次一把鎖，逾時就報錯不搶（docs/spec.md §11）。"""

from __future__ import annotations

import fcntl
import time
from pathlib import Path

from groundedcoach.errors import GCError


def append_locked(path: Path, text: str, timeout: float = 5.0) -> None:
    """把 text 原樣接到 path 末端。path 不存在會建（含上層目錄）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with open(path, "a", encoding="utf-8") as f:
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise GCError(
                        f"lock timeout on {path}（另一個程序持有超過 {timeout}s）"
                    ) from None
                time.sleep(0.05)
        try:
            f.write(text)
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
