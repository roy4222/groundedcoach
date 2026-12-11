"""X11b／X11c 測試共用：從合約範例檔造一輪 raw/（不打 API、不呼叫模型）。

這些是流程測試用的假資料，不是證據：報告與 session 都是 contracts/fixtures 的範例改編。
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
FIX = REPO / "contracts" / "fixtures"
RUN_ID = "20261211T000000Z"


def load_json(rel: str) -> Any:
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


def load_module(path: Path, name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def x11b():
    return load_module(REPO / "experiments" / "X11b_intercept_rate" / "run.py", "x11b_run")


def x11c():
    return load_module(REPO / "experiments" / "X11c_rule_model_disagreement" / "run.py", "x11c_run")


def write_session(
    raw: Path,
    sid: str,
    *,
    report: str | dict = "report/with_system1.json",
    sample: dict | None = None,
    system1: str | None = None,
    private: bool = False,
    stub: bool = False,
) -> Path:
    rep = copy.deepcopy(load_json(report) if isinstance(report, str) else report)
    rep["session_id"] = sid
    if system1 is not None:
        rep["system1"] = {
            "text": system1,
            "model": "deepseek/deepseek-v4.1-flash",
            "prompt_ref": "system1_naive_v1",
            "call_id": f"call-{sid}",
            "lang": "en",
            "error": None,
        }
    ses = load_json("session/bicep_curl.json")
    ses["session_id"] = sid
    job = load_json("job/done.json")
    job["session_id"] = sid
    if stub:
        job["stages"][2]["tool_calls"][0]["stub"] = True
    base = raw / RUN_ID / ("private" if private else "") / "sessions" / sid
    base.mkdir(parents=True)
    s = {"video": f"bicep_curl/{sid}.mp4", "exercise": "bicep_curl", "category": "midterm_cc"}
    s |= sample or {}
    for name, obj in (("report", rep), ("session", ses), ("job", job), ("sample", s)):
        (base / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    return base


def result_md(tmp_path: Path, *markers: tuple[str, str]) -> Path:
    p = tmp_path / "RESULT.md"
    body = "# test\n\n## Numbers\n\n"
    for begin, end in markers:
        body += f"{begin}\nold\n{end}\n\nhand-written text stays\n\n"
    p.write_text(body, encoding="utf-8")
    return p
