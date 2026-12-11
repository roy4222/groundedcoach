"""D1f 整條路（ROY-633）：主 server（build_main，還沒做好的由 D1c 假站補）＋總管＋全部的站＋D1e 的 API。

scripts/e2e_slice.sh 另開程序、真的開埠跑同一條路（那是驗收證據）；這裡同程序跑，給 pytest 抓回歸。
報告存檔層（ROY-675）有裝就用真的；還沒裝時用 tests/api 的落檔假模組。
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import importlib.util
import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from groundedcoach import contracts
from groundedcoach.agents import JobContext, job_state, run_stations
from groundedcoach.agents import runner as d1f_runner
from groundedcoach.api import jobs as d1e_jobs
from groundedcoach.api.app import create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import load_settings
from groundedcoach.mcp.main import build_main

STATIONS_DIR = Path(__file__).resolve().parents[2] / "src/groundedcoach/agents/stations"
EXPECTED_STEPS = [
    "upload",
    "profile",
    "standards",
    "pose",
    "count",
    "judge",
    "report_fallback",
    "persist",
    "done",
]
N_COUNTED = sum(
    1
    for r in contracts.load_example("contracts/fixtures/session/bicep_curl.json")["reps"]
    if r["counted"]
)


def _has_report_store() -> bool:
    try:
        return importlib.util.find_spec(d1e_jobs.REPORT_STORE_MODULE) is not None
    except ModuleNotFoundError:
        return False


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)  # 沒設＝on：命名表上缺的由假站補
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", "0")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)  # 這條路不需要金鑰
    if not _has_report_store():
        fake = importlib.import_module("tests.api.fake_report_store")
        for name, module in fake.modules().items():
            monkeypatch.setitem(sys.modules, name, module)


class _Job:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id


def in_process(main, *, stations_dir: Path | None = None, mode: str = "parallel"):
    async def go():
        async with d1f_runner.open_mcp(_Job("job_inproc"), main=main) as mcp:
            ctx = JobContext(
                job_id="job_inproc",
                user_id="e2e_user",
                session_id="s_inproc",
                exercise="bicep_curl",
                video_ref="uploads/job_inproc/source.mp4",
                mcp=mcp,
            )
            return ctx, await run_stations(ctx, stations_dir=stations_dir, mode=mode)

    return asyncio.run(go())


def test_api_hook_finds_d1f_open_mcp():
    assert d1e_jobs._hook_open_mcp() is d1f_runner.open_mcp


def test_upload_to_contract_report_through_the_api(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_ORCH_MODE", "parallel")
    main = build_main()
    settings = ApiSettings(
        runs_dir=tmp_path / "runs",
        exercises_dir=load_settings().exercises_dir,
        open=True,
        runner="orchestrator",
    )
    runner = d1e_jobs.OrchestratorRunner(open_mcp=functools.partial(d1f_runner.open_mcp, main=main))
    app = create_app(settings, runner=runner)
    with TestClient(app) as client:
        created = client.post(
            "/api/jobs",
            data={"exercise": "bicep_curl", "user_id": "e2e_user"},
            files={"video": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")},
        )
        assert created.status_code == 202, created.text
        job_id = created.json()["job_id"]
        deadline = time.monotonic() + 30
        while True:
            job = client.get(f"/api/jobs/{job_id}").json()
            if job["state"] in ("done", "failed") or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        assert job["state"] == "done", job
        events = client.get(f"/api/jobs/{job_id}/events").json()
        report = client.get(f"/api/sessions/{job['session_id']}/report").json()

    assert contracts.validate("report", report) == []
    assert report["meta"]["source"] == "fixture"
    order = list(dict.fromkeys(e["step_id"] for e in events))
    it = iter(order)
    assert all(step in it for step in EXPECTED_STEPS), order
    stages = {s["id"]: s for s in job["stages"]}
    for step in EXPECTED_STEPS[1:-1]:
        assert isinstance(stages[step]["ms"], int), step
    assert stages["pose"]["mcp_tool"] == "vision_analyze_set"
    assert stages["persist"]["mcp_tool"] == "session_save_report"
    kinds = {c["kind"] for s in job["stages"] for c in s["tool_calls"]}
    assert kinds == {"tool", "resource"}
    progress = [e["progress"]["current"] for e in events if e["phase"] == "progress"]
    assert progress == list(range(1, N_COUNTED + 1))


def test_every_station_call_goes_through_the_main_server_audit(tmp_path):
    main = build_main()
    ctx, records = in_process(main)
    assert job_state(records) == "done"
    audit = tmp_path / "runs" / "mcp_audit.jsonl"
    if not audit.is_file():
        pytest.skip("D1a audit middleware not installed")
    rows = [json.loads(line) for line in audit.read_text().splitlines() if line.strip()]
    mine = [r for r in rows if r["job_id"] == "job_inproc"]
    assert len(mine) == sum(len(r.tool_calls) for r in records)
    assert {r["kind"] for r in mine} == {"tool", "resource"}


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_judge_time_parallel_vs_sequential_with_stub_delay(monkeypatch, mode):
    delay = 50
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", str(delay))
    monkeypatch.setenv("GC_ORCH_MODE", mode)
    main = build_main()
    _, records = in_process(main, mode=mode)
    judge = next(r for r in records if r.name == "judge")
    n = len(judge.tool_calls)
    assert n == N_COUNTED
    if mode == "parallel":
        assert judge.ms < n * delay
    else:
        assert judge.ms >= n * delay


def test_adding_a_station_is_adding_a_file(tmp_path):
    d = tmp_path / "stations"
    shutil.copytree(STATIONS_DIR, d, ignore=shutil.ignore_patterns("__pycache__"))
    main = build_main()
    _, before = in_process(main, stations_dir=d)
    (d / "99_dummy.py").write_text(
        "class Dummy:\n"
        "    name = 'dummy'\n    display_name = 'Dummy'\n    required = False\n"
        "    async def run(self, ctx):\n        ctx.data['dummy'] = True\n"
        "station = Dummy()\n",
        encoding="utf-8",
    )
    ctx, after = in_process(main, stations_dir=d)
    assert [r.name for r in after] == [r.name for r in before] + ["dummy"]
    assert after[-1].status == "done"
