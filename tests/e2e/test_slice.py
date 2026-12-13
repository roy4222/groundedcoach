"""D1f 整條路（ROY-633）：主 server（build_main，還沒做好的由 D1c 假站補）＋總管＋全部的站＋D1e 的 API。

scripts/e2e_slice.sh 另開程序、真的開埠跑同一條路（那是驗收證據）；這裡同程序跑，給 pytest 抓回歸。
報告與 session 都用真的存檔層 groundedcoach.store（D5a）。

姿勢（vision）是真的 server（D2a4）：上傳 13 秒的合成影片，姿勢用假後端（GC_POSE_BACKEND=fake、
GC_FAKE_REPS=6；CI 沒有模型檔），vision 照工作的 session_id 寫 session 檔，休息（45）、Coach（50）
經 D5a 讀同一份。真的模型那條在有資料的機器驗。
關鍵幀是真的（D2a3）：vision 分析時每一下存 bottom／mid／top 三張 JPEG，Form Judge 拿這批圖問。
"""

from __future__ import annotations

import asyncio
import copy
import functools
import json
import os
import shutil
import subprocess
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
from groundedcoach.api.routes import jobs as d1e_routes
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import load_settings
from groundedcoach.mcp.main import build_main
from tests.fixtures.llm.synth_video import write_synth_mp4

STATIONS_DIR = Path(__file__).resolve().parents[2] / "src/groundedcoach/agents/stations"
SCRIPT = Path(__file__).resolve().parents[2] / "scripts/e2e_slice.sh"
SCRIPT_CHECKS_MARK = '"$PY" - "$WORK" "$REQUIRE_REAL"'  # 腳本第 7 段（檢查）的開頭
# 驗收列的步驟（依序；中間可以有別張票的站，例 coach、verify）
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
FAKE_REPS = 6  # 假姿勢後端做幾下（GC_FAKE_REPS）；和合約範例一樣計入 6 下
N_COUNTED = FAKE_REPS


IN_PROCESS_SESSION = "s_inproc"
API_JOB_ID = "job_e2e_api"  # API 那條測試固定工作代號，才能先把 session 檔放好
USER = "e2e_user"


