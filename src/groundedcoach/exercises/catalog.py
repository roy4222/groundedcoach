"""動作目錄（D5c）：每個動作資料夾的 `catalog.json`，給首頁、動作說明頁、休息倒數用。

一個動作一份，內容就是合約 C1c 的 catalog 一筆（名稱、狀態、鏡頭提示、要領、常見錯誤、
各程度休息秒數），不多塞鍵。`id` 可以省略（用資料夾名）；有寫就要和資料夾名一樣。

    load(exercise_id, exercises_dir=None) -> dict | None
        沒有 catalog.json 回 None。檔案壞了丟 GCError，訊息只帶 `<id>/catalog.json`，不帶主機路徑。
    entries(exercises_dir=None, contracts_dir=None) -> list[dict]
        D2c 的 list_exercises()（有 rules.json 的資料夾）每個一筆；沒有 catalog.json 的
        標成 coming_soon，名稱用動作 id，其他鍵照合約填 null 或空陣列。
        每一筆都用合約 C1c 的 catalog schema 驗；不合約丟 GCError，訊息指出是哪個動作、
        哪個欄位（前端整包用 Zod 驗，一筆不合約首頁就整個沒有動作，所以後端先擋下來）。

`exercises_dir` 沒給時用 `GC_EXERCISES_DIR`（預設是這個資料夾），和 D2c 一樣。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from groundedcoach import contracts
from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.exercises import list_exercises

CATALOG_FILE = "catalog.json"
SCHEMA = "catalog"  # 合約 C1c：{"exercises": [一筆, ...]}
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


def check(entry: dict[str, Any], label: str, contracts_dir: Path | None = None) -> None:
    """一筆目錄不合約 ⇒ GCError（`<label>: <JSON 路徑>: <原因>`）。合約匯出檔找不到時是
    contracts.SchemaNotFound（訊息帶主機路徑，呼叫端不要原樣回給 client）。"""
    problems = contracts.validate(SCHEMA, {"exercises": [entry]}, contracts_dir=contracts_dir)
    if problems:
        where = problems[0].replace("$.exercises[0]", "$", 1)
        raise GCError(f"{label}: does not match the catalog contract: {where}")


def entries(
    exercises_dir: Path | None = None, contracts_dir: Path | None = None
) -> list[dict[str, Any]]:
    folder = _dir(exercises_dir)
    out = []
    for exercise_id in list_exercises(folder):
        entry = load(exercise_id, folder)
        if entry is None:
            entry, label = coming_soon(exercise_id), f"exercise folder {exercise_id!r}"
        else:
            label = f"{exercise_id}/{CATALOG_FILE}"
        check(entry, label, contracts_dir)
        out.append(entry)
    return out
