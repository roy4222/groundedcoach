"""90_retention 站（ROY-634 步驟 1，驗收 3）：工作結束時順手清過期檔。

用真的流程總管（run_stations）跑真的 90_retention.py。前面放一個假的「上傳」站，
照 D1e、D2a3 的路徑寫出這份工作的影片、關鍵幀、報告，代替還沒合併的上傳與骨架。
"""

from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path

import pytest

from groundedcoach.agents import JobContext, job_state, load_stations, run_stations
from groundedcoach.agents.orchestrator import DEFAULT_STATIONS_DIR
from tests.ingest_retention._helpers import HOUR, KEEP, KEYFRAMES, UPLOADS, set_age, snapshot

RETENTION_FILE = DEFAULT_STATIONS_DIR / "90_retention.py"

UPLOAD_STATION = """
from pathlib import Path

from groundedcoach.agents import Station, StationError
from groundedcoach.config import load_settings

FILES = {files!r}


class _Upload(Station):
    name = "fake_upload"
    display_name = "Upload"
    required = True

    async def run(self, ctx):
        root = load_settings().runs_dir
        for tpl in FILES:
            p = root / tpl.format(job=ctx.job_id, session=ctx.session_id)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(p.name, encoding="utf-8")
        if ctx.options.get("fail"):
            raise StationError("skeleton_failed", "required station failed")


station = _Upload()
"""


@pytest.fixture
def stations(tmp_path: Path) -> Path:
    d = tmp_path / "stations"
    d.mkdir()
    (d / "10_fake_upload.py").write_text(
        UPLOAD_STATION.format(files=list(UPLOADS + KEYFRAMES + KEEP)), encoding="utf-8"
    )
    shutil.copy(RETENTION_FILE, d / RETENTION_FILE.name)
    return d


@pytest.fixture
def env(monkeypatch, runs: Path):
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.delenv("GC_RETENTION_HOURS", raising=False)
    return monkeypatch


def run_job(stations: Path, job: str, session: str, **options) -> JobContext:
    ctx = JobContext(job_id=job, session_id=session, exercise="bicep_curl", options=options)
    asyncio.run(run_stations(ctx, stations_dir=stations, mode="sequential"))
    return ctx


def files_of(job: str, session: str, templates) -> set[str]:
    return {t.format(job=job, session=session) for t in templates}


def stage(ctx: JobContext, name: str):
    return next(r for r in ctx.stages if r.name == name)


def test_retention_station_is_last_and_optional():
    loaded = {s.name: s for s in load_stations()}
    assert "retention" in loaded
    st = loaded["retention"]
    assert st.stage == 90 and st.path == RETENTION_FILE
    assert st.station.required is False
    assert st.timeout_s is None  # 時間上限沿用 GC_ORCH_STATION_TIMEOUT
    assert max(s.stage for s in loaded.values()) == 90


def test_second_job_cleans_first_jobs_video_with_1s_retention(env, stations, runs):
    env.setenv("GC_RETENTION_HOURS", str(1 / 3600))  # 保存期限 1 秒

    first = run_job(stations, "job-1", "sess-1")
    assert job_state(first.stages) == "done"
    assert stage(first, "retention").status == "done"
    # 自己這份工作的檔不刪（報告剛寫好，證據幀還要用）
    assert files_of("job-1", "sess-1", UPLOADS + KEYFRAMES) <= set(snapshot(runs))

    time.sleep(1.5)  # 讓第一份的檔超過 1 秒
    second = run_job(stations, "job-2", "sess-2")
    assert job_state(second.stages) == "done"
    assert stage(second, "retention").status == "done"

    after = set(snapshot(runs))
    assert not files_of("job-1", "sess-1", UPLOADS + KEYFRAMES) & after  # 第一份的影片、關鍵幀不見
    assert not (runs / "uploads/job-1").exists()
    assert files_of("job-1", "sess-1", KEEP) <= after  # 第一份的報告、session 還在
    assert files_of("job-2", "sess-2", UPLOADS + KEYFRAMES + KEEP) <= after  # 第二份自己的都在
    assert second.data["retention"]["deleted"] == len(UPLOADS + KEYFRAMES)


def test_failed_job_leftovers_wait_for_the_next_good_job(env, stations, runs):
    failed = run_job(stations, "job-bad", "sess-bad", fail=True)
    assert job_state(failed.stages) == "failed"
    ret = stage(failed, "retention")
    assert ret.status == "skipped" and ret.error_code == "upstream_failed"

    for rel in files_of("job-bad", "sess-bad", UPLOADS + KEYFRAMES + KEEP):
        set_age(runs / rel, 25 * HOUR)  # 預設 24 小時：過期了
    good = run_job(stations, "job-ok", "sess-ok")
    assert job_state(good.stages) == "done"
    after = set(snapshot(runs))
    assert not files_of("job-bad", "sess-bad", UPLOADS + KEYFRAMES) & after
    assert files_of("job-bad", "sess-bad", KEEP) <= after


def test_default_24h_keeps_yesterdays_young_files(env, stations, runs):
    run_job(stations, "job-23h", "sess-23h")
    for rel in files_of("job-23h", "sess-23h", UPLOADS + KEYFRAMES):
        set_age(runs / rel, 23 * HOUR)
    run_job(stations, "job-now", "sess-now")
    assert files_of("job-23h", "sess-23h", UPLOADS + KEYFRAMES) <= set(snapshot(runs))


@pytest.mark.parametrize("hours", ["0", "1e300"])
def test_bad_retention_setting_fails_only_this_station(env, stations, runs, hours):
    env.setenv("GC_RETENTION_HOURS", hours)
    ctx = run_job(stations, "job-1", "sess-1")
    ret = stage(ctx, "retention")
    assert ret.status == "failed" and ret.error_code == "retention_refused"
    assert job_state(ctx.stages) == "done"  # 不是必要站，工作照樣完成
    assert files_of("job-1", "sess-1", UPLOADS + KEYFRAMES + KEEP) <= set(snapshot(runs))
