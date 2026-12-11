"""姿勢後端自己的校正值（ROY-714）：目前只有 conf_min（關節可信門檻）。

conf_min 是姿勢模型的性質，所有動作共用，所以不放動作的 calibration.json。ROY-684 之後
分析用後端的 `conf_min`（規則檔的 counter.conf_min 只在後端沒給時才用），各後端在建構時用
`backend_conf_min(self.name, 預設值)` 取值。

檔案 vision/backends/calibration.json::

    {
      "conf_min": {
        "proposed_value": 0.3,
        "by_backend": {
          "mediapipe":       {"value": 0.3, "value_status": "proposed", "evidence": null},
          "mediapipe_heavy": {"value": 0.3, "value_status": "proposed", "evidence": null}
        }
      }
    }

- 鍵和動作的 by_backend 一樣找：先找和後端 name（例 mediapipe_heavy）完全相同的，再找
  「鍵_」開頭最長的（mediapipe_full → mediapipe）。找不到就用後端自己的預設值。
- 每筆的規則和動作的 by_backend 相同：calibrated 要有 evidence 和 n ≥ 20（PM 12/11）。
- value 要在 (0, 1]：可信度是 0 到 1。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from groundedcoach.counting.calibration import backend_key, check_backend_entry
from groundedcoach.errors import GCError

BACKEND_CALIBRATION = Path(__file__).parent / "backends" / "calibration.json"
SETTINGS = ("conf_min",)


def _is_num(x: Any) -> bool:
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
        if not (_is_num(rec.get("proposed_value")) and 0 < rec["proposed_value"] <= 1):
            problems.append(f"{tag}.proposed_value must be a number in (0, 1]")
        by_backend = rec.get("by_backend")
        if not isinstance(by_backend, dict) or not by_backend:
            problems.append(f"{tag}.by_backend must be a non-empty object")
            continue
        for key, entry in by_backend.items():
            sub = f"{tag}.by_backend.{key}"
            entry_problems = check_backend_entry(sub, entry)
            problems += entry_problems
            if not entry_problems and not 0 < entry["value"] <= 1:
                problems.append(f"{sub}.value must be in (0, 1]")
    return problems


def load_backend_calibration(path: Path = BACKEND_CALIBRATION) -> dict:
    """沒有檔 ⇒ {}；不合格 ⇒ GCError（訊息只帶檔名，不帶主機路徑）。"""
    path = Path(path)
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
    problems = validate_backend_calibration(data, where)
    if problems:
        raise GCError("invalid backend calibration file: " + "; ".join(problems))
    return data


def backend_conf_min(name: str, default: float, path: Path | None = None) -> float:
    """後端 name（例 mediapipe_heavy）的 conf_min；檔裡沒有這個後端 ⇒ default。"""
    by_backend = (load_backend_calibration(path or BACKEND_CALIBRATION).get("conf_min") or {}).get(
        "by_backend"
    ) or {}
    key = backend_key(name, by_backend)
    return float(by_backend[key]["value"]) if key is not None else float(default)
