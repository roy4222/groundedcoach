"""Verification Log CSV（runs/verification_log.csv；欄位＝VLOG_FIELDS，docs/spec.md §6.6 §11）。"""

from __future__ import annotations

import csv
import fcntl
import io
import os
import time
from pathlib import Path

from groundedcoach.errors import GCError
from groundedcoach.schema import VLOG_FIELDS


def _csv_line(values) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(values)
    return buf.getvalue()


def append_row(csv_path: Path, row: dict, timeout: float = 5.0) -> None:
    """接一列。缺欄 ⇒ GCError 列出缺哪些、檔案不動。檔不存在（或空）先寫 header。

    「要不要寫 header」在拿到檔案鎖（flock）之後才判斷：多個程序同時寫一個新檔，
    header 只會有一列（D6b3 把期中放在鎖外的判斷移進鎖內）。
    """
    missing = [k for k in VLOG_FIELDS if k not in row]
    if missing:
        raise GCError(f"verification log row missing fields: {', '.join(missing)}")
    csv_path = Path(csv_path)
    text = _csv_line(["" if row[k] is None else row[k] for k in VLOG_FIELDS])
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout
    with open(csv_path, "a", encoding="utf-8") as f:
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise GCError(
                        f"lock timeout on {csv_path}（另一個程序持有超過 {timeout}s）"
                    ) from None
                time.sleep(0.05)
        try:
            if os.fstat(f.fileno()).st_size == 0:
                text = _csv_line(VLOG_FIELDS) + text
            f.write(text)
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def read_rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
