"""tests/ingest_retention 的小工具：排一份像真的 runs 目錄、改檔案時間、拍檔案清單。"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

HOUR = 3600.0

# 一份工作會留下的檔（路徑照 D1e、D2a3、D7a2 的約定）。前兩類會被清，其他都要留著。
UPLOADS = ("uploads/{job}/source.mov", "uploads/{job}/normalized.mp4")
KEYFRAMES = (
    "keyframes/{session}/rep1_bottom.jpg",
    "keyframes/{session}/rep1_mid.jpg",
    "keyframes/{session}/rep1_top.jpg",
)
KEEP = (
    "jobs/{job}.json",
    "jobs/{job}.events.jsonl",
    "reports/{session}.json",
    "sessions/{session}.json",
)


def write(path: Path, text: str, *, age_s: float = 0.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    set_age(path, age_s)
    return path


def set_age(path: Path, age_s: float) -> None:
    """把檔的修改時間改成 age_s 秒以前（驗收第 4 步：用改檔案時間的方式做）。"""
    t = time.time() - age_s
    os.utime(path, (t, t), follow_symlinks=False)


def add_job(root: Path, job: str, session: str, *, age_s: float) -> dict[str, list[str]]:
    """在 root 底下放一份工作的全部檔，回 {"cleanable": [...], "kept": [...]}（相對路徑）。"""
    out: dict[str, list[str]] = {"cleanable": [], "kept": []}
    for group, templates in (("cleanable", UPLOADS + KEYFRAMES), ("kept", KEEP)):
        for tpl in templates:
            rel = tpl.format(job=job, session=session)
            write(root / rel, f"{rel}\n", age_s=age_s)
            out[group].append(rel)
    return out


def snapshot(root: Path) -> dict[str, str]:
    """root 底下每個檔（不跟隨符號連結）→ sha256；等同 `find <root> -type f | sort` 再加內容雜湊。"""
    out: dict[str, str] = {}
    for dirpath, _dirs, files in os.walk(root, followlinks=False):
        for name in files:
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return dict(sorted(out.items()))
