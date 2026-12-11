"""run log：一個 job 一個 `$GC_RUNS_DIR/jobs/<job_id>.events.jsonl`，一行一則進度事件。

只增不改（保存多久由 C 區塊 D7a3 管）。事件不放影像：寫之前先檢查，帶影像的整則拒寫。
"""

from __future__ import annotations

import json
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


class RunLog:
    def __init__(self, runs_dir: Path):
        self.dir = Path(runs_dir) / "jobs"

    def path(self, job_id: str) -> Path:
        return self.dir / f"{job_id}.events.jsonl"

    def append(self, job_id: str, event: dict) -> None:
        check_event(event)
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        append_locked(self.path(job_id), line + "\n")

    def read(self, job_id: str, after: int = 0) -> list[dict]:
        p = self.path(job_id)
        if not p.is_file():
            return []
        out = []
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                ev = json.loads(line)
                if ev.get("seq", 0) > after:
                    out.append(ev)
        return out

    def last_seq(self, job_id: str) -> int:
        events = self.read(job_id)
        return max((e.get("seq", 0) for e in events), default=0)