@pytest.fixture(scope="module")
def synth_video(tmp_path_factory) -> bytes:
    """13 秒、30 fps 的合成影片（假姿勢後端不看影像，只要讀得到幀）。"""
    path = tmp_path_factory.mktemp("video") / "synth.mp4"
    return write_synth_mp4(path, seconds=13.0, w=160, h=120).read_bytes()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch, synth_video):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)  # 沒設＝on：命名表上缺的由假站補
    monkeypatch.delenv("GC_MCP_SERVERS_DIR", raising=False)  # 套件自己的子 server（真的先掛）
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", "0")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)  # 這條路不需要金鑰
    for name in ("GC_JUDGE_PROVIDER", "GC_JUDGE_FAKE_SCRIPT", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(name, raising=False)  # judge 用預設的假模型
    monkeypatch.setenv("GC_COACH_LLM", "off")  # 測試不連網：Coach、Verifier 都用內建句
    monkeypatch.setenv("GC_VERIFIER_REWRITE", "off")
    monkeypatch.setenv("GC_POSE_BACKEND", "fake")  # 真的 vision、假姿勢（不需要模型檔）
    monkeypatch.setenv("GC_FAKE_REPS", str(FAKE_REPS))
    monkeypatch.delenv("GC_POSE_MODEL", raising=False)
    upload = tmp_path / "runs" / "uploads" / "job_inproc" / "source.mp4"  # 同程序那條的影片
    upload.parent.mkdir(parents=True)
    upload.write_bytes(synth_video)
    monkeypatch.setattr(d1e_routes, "new_job_id", lambda: API_JOB_ID)


class _Job:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id


def in_process(main, *, stations_dir: Path | None = None, mode: str = "parallel"):
    async def go():
        async with d1f_runner.open_mcp(_Job("job_inproc"), main=main) as mcp:
            ctx = JobContext(
                job_id="job_inproc",
                user_id=USER,
                session_id=IN_PROCESS_SESSION,
                exercise="bicep_curl",
                video_ref="uploads/job_inproc/source.mp4",
                mcp=mcp,
            )
            return ctx, await run_stations(ctx, stations_dir=stations_dir, mode=mode)

    return asyncio.run(go())


def test_api_hook_finds_d1f_open_mcp():
    assert d1e_jobs._hook_open_mcp() is d1f_runner.open_mcp


def run_api_job(tmp_path: Path, monkeypatch, video: bytes) -> tuple[dict, list[dict], dict]:
    """同程序跑 D1e 的 API：上傳 → 202 → 輪詢到結束。回 (job, events, report)。"""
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
            data={"exercise": "bicep_curl", "user_id": USER},
            files={"video": ("clip.mp4", video, "video/mp4")},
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
    return job, events, report


def check_expected_steps(stages: dict[str, dict]) -> None:
    """驗收列的每一步（upload、done 只在事件裡）都要 done、有毫秒。

    只有 65 報告保底例外：Coach（50）寫了報告時它一定是 skipped。
    """
    for step in EXPECTED_STEPS[1:-1]:
        state = stages[step]["state"]
        if step == "report_fallback" and "coach" in stages:
            assert state == "skipped", (step, state)
            continue
        assert state == "done", (step, state)
        assert isinstance(stages[step]["ms"], (int, float)), step


def test_upload_to_contract_report_through_the_api(tmp_path, monkeypatch, synth_video):
    job, events, report = run_api_job(tmp_path, monkeypatch, synth_video)

    assert contracts.validate("report", report) == []
    # 存的報告是這個工作的（user_id 以送出工作的使用者為準，不是範例資料的）
    assert (report["session_id"], report["user_id"]) == (job["session_id"], USER)
    # Coach（50）寫、Verifier（60）查過；65 報告保底沒觸發（Coach 失敗時才會是 fixture）
    assert report["meta"]["source"] == "coach"
    assert report["meta"]["verified_by"] == "verifier"
    order = list(dict.fromkeys(e["step_id"] for e in events))
    it = iter(order)
    assert all(step in it for step in EXPECTED_STEPS), order
    stages = {s["id"]: s for s in job["stages"]}
    assert stages["report_fallback"]["state"] == "skipped"
    check_expected_steps(stages)
    assert stages["judge"]["state"] == "done"
    assert stages["pose"]["mcp_tool"] == "vision_analyze_set"
    assert stages["persist"]["mcp_tool"] == "session_save_report"
    kinds = {c["kind"] for s in job["stages"] for c in s["tool_calls"]}
    assert {"tool", "resource", "prompt"} <= kinds  # prompt 是 Coach（D6a）取的
    progress = [
        e["progress"]["current"]
        for e in events
        if e["phase"] == "progress" and e["step_id"] == "judge"  # ingest 另有轉檔百分比
    ]
    assert progress == list(range(1, N_COUNTED + 1))


def script_checks() -> str:
    """scripts/e2e_slice.sh 第 7 段（步驟、MCP、進度、時間的檢查）的 Python 原文。"""
    text = SCRIPT.read_text("utf-8")
    start = text.index(SCRIPT_CHECKS_MARK)
    body = text[text.index("<<'PY'\n", start) + len("<<'PY'\n") :]
    return body[: body.index("\nPY\n")]


def run_script_checks(work: Path, runs: Path, job: dict, events: list, report: dict):
    """把 job、事件、報告寫成腳本存的檔，用腳本自己的檢查段跑一次（不開 API）。"""
    work.mkdir(parents=True, exist_ok=True)
    runs.mkdir(parents=True, exist_ok=True)
    for name, data in (("job", job), ("events", events), ("report", report)):
        (work / f"{name}.json").write_text(json.dumps(data), "utf-8")
    # 腳本自己匯出的 E2E_* 不帶進來（外面的 shell 可能留著）
    env = {k: v for k, v in os.environ.items() if not k.startswith("E2E_")}
    env |= {
        "GC_RUNS_DIR": str(runs),
        "GC_ORCH_MODE": "parallel",
        "GC_MCP_STUB_DELAY_MS": "0",  # 時間比較另有測試；這裡只看步驟
    }
    return subprocess.run(
        [sys.executable, "-", str(work), "0", "200", USER],
        input=script_checks(),
        capture_output=True,
        text=True,
        env=env,
        cwd=SCRIPT.parents[1],
        timeout=120,
    )


def test_a_skipped_step_fails_the_checks(tmp_path, monkeypatch, synth_video):
    """審查第 1 輪必修 1：驗收列的步驟（report_fallback 除外）被跳過，腳本和這裡都要紅。"""
    job, events, report = run_api_job(tmp_path, monkeypatch, synth_video)
    runs = tmp_path / "check_runs"  # 沒有稽核檔：只看步驟本身（稽核筆數另有檢查）
    ok = run_script_checks(tmp_path / "ok", runs, job, events, report)
    assert ok.returncode == 0 and ok.stdout.rstrip().endswith("e2e: PASS"), ok.stdout + ok.stderr

    for step in ("profile", "standards", "persist"):
        skipped = copy.deepcopy(job)
        stage = next(s for s in skipped["stages"] if s["id"] == step)
        stage.update(state="skipped", ms=None, tool_calls=[])
        bad = run_script_checks(tmp_path / f"bad_{step}", runs, skipped, events, report)
        assert bad.returncode == 1, (step, bad.stdout + bad.stderr)
        assert f"FAIL  {step}: done" in bad.stdout, (step, bad.stdout)
        with pytest.raises(AssertionError):
            check_expected_steps({s["id"]: s for s in skipped["stages"]})


def test_every_station_call_goes_through_the_main_server_audit(tmp_path):
    main = build_main()
    ctx, records = in_process(main)
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]
    # 站與站之間只用 runner.DATA_KEYS 列的鍵（新鍵要先寫進那份清單，教訓 ROY-732）
    assert set(ctx.data) <= set(d1f_runner.DATA_KEYS), sorted(ctx.data)
    # judge 的結果帶 maps_to_rule，Coach 對得到規則（不會有 judge_unmapped）
    assert all("maps_to_rule" in j for rep in ctx.data["judge_results"].values() for j in rep or [])
    assert not [e for e in ctx.report.get("errors", []) if e.get("code") == "judge_unmapped"]
    audit = tmp_path / "runs" / "mcp_audit.jsonl"
    if not audit.is_file():
        pytest.skip("D1a audit middleware not installed")
    rows = [json.loads(line) for line in audit.read_text().splitlines() if line.strip()]
    mine = [r for r in rows if r["job_id"] == "job_inproc"]
    assert len(mine) == sum(len(r.tool_calls) for r in records)
    assert {r["kind"] for r in mine} == {"tool", "resource", "prompt"}


