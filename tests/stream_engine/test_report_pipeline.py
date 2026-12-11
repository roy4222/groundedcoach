"""ROY-627 驗收 3 的後半：引擎自己判一組結束 → 真的固定流程產報告 → 用 session_id 取報告回 200。

要 D1e（ROY-682，API 與 JobStore）、D1f（ROY-633，start_from_session）、D5a（ROY-675，報告存檔層）
都合併才跑；還沒合併時整檔 skip（原因寫在 skip 訊息）。合併後把 origin/main 合進來重跑這一檔。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest
from starlette.testclient import TestClient

from groundedcoach.config import REPO_ROOT
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.engine.settings import LiveEngineSettings
from tests.stream_engine.helpers import no_context, run_live
from tests.stream_engine.synth import AngleImageBackend, curl_frames

pytest.importorskip("groundedcoach.api.jobs", reason="D1e（ROY-682）還沒合併")
pytest.importorskip("groundedcoach.agents.runner", reason="D1f（ROY-633）還沒合併")
pytest.importorskip("groundedcoach.store.sessions", reason="D5a（ROY-675）還沒合併")

CONTRACT_CHECK = REPO_ROOT / "scripts" / "contract_check.py"


def test_report_ready_then_report_is_served_and_passes_contract(tmp_path, monkeypatch):
    # starlette 在檔頭 import：這裡只留 groundedcoach.api 的，D1e 加 api/__init__ 前後 ruff 的排序都一樣
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import load_api_settings

    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_API_RUNNER", "orchestrator")
    monkeypatch.setenv("GC_API_OPEN", "1")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    engine = LiveCountEngine(
        settings=LiveEngineSettings(set_end_sec=1.5),
        backend_factory=lambda _s: AngleImageBackend(),
        context_loader=no_context,
    )  # report_maker 用預設：pipeline_report（真的 JobStore＋runner）
    frames = curl_frames(3, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=2.5)
    steps = [("frames", (frames, 30)), ("until", ("report_ready", 150))]
    ctx = asyncio.run(run_live(engine, steps, timeout=180))
    types = ctx.types()
    assert types.count("set_end") == 1 and types.count("report_ready") == 1, ctx.events
    sid = ctx.of_type("report_ready")[0]["session_id"]
    assert sid == ctx.of_type("set_end")[0]["session_id"]

    with TestClient(create_app(load_api_settings())) as client:
        r = client.get(f"/api/sessions/{sid}/report")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["session_id"] == sid
    if not CONTRACT_CHECK.is_file():
        pytest.skip("scripts/contract_check.py 還沒在 main（ROY-677）；報告已取回 200")
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(CONTRACT_CHECK), "--schema", "report", str(path)],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert res.returncode == 0, res.stdout + res.stderr
