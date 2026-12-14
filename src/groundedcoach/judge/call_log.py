"""Form Judge 呼叫紀錄 <runs_dir>/judge_calls.jsonl：一次 judge_ask_rep 一列。

欄位（順序固定）見 CALL_FIELDS：時間、provider、模型、哪一下、題號、關鍵幀代號、耗時、費用、結果。
只寫關鍵幀的代號，不寫路徑和影像；任何字串像影像資料，或含 OPENROUTER_API_KEY 的值，就拒寫（GCError）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.lockedfile import append_locked

FILENAME = "judge_calls.jsonl"
CALL_FIELDS = (
    "ts",
    "provider",
    "model",
    "upstream",
    "session_id",
    "exercise",
    "rep",
    "question_ids",
    "keyframe_ids",
    "latency_ms",
    "cost_usd",
    # ok／not_visible／timeout／provider_error／bad_response／view_not_supported（題目都不適用這一下的
    # 角度，沒呼叫模型）／no_questions（動作沒有題庫，沒呼叫模型；judge/service.py）
    "outcome",
    "error_type",  # 例外的類別名；沒出錯是 None。不寫例外訊息（可能帶金鑰或網址）
    "results",  # 每題 {question_id, choice, probabilities, raw_confidence, verdict, judgeable}
)
MAX_STR = 2000


def log_path(runs_dir: Path) -> Path:
    return Path(runs_dir) / FILENAME


def _check_no_image(obj: Any, where: str = "$") -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            _check_no_image(v, f"{where}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _check_no_image(v, f"{where}[{i}]")
    elif isinstance(obj, (bytes, bytearray)):
        raise GCError(f"judge call log: {where} 是 bytes（疑似影像），拒寫")
    elif isinstance(obj, str) and (
        len(obj) > MAX_STR or "base64," in obj or obj.startswith(("/9j/", "iVBOR"))
    ):
        raise GCError(f"judge call log: {where} 疑似影像資料，拒寫")


def append(runs_dir: Path, row: dict[str, Any]) -> None:
    missing = [k for k in CALL_FIELDS if k not in row]
    extra = sorted(set(row) - set(CALL_FIELDS))
    if missing or extra:
        raise GCError(f"judge call log: 缺欄位 {missing}、多欄位 {extra}")
    ordered = {k: row[k] for k in CALL_FIELDS}
    _check_no_image(ordered)
    line = json.dumps(ordered, ensure_ascii=False)
    key = load_settings().api_key
    if key and key in line:
        raise GCError("judge call log: 這一列含金鑰，拒寫")  # 訊息不帶金鑰本身
    try:
        append_locked(log_path(runs_dir), line + "\n")
    except OSError as e:
        raise GCError(f"judge call log: 寫不進去（{type(e).__name__}）") from None


def read_all(runs_dir: Path) -> list[dict[str, Any]]:
    path = log_path(runs_dir)
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]
