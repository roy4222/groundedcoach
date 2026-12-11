"""動作目錄（D5c）：每個動作資料夾的 `catalog.json`，給首頁、動作說明頁、休息倒數用。

一個動作一份，內容就是合約 C1c 的 catalog 一筆（名稱、狀態、鏡頭提示、要領、常見錯誤、
各程度休息秒數），不多塞鍵。`id` 可以省略（用資料夾名）；有寫就要和資料夾名一樣。

    load(exercise_id, exercises_dir=None) -> dict | None
        沒有 catalog.json 回 None。檔案壞了丟 GCError，訊息只帶 `<id>/catalog.json`，不帶主機路徑。
    entries(exercises_dir=None) -> list[dict]
        D2c 的 list_exercises()（有 rules.json 的資料夾）每個一筆；沒有 catalog.json 的
        標成 coming_soon，名稱用動作 id，其他鍵照合約填 null 或空陣列。

`exercises_dir` 沒給時用 `GC_EXERCISES_DIR`（預設是這個資料夾），和 D2c 一樣。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.exercises import list_exercises

CATALOG_FILE = "catalog.json"
_ID_RE = re.compile(r"[A-Za-z0-9_-]+")  # 單一資料夾名，同 D2c 的 load_plugin


def _dir(exercises_dir: Path | None) -> Path:
    return Path(exercises_dir) if exercises_dir is not None else load_settings().exercises_dir


def load(exercise_id: str, exercises_dir: Path | None = None) -> dict[str, Any] | None:
    if not isinstance(exercise_id, str) or not _ID_RE.fullmatch(exercise_id):
        raise GCError(f"invalid exercise id {exercise_id!r}: use letters, digits, _ and -")
    rel = f"{exercise_id}/{CATALOG_FILE}"
    try:
        text = (_dir(exercises_dir) / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        raise GCError(f"{rel}: cannot read ({type(e).__name__})") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise GCError(f"{rel}: invalid JSON at line {e.lineno}: {e.msg}") from None
    if not isinstance(data, dict):
        raise GCError(f"{rel}: must be a JSON object, got {type(data).__name__}")
    if data.setdefault("id", exercise_id) != exercise_id:
        raise GCError(f"{rel}: id {data['id']!r} does not match the folder name")
    return data


def coming_soon(exercise_id: str) -> dict[str, Any]:
    return {
        "id": exercise_id,
        "name": {"en": exercise_id, "zh": exercise_id},
        "status": "coming_soon",
        "camera": None,
        "cues": [],
        "common_errors": [],
        "rest_sec_by_level": None,
        "motion_id": None,
    }


def entries(exercises_dir: Path | None = None) -> list[dict[str, Any]]:
    folder = _dir(exercises_dir)
    return [load(i, folder) or coming_soon(i) for i in list_exercises(folder)]