def test_verify_checks_every_sentence_through_mcp(tmp_path):
    """ROY-788：上傳分析跑完，稽核檔裡這一組有 verifier 的列（之前是 0：查核在程序內直接呼叫）。

    每一句查一次 verifier_check_claim（這條路改寫關掉，沒有改寫後再查），args 只有鍵名。
    """
    ctx, records = in_process(build_main())
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]
    rows = [json.loads(line) for line in (tmp_path / "runs" / "mcp_audit.jsonl").open()]
    verifier = [r for r in rows if r["job_id"] == "job_inproc" and r["namespace"] == "verifier"]
    print("verifier rows:", len(verifier), verifier[:1])
    assert len(verifier) > 0
    assert len(verifier) == len(ctx.data["verifier_outcomes"])  # 草稿每一句一次
    assert {(r["kind"], r["name"], r["ok"]) for r in verifier} == {
        ("tool", "verifier_check_claim", True)
    }
    for r in verifier:  # audit=redact_args：只有鍵名，沒有句子、模型結果的值
        assert r["args"] == sorted(r["args"]) and {"session_id", "judge_results"} <= set(r["args"])
    verify = next(r for r in records if r.name == "verify")
    assert [c.name for c in verify.tool_calls].count("verifier_check_claim") == len(verifier)


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_judge_time_parallel_vs_sequential_with_stub_delay(monkeypatch, tmp_path, mode):
    # 和 scripts/e2e_slice.sh 同樣 200 ms：judge 寫呼叫紀錄的檔案鎖搶不到時每次等 50 ms，
    # 平行時會多出幾個 50 ms；延遲太小（例 50）時上限 n × delay 太緊，偶爾會紅
    delay = 200
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", str(delay))
    # judge 是真的 server（假模型）：假模型也等同樣的毫秒（D1c 的延遲只管假站）
    script = tmp_path / "judge_script.json"
    script.write_text(json.dumps({"delay_s": delay / 1000}), "utf-8")
    monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(script))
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


def test_adding_a_station_is_adding_a_file(tmp_path, synth_video):
    d = tmp_path / "stations"
    shutil.copytree(STATIONS_DIR, d, ignore=shutil.ignore_patterns("__pycache__"))
    main = build_main()
    _, before = in_process(main, stations_dir=d)
    # 05_ingest 轉檔成功就刪原始上傳檔：同一個工作再跑一次前，把上傳檔放回去
    (tmp_path / "runs" / "uploads" / "job_inproc" / "source.mp4").write_bytes(synth_video)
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
