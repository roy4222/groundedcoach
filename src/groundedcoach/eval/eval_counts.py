"""次數評估：人工標註 vs session 的 reps_counted（MAE／OBO）。

真值只來自人工標註 CSV（brief §7、D10）；本模組絕不自己數影片次數。
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path

TABLE_FIELDS = ("video", "exercise", "true_reps", "counted", "abs_err", "obo")
_TS_RE = re.compile(r"(\d{8}T\d{6})")


@dataclass
class EvalResult:
    rows: list[dict]
    n_labels: int
    n_evaluated: int
    mae: float | None
    obo: float | None

    def summary_line(self) -> str:
        if self.n_labels == 0:
            return "MAE=TBD OBO=TBD (0 labels)"
        if self.mae is None:
            return f"MAE=TBD OBO=TBD ({self.n_labels} labels, 0 evaluated)"
        return f"MAE={self.mae:.2f} OBO={self.obo:.2f} ({self.n_labels} labels, {self.n_evaluated} evaluated)"


def _stem(name: str) -> str:
    return Path(name.strip()).stem


def load_labels(path: Path) -> dict[str, dict]:
    """依影片 stem 彙整；同影片多列 true_reps 加總；true_reps 空白的列不算標註。檔案不存在＝沒有標註。"""
    labels: dict[str, dict] = {}
    if not Path(path).is_file():
        return labels
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            video = (row.get("video") or "").strip()
            raw = (row.get("true_reps") or "").strip()
            if not video or not raw:
                continue
            reps = int(raw)
            entry = labels.setdefault(
                _stem(video),
                {"video": video, "exercise": (row.get("exercise") or "").strip(), "true_reps": 0},
            )
            entry["true_reps"] += reps
    return labels


def _ts_key(session_id: str) -> str:
    m = _TS_RE.search(session_id or "")
    return m.group(1) if m else ""


def load_latest_sessions(runs_dir: Path) -> dict[str, dict]:
    """影片 stem → 最新的 hysteresis session（single_threshold 不算 KPI）。"""
    best: dict[str, dict] = {}
    if not Path(runs_dir).is_dir():
        return best
    for p in sorted(Path(runs_dir).glob("*.json")):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
            if s.get("counter_mode") != "hysteresis":
                continue
            stem = _stem(s["source"]["path_or_url"])
            int(s["summary"]["reps_counted"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        cur = best.get(stem)
        if cur is None or (_ts_key(s.get("session_id", "")), s.get("session_id", "")) > (
            _ts_key(cur.get("session_id", "")),
            cur.get("session_id", ""),
        ):
            best[stem] = s
    return best


def evaluate(labels_csv: Path, runs_dir: Path) -> EvalResult:
    labels = load_labels(labels_csv)
    sessions = load_latest_sessions(runs_dir)
    rows: list[dict] = []
    errs: list[int] = []
    for stem, lab in labels.items():
        s = sessions.get(stem)
        if s is None:
            rows.append({**_base(lab), "counted": "TBD", "abs_err": "TBD", "obo": "TBD"})
            continue
        counted = int(s["summary"]["reps_counted"])
        err = abs(counted - lab["true_reps"])
        errs.append(err)
        rows.append({**_base(lab), "counted": counted, "abs_err": err, "obo": int(err <= 1)})
    if errs:
        mae = sum(errs) / len(errs)
        obo = sum(1 for e in errs if e <= 1) / len(errs)
    else:
        mae = obo = None
    return EvalResult(rows, len(labels), len(errs), mae, obo)


def _base(lab: dict) -> dict:
    return {"video": lab["video"], "exercise": lab["exercise"], "true_reps": lab["true_reps"]}


def write_csv(rows: list[dict], out: Path) -> None:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TABLE_FIELDS)
        w.writeheader()
        w.writerows(rows)


def format_table(rows: list[dict]) -> str:
    lines = [",".join(TABLE_FIELDS)]
    lines += [",".join(str(r[k]) for k in TABLE_FIELDS) for r in rows]
    return "\n".join(lines)
