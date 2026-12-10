"""Verification Log CSV（runs/verification_log.csv；欄位＝VLOG_FIELDS，docs/spec.md §6.6 §11）。"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked
from groundedcoach.schema import VLOG_FIELDS


def _csv_line(values) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(values)
    return buf.getvalue()


def append_row(csv_path: Path, row: dict) -> None:
    """接一列。缺欄 ⇒ GCError 列出缺哪些、檔案不動。檔不存在（或空）先寫 header。

    header 判斷在鎖外：多程序同時寫一個新檔時，請先由一個程序建檔。
    """
    missing = [k for k in VLOG_FIELDS if k not in row]
    if missing:
        raise GCError(f"verification log row missing fields: {', '.join(missing)}")
    csv_path = Path(csv_path)
    text = _csv_line(["" if row[k] is None else row[k] for k in VLOG_FIELDS])
    if not csv_path.exists() or csv_path.stat().st_size == 0:
        text = _csv_line(VLOG_FIELDS) + text
    append_locked(csv_path, text)


def read_rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
