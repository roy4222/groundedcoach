"""run log：一個 job 一個 `$GC_RUNS_DIR/jobs/<job_id>.events.jsonl`，一行一則進度事件。

只增不改（保存多久由 C 區塊 D7a3 管）。事件不放影像：寫之前先檢查，帶影像的整則拒寫。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked


class EventRejected(GCError):
    """事件帶影像或不是合法的 JSON 物件，不落檔。"""


def check_event(event: Any) -> None:
    """不合格就丟 EventRejected（訊息含位置）。"""
    if not isinstance(event, dict):
        raise EventRejected(f"event must be an object, got {type(event).__name__}")
    try:
        assert_no_image(event, "$event")
        _no_data_uri(event, "$event")
    except EventRejected:
        raise
    except GCError as e:
        raise EventRejected(str(e)) from None


def _no_data_uri(obj: Any, path: str) -> None:
    # assert_no_image 擋 base64；data:image/svg+xml,<svg…> 這種沒有 base64 的也要擋。
    if isinstance(obj, str):
        if "data:image/" in obj:
            raise EventRejected(f"image data URI not allowed at {path}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _no_data_uri(k, f"{path}.<key>")
            _no_data_uri(v, f"{path}.{k}")
    elif isinstance(obj, list | tuple):
        for i, v in enumerate(obj):
            _no_data_uri(v, f"{path}[{i}]")


def _ends_mid_line(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.seek(-1, 2)
            return f.read(1) != b"\n"
    except OSError:  # 檔案不存在或是空的
        return False


class RunLog:
    def __init__(self, runs_dir: Path):
        self.dir = Path(runs_dir) / "jobs"

    def path(self, job_id: str) -> Path:
        return self.dir / f"{job_id}.events.jsonl"

    def append(self, job_id: str, event: dict) -> None:
        check_event(event)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        path = self.path(job_id)
        # 上次寫到一半當機、檔尾沒有換行：先補換行，新的一則才不會黏在半行後面一起壞掉
        prefix = "\n" if _ends_mid_line(path) else ""
        append_locked(path, prefix + line + "\n")

    def read(self, job_id: str, after: int = 0) -> list[dict]:
        p = self.path(job_id)
        if not p.is_file():
            return []
        out = []
        # errors="replace"：半行可能切在中文字中間，讀成替代字元後照樣當壞行跳過
        with open(p, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    # 寫到一半當機留下的半行：跳過，不讓整個 job 查不到、也不擋程序啟動
                    print(f"[api] run log {p.name}:{n}: unreadable line skipped", file=sys.stderr)
                    continue
                if not isinstance(ev, dict):
                    continue
                if ev.get("seq", 0) > after:
                    out.append(ev)
        return out

    def last_seq(self, job_id: str) -> int:
        events = self.read(job_id)
        return max((e.get("seq", 0) for e in events), default=0)
