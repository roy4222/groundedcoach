"""D7a3 步驟 2（ROY-634，驗收 6、7）：分析中斷或某一站逾時 → 工作標 failed，同一個檔可以重送。

下面四點 D1e（ROY-682）已經做了，本票只補端到端測試、不改 jobs.py：
- 重啟時把遺留的 queued／running 標 failed＋error.code=interrupted（JobStore.recover_interrupted）；
- 正常停（SIGTERM）時把跑到一半的工作標 interrupted（execute 收到取消）；
- 必要站逾時 → 工作 failed＋error.code=timeout（OrchestratorRunner 轉 D1d 的 timeout 紀錄）；
- 重送＝同一個檔再上傳一次，拿新的工作代號。

子程序用 D1e 的啟動方式（tests/api/conftest.py 的 ApiProcess）：真的報告存檔層在就用真的，
不在才裝 D1e 的替身。用 `pytest -s` 跑會印出重啟前後的工作 JSON 原文（驗收 6 的證據）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import signal
import time
from pathlib import Path

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import INTERRUPTED, JobRequest, JobStore, OrchestratorRunner, now_iso
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from tests.agents.conftest import station_source
from tests.api.conftest import ApiProcess, LiveServer, contract_errors, poll_job, post_job

CONTRACTS = REPO_ROOT / "contracts"
SLOW_MS = "300"  # fixture runner 每則事件慢 300 ms：一份工作要跑好幾秒，停得到「分析中」


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _get(url: str, job_id: str) -> httpx.Response:
    r = httpx.get(f"{url}/api/jobs/{job_id}", timeout=5)
    assert r.status_code == 200, r.text
    return r


def _wait_mid_analysis(url: str, job_id: str, timeout: float = 20) -> httpx.Response:
    """等到 upload 之後的某一站正在跑（真的在分析中），回那一刻的 GET 回應。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = _get(url, job_id)
        st = r.json()
        if st["state"] == "running" and any(
            s["id"] != "upload" and s["state"] == "running" for s in st["stages"]
        ):
            return r
        assert st["state"] not in ("done", "failed"), f"job ended before we could stop it: {st}"
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} never reached mid-analysis")


# ── 驗收 6：分析中停掉後端 → 重啟 → failed／interrupted → 重送同一個檔 → done ──────────


@pytest.mark.parametrize(
    "sig",
    [signal.SIGKILL, signal.SIGTERM],
    ids=["kill-9", "term"],  # 當機（檔案留 running，重啟時才標）／正常停（收尾時就標）
)
def test_stop_backend_mid_analysis_then_restart_marks_interrupted_and_resubmit_is_done(
    tmp_path, clip, sig
):
    runs = tmp_path / "runs"
    # 用 fixture runner：靠 GC_API_FIXTURE_DELAY_MS 停在「分析中」（D1f 起預設是 orchestrator）
    api = ApiProcess(
        runs,
        tmp_path / "api.log",
        GC_API_OPEN="1",
        GC_API_RUNNER="fixture",
        GC_CONTRACTS_DIR=str(CONTRACTS),
        GC_API_FIXTURE_DELAY_MS=SLOW_MS,
    )
    pid_file = tmp_path / "api.pid"
    api.start()
    pid_file.write_text(str(api.proc.pid))  # 啟動時記下 PID，停的時候只停這一個
    try:
        r = post_job(api.url, clip)
        assert r.status_code == 202, r.text
        job_id = r.json()["job_id"]
        upload = runs / "uploads" / job_id
        before = _wait_mid_analysis(api.url, job_id)
        os.kill(int(pid_file.read_text()), sig)
        api.proc.wait(timeout=20)
    finally:
        api.stop(signal.SIGKILL)
    print(f"== 停掉 PID {pid_file.read_text()}（{sig.name}）前 GET /api/jobs/{job_id}")
    print(before.text)
    assert before.json()["state"] == "running"
    on_disk = JobStore(runs).get(job_id)
    if sig == signal.SIGKILL:
        assert on_disk["state"] == "running"  # 當機：檔案裡還是 running，要靠重啟時標
    else:
        assert on_disk["state"] == "failed"  # 正常停：收尾時已經標好

    # 用同一個指令、同一個埠重新啟動
    api.start()
    assert api.proc.pid != int(pid_file.read_text())
    try:
        after = _get(api.url, job_id)
        print(f"== 重啟後（PID {api.proc.pid}）GET /api/jobs/{job_id}")
        print(after.text)
        st = after.json()
        assert st["state"] == "failed"
        assert st["error"] == INTERRUPTED
        assert st["session_id"] is None
        assert st["stages"] and all(s["state"] in ("done", "failed") for s in st["stages"])
        assert any(s["error"] == INTERRUPTED for s in st["stages"])  # 停的時候在跑的那站
        assert contract_errors("job_status", st) == []
        events = httpx.get(f"{api.url}/api/jobs/{job_id}/events", timeout=5).json()
        assert events[-1]["step_id"] == "done" and events[-1]["state"] == "failed"
        assert events[-1]["error"] == INTERRUPTED
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        if sig == signal.SIGKILL:
            assert "marked 1 interrupted job(s) failed" in api.log()

        # 重送：同一個檔再上傳一次 → 新的工作代號，跑到 done
        r2 = post_job(api.url, clip)
        assert r2.status_code == 202, r2.text
        job2 = r2.json()["job_id"]
        assert job2 != job_id
        final = poll_job(api.url, job2, timeout=60)[-1]
        print(f"== 重送後 GET /api/jobs/{job2}")
        print(json.dumps(final, ensure_ascii=False))
        report = httpx.get(f"{api.url}/api/sessions/{final['session_id']}/report", timeout=5)
        again = _get(api.url, job_id).json()
    finally:
        api.stop()
    assert final["state"] == "done" and final["error"] is None
    assert contract_errors("job_status", final) == []
    assert report.status_code == 200 and report.json()["session_id"] == final["session_id"]
    assert report.json()["user_id"] == "demo"  # 存下來的報告屬於送出工作的人（post_job 的 user_id）
    # 重送的就是同一個檔；中斷那份的上傳檔也還在（等到期清理）
    (src2,) = (runs / "uploads" / job2).iterdir()
    (src1,) = upload.iterdir()
    assert _sha(src2) == _sha(clip) == _sha(src1)
    assert again == st  # 舊的那份維持 failed，不會被重送改掉


