"""session JSON：組裝、無影像守門、讀寫（spec §5、§10）。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import numpy as np

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.schema import (
    SESSION_FIELDS,
    SESSION_MODEL_FIELDS,
    SESSION_PERF_FIELDS,
    SESSION_SOURCE_FIELDS,
    SESSION_SUMMARY_FIELDS,
    RepRow,
)

MAX_STR_LEN = 2000
IMAGE_PREFIXES = ("/9j/", "iVBOR")  # JPEG／PNG 的 base64 開頭


def _ordered(d: Mapping | None, keys: tuple[str, ...]) -> dict:
    d = d or {}
    return {k: d.get(k) for k in keys}


def _is_absolute(p: str) -> bool:
    return PurePosixPath(p).is_absolute() or PureWindowsPath(p).is_absolute() or p.startswith("~")


def build_session(
    *,
    session_id: str,
    source: Mapping,
    exercise: str,
    model: Mapping,
    rules: ExerciseRules,
    counter_mode: str,
    rows: list[RepRow | dict],
    poses_meta: Mapping | None,
    perf: Mapping | None,
) -> dict:
    """key 順序＝SESSION_FIELDS。

    poses_meta：`duration_sec`、`dominant_view`、`mean_keypoint_conf`（缺的填 0.0／"unknown"／None）。
    source.path_or_url 只收相對路徑或 URL；絕對路徑 ⇒ GCError（會洩漏主機目錄）。
    """
    src = _ordered(source, SESSION_SOURCE_FIELDS)
    pou = src.get("path_or_url")
    if isinstance(pou, str) and "://" not in pou and _is_absolute(pou):
        raise GCError(f"source.path_or_url must be relative or a URL, got absolute path: {pou}")
    reps = [r.to_dict() if isinstance(r, RepRow) else dict(r) for r in rows]
    meta = poses_meta or {}
    summary = {
        "reps_counted": sum(1 for r in reps if r["counted"]),
        "reps_rejected": sum(1 for r in reps if not r["counted"]),
        "duration_sec": float(meta.get("duration_sec", 0.0)),
        "dominant_view": meta.get("dominant_view") or "unknown",
        "mean_keypoint_conf": meta.get("mean_keypoint_conf"),
    }
    session = {
        "session_id": session_id,
        "source": src,
        "exercise": exercise,
        "model": _ordered(model, SESSION_MODEL_FIELDS),
        "rules_version": rules.rules_version,
        "counter_mode": counter_mode,
        "summary": _ordered(summary, SESSION_SUMMARY_FIELDS),
        "reps": reps,
        "unobservable": list(rules.unobservable),
        "perf": _ordered(perf, SESSION_PERF_FIELDS),
    }
    assert tuple(session) == SESSION_FIELDS
    return session


def assert_no_image(obj: Any, _path: str = "$") -> None:
    """遞迴檢查：影像、base64、bytes、ndarray、過長字串 ⇒ GCError（訊息含位置）。"""
    if isinstance(obj, np.ndarray | bytes | bytearray | memoryview):
        raise GCError(f"image-like data not allowed at {_path}: {type(obj).__name__}")
    if isinstance(obj, str):
        if len(obj) > MAX_STR_LEN:
            raise GCError(f"string too long at {_path} ({len(obj)} > {MAX_STR_LEN}); image data?")
        if "base64," in obj or obj.startswith(IMAGE_PREFIXES):
            raise GCError(f"base64 image data not allowed at {_path}")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            assert_no_image(k, f"{_path}.<key>")
            assert_no_image(v, f"{_path}.{k}")
        return
    if isinstance(obj, list | tuple | set | frozenset):
        for i, v in enumerate(obj):
            assert_no_image(v, f"{_path}[{i}]")


def write_session(session: dict, runs_dir: Path) -> Path:
    """先 assert_no_image，再寫 <runs_dir>/sessions/<session_id>.json；回路徑。"""
    assert_no_image(session)
    sid = str(session.get("session_id", ""))
    if not sid or "/" in sid or "\\" in sid or sid.startswith("."):
        raise GCError(f"invalid session_id for a file name: {sid!r}")
    out_dir = Path(runs_dir) / "sessions"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{sid}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def read_session(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise GCError(f"session not found: {path} (set GC_RUNS_DIR or pass a path)")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"invalid session file {path}: {e}") from e
