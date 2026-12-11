"""姿勢後端自己的校正值（ROY-714）：目前只有 conf_min（關節可信門檻）。

conf_min 是姿勢模型的性質，所有動作共用，所以不放動作的 calibration.json（PM 12/11 同意，
ROY-714 留言 21645c53 的回覆）。ROY-684 之後分析用後端的 `conf_min`（規則檔的 counter.conf_min
只在後端沒給時才用），各後端在建構時用 `backend_conf_min(self.name, 預設值)` 取值。
注意：ROY-684 合併前，pipeline.py 還用規則檔的值，這份檔只影響 MoveNet 的人物追蹤。

檔案 vision/backends/calibration.json::

    {
      "conf_min": {
        "by_backend": {
          "mediapipe_full":  {"value": 0.3, "value_status": "proposed", "evidence": "…"},
          "mediapipe_heavy": {"value": 0.3, "value_status": "proposed", "evidence": "…"}
        }
      }
    }

- 鍵和動作的 by_backend 一樣找：先找和後端 name（例 mediapipe_heavy）完全相同的，再找
  「鍵_」開頭最長的。沒列的模型（例 mediapipe_lite、movenet_thunder）用後端程式裡的預設值。
- 每筆的規則和動作的 by_backend 相同：calibrated 要有 evidence 和 n ≥ 20（PM 12/11）。
- value 要在 (0, 1]：可信度是 0 到 1。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, TypeGuard

from groundedcoach.counting.calibration import BACKEND_RE, backend_key, check_backend_entry
from groundedcoach.errors import GCError

BACKEND_CALIBRATION = Path(__file__).parent / "backends" / "calibration.json"
SETTINGS = ("conf_min",)


def _is_num(x: Any) -> TypeGuard[float]:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def validate_backend_calibration(data: Any, where: str) -> list[str]:
    """回傳問題清單（空＝合法）。"""
    if not isinstance(data, dict):
        return [f"{where}: top level must be an object"]
    problems = [
        f"{where}: unknown setting {k!r} (known: {SETTINGS})" for k in data if k not in SETTINGS
    ]
    for name in SETTINGS:
        rec = data.get(name)
        if rec is None:
            continue
        tag = f"{where}: {name}"
        if not isinstance(rec, dict):
            problems.append(f"{tag} must be an object")
            continue
        by_backend = rec.get("by_backend")
        if not isinstance(by_backend, dict) or not by_backend:
            problems.append(f"{tag}.by_backend must be a non-empty object")
            continue
        for key, entry in by_backend.items():
            sub = f"{tag}.by_backend.{key}"
            if not BACKEND_RE.match(key):
                problems.append(f"{sub}: key must match {BACKEND_RE.pattern} (a backend name)")
            problems += check_backend_entry(sub, entry)
            value = entry.get("value") if isinstance(entry, dict) else None
            if _is_num(value) and not 0 < value <= 1:
                problems.append(f"{sub}.value must be in (0, 1]")
    return problems


def load_backend_calibration(path: Path | None = None) -> dict:
    """沒有檔 ⇒ {}；不合格 ⇒ GCError（訊息只帶檔名，不帶主機路徑）。path 沒給 ⇒ repo 的檔。"""
    path = Path(path or BACKEND_CALIBRATION)
    if not path.is_file():
        return {}
    where = f"vision/backends/{path.name}"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(
            f"invalid backend calibration file {where}: {e.msg} at line {e.lineno}"
        ) from e
    except UnicodeDecodeError as e:
        raise GCError(f"invalid backend calibration file {where}: not UTF-8") from e
    except OSError as e:
        raise GCError(f"cannot read backend calibration file {where}: {e.strerror}") from e
    problems = validate_backend_calibration(data, where)
    if problems:
        raise GCError("invalid backend calibration file: " + "; ".join(problems))
    return data


def backend_conf_min(name: str, default: float, path: Path | None = None) -> float:
    """後端 name（例 mediapipe_heavy）的 conf_min；檔裡沒有這個後端 ⇒ default。"""
    by_backend = (load_backend_calibration(path).get("conf_min") or {}).get("by_backend") or {}
    key = backend_key(name, by_backend)
    return float(by_backend[key]["value"]) if key is not None else float(default)
