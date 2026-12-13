"""資料集資料夾 → 影片清單。

檔名規則（資料集說明）：`subject_<ID>_<exercise>_<quality>_<view>.mp4`。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError

NAME_PATTERN = "subject_<ID>_<exercise>_<quality>_<view>"
_NAME_RE = re.compile(
    r"^subject_(?P<subject>\d+)_(?P<exercise>.+)_(?P<quality>good|bad)_(?P<view>[a-z0-9]+)$"
)
# 資料集說明的七個動作與三個視角
DATASET_EXERCISES = ("abs", "back", "bicep_curl", "push_up", "shoulder", "squat", "tricep")
VIEWS = ("front", "side", "diagonal")
# 我們做的動作（票 ROY-609「不做什麼」：abs、push_up、tricep 不處理）
SUPPORTED_EXERCISES = ("bicep_curl", "squat", "shoulder", "back")
VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv")
# 資料集 v3 實際出現的檔名筆誤；只在上層資料夾是正式名稱時才認（見 _parse）
EXERCISE_ALIASES = {"bicep": "bicep_curl"}


@dataclass(frozen=True)
class VideoEntry:
    subject: str
    exercise: str
    quality: str
    view: str
    rel: str  # 相對資料集根目錄，POSIX 斜線
    path: Path


@dataclass
class Manifest:
    root: Path
    entries: list[VideoEntry] = field(default_factory=list)
    rejects: list[tuple[str, str]] = field(default_factory=list)  # (rel, 原因)
    notes: list[tuple[str, str]] = field(default_factory=list)  # (rel, 收下但要記一筆的事)

    def select(self, exercises: tuple[str, ...]) -> list[VideoEntry]:
        return [e for e in self.entries if e.exercise in exercises]


def parse_exercises(arg: str) -> tuple[str, ...]:
    """`--exercises bicep_curl,squat` → ("bicep_curl", "squat")；不做的、不認得的都報錯。"""
    names = tuple(n.strip() for n in arg.split(",") if n.strip())
    valid = ", ".join(SUPPORTED_EXERCISES)
    if not names:
        raise GCError(f"--exercises 是空的；可用：{valid}")
    for n in names:
        if n in SUPPORTED_EXERCISES:
            continue
        if n in DATASET_EXERCISES:
            raise GCError(f"{n} 不處理（ROY-609 範圍外）；可用：{valid}")
        raise GCError(f"不認得的動作 {n!r}；可用：{valid}")
    return names


def _is_video(path: Path, root: Path) -> bool:
    """影片副檔名；略過隱藏檔與 macOS 打包殘留（`__MACOSX/`、`._*`）。"""
    parts = path.relative_to(root).parts
    if any(p.startswith(".") or p == "__MACOSX" for p in parts):
        return False
    return path.suffix.lower() in VIDEO_SUFFIXES


def _norm(folder: str) -> str:
    """資料夾名正規化：`Bicep Curl`、`bicep-curl` → `bicep_curl`。"""
    return re.sub(r"[\s\-]+", "_", folder.strip().lower())


def _folder_problem(folders: list[str], exercise: str, quality: str, view: str) -> str | None:
    """上層資料夾若是動作名、good／bad 或視角名，要和檔名一致。"""
    for folder in folders:
        for known, value in (
            (DATASET_EXERCISES, exercise),
            (("good", "bad"), quality),
            (VIEWS, view),
        ):
            if folder in known and folder != value:
                return f"資料夾是 {folder}、檔名是 {value}"
    return None


def _parse(path: Path, root: Path) -> tuple[VideoEntry | None, str | None]:
    """回 (影片, None)、(影片, 註記) 或 (None, 擋下的原因)。"""
    hit = _NAME_RE.match(path.stem.lower())
    if hit is None:
        return None, f"檔名不符合 {NAME_PATTERN}"
    parts = path.relative_to(root).parts
    folders = [_norm(f) for f in parts[:-1]]
    exercise, note = hit["exercise"], None
    alias = EXERCISE_ALIASES.get(exercise)
    if alias is not None and alias in folders:
        exercise, note = alias, f"檔名寫 {hit['exercise']}，依資料夾判定為 {alias}"
    if exercise not in DATASET_EXERCISES:
        return None, f"不認得的動作 {exercise!r}（資料集只有 {', '.join(DATASET_EXERCISES)}）"
    if hit["view"] not in VIEWS:
        return None, f"不認得的視角 {hit['view']!r}（只有 {', '.join(VIEWS)}）"
    problem = _folder_problem(folders, exercise, hit["quality"], hit["view"])
    if problem is not None:
        return None, problem
    entry = VideoEntry(
        subject=str(int(hit["subject"])),  # 003 與 3 是同一人
        exercise=exercise,
        quality=hit["quality"],
        view=hit["view"],
        rel=Path(*parts).as_posix(),
        path=path,
    )
    return entry, note


def scan(root: Path) -> Manifest:
    root = Path(root)
    m = Manifest(root=root)
    for path in sorted(p for p in root.rglob("*") if p.is_file() and _is_video(p, root)):
        entry, message = _parse(path, root)
        if entry is None:
            m.rejects.append((path.relative_to(root).as_posix(), message or ""))
            continue
        m.entries.append(entry)
        if message is not None:
            m.notes.append((entry.rel, message))
    return m


def summarize(entries: list[VideoEntry]) -> dict[str, Any]:
    """幾人、幾支；每個動作 × 好壞 × 視角各幾支（只列 entries 裡出現的動作）。"""
    exercises = sorted({e.exercise for e in entries})
    counts: dict[str, dict[str, dict[str, int]]] = {
        ex: {q: {v: 0 for v in VIEWS} for q in ("good", "bad")} for ex in exercises
    }
    for e in entries:
        counts[e.exercise][e.quality][e.view] += 1
    return {
        "n_videos": len(entries),
        "subjects": sorted({e.subject for e in entries}, key=int),
        "counts": counts,
    }


def counts_markdown(entries: list[VideoEntry]) -> str:
    """RESULT.md 用的統計表；最後一列是合計（人數是不重複的受試者）。"""
    s = summarize(entries)
    lines = [
        "| 動作 | 好壞 | " + " | ".join(VIEWS) + " | 小計 | 人數 |",
        "|---|---|" + "---:|" * (len(VIEWS) + 2),
    ]
    for ex, by_q in s["counts"].items():
        for q, by_view in by_q.items():
            people = {e.subject for e in entries if e.exercise == ex and e.quality == q}
            cells = [by_view[v] for v in VIEWS] + [sum(by_view.values()), len(people)]
            lines.append(f"| {ex} | {q} | " + " | ".join(map(str, cells)) + " |")
    totals = [sum(1 for e in entries if e.view == v) for v in VIEWS]
    totals += [s["n_videos"], len(s["subjects"])]
    lines.append("| 合計 |  | " + " | ".join(map(str, totals)) + " |")
    return "\n".join(lines)