def test_job_left_queued_is_also_marked_interrupted_on_restart(tmp_path):
    """上傳存好、還沒開始跑就當機（state=queued）：重啟時一樣標 interrupted。"""
    runs = tmp_path / "runs"
    req = JobRequest(
        job_id="job_queued",
        session_id="s_queued",
        user_id="demo",
        exercise="bicep_curl",
        lang="en",
        video_ref="uploads/job_queued/source.mp4",
        created_at=now_iso(),
    )
    JobStore(runs).create(req)
    assert JobStore(runs).get("job_queued")["state"] == "queued"

    restarted = JobStore(runs)
    assert restarted.recover_interrupted() == ["job_queued"]
    st = restarted.get("job_queued")
    assert st["state"] == "failed" and st["error"] == INTERRUPTED
    assert contract_errors("job_status", st) == []
    assert restarted.recover_interrupted() == []  # 再重啟一次不會重標


# ── 驗收 7：放一個永遠不回的站，超過站的時間上限 → failed＋error.code=timeout ───────────

HANG = "import asyncio\nawait asyncio.Event().wait()  # 永遠不回"
REPORT = "ctx.report.update({'note': 'should never run'})"


@pytest.mark.parametrize(
    ("env_timeout", "station_timeout"),
    [("0.5", None), (None, 0.5)],
    ids=["GC_ORCH_STATION_TIMEOUT", "station.timeout_s"],
)
def test_station_that_never_returns_fails_job_with_timeout(
    tmp_path, clip, monkeypatch, env_timeout, station_timeout
):
    if env_timeout:
        monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", env_timeout)
    stations = tmp_path / "stations"
    stations.mkdir()
    extra = f"timeout_s = {station_timeout}" if station_timeout else ""
    (stations / "30_hang.py").write_text(
        station_source("hang", HANG, display="Hang forever", extra=extra), encoding="utf-8"
    )
    (stations / "65_report.py").write_text(
        station_source("report", REPORT, display="Report"), encoding="utf-8"
    )
    settings = ApiSettings(runs_dir=tmp_path / "runs", exercises_dir=EXERCISES_DIR, open=True)
    # 不接 MCP（這兩站都用不到）：D1f 的 open_mcp 合併後也不會被拉進來
    runner = OrchestratorRunner(
        stations_dir=stations, open_mcp=lambda job: contextlib.nullcontext()
    )

    with LiveServer(create_app(settings, runner=runner, hook_names=())) as srv:
        t0 = time.monotonic()
        job_id = post_job(srv.url, clip).json()["job_id"]
        seen = poll_job(srv.url, job_id, timeout=30)
        elapsed = time.monotonic() - t0
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events", timeout=5).json()
    final = seen[-1]
    print(f"== 逾時後 GET /api/jobs/{job_id}（{elapsed:.2f}s）")
    print(json.dumps(final, ensure_ascii=False))

    assert any(s["state"] == "running" for s in seen[:-1])  # 中間真的卡在 running
    assert final["state"] == "failed"
    assert final["error"]["code"] == "timeout"
    assert final["session_id"] is None
    assert 0.5 <= elapsed < 15  # 等到上限才判、判了就停，不會一直 running
    by_id = {s["id"]: s for s in final["stages"]}
    assert by_id["hang"]["state"] == "failed" and by_id["hang"]["error"]["code"] == "timeout"
    assert by_id["report"]["state"] == "skipped"  # 後面的站不跑
    assert contract_errors("job_status", final) == []
    hang_end = [e for e in events if e["step_id"] == "hang" and e["phase"] == "end"]
    assert len(hang_end) == 1 and hang_end[0]["error"]["code"] == "timeout"
    assert not any(e["state"] == "timeout" for e in events)  # 對外一律 failed＋code
    assert events[-1]["step_id"] == "done" and events[-1]["error"]["code"] == "timeout"
