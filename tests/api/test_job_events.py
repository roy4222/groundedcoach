"""D1e 步驟 2：進度事件落檔與查詢（事件順序、after、run log、步驟清單、trace、影像拒寫）。"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import time

import httpx
import pytest
from fastmcp import Client

from groundedcoach.agents import McpCaller
from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import (
    JobRequest,
    JobStore,
    OrchestratorRunner,
    make_event,
    now_iso,
)
from groundedcoach.api.run_log import EventRejected, RunLog
from tests.agents.conftest import ServerProbe, make_server, station_source
from tests.api import fake_report_store
from tests.api.conftest import (
    LiveServer,
    contract_errors,
    needs_zod,
    poll_job,
    post_job,
    zod_errors,
)

FIXTURE_STEPS = ["standards", "pose", "count", "judge", "coach", "verify", "persist"]


def _poll_events(url: str, job_id: str, timeout: float = 15) -> tuple[list[dict], list[int]]:
    """用 after=<上次的 seq> 一路輪詢到 done；回全部事件和每次拿到幾則。"""
    events, batches, after = [], [], 0
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = httpx.get(f"{url}/api/jobs/{job_id}/events", params={"after": after}, timeout=5)
        assert r.status_code == 200, r.text
        new = r.json()
        assert all(e["seq"] > after for e in new)
        if new:
            batches.append(len(new))
            events += new
            after = new[-1]["seq"]
            if new[-1]["step_id"] == "done":
                return events, batches
        time.sleep(0.02)
    raise AssertionError(f"no done event: {events[-3:]}")


# ---- 7：upload 第一、每站 start／end 各一、done 最後、after 只回新的 ----


def test_events_in_order_and_after_returns_only_new(api_settings, tiny_mp4):
    slow = dataclasses.replace(api_settings, fixture_delay_ms=10)
    with LiveServer(create_app(slow)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        events, batches = _poll_events(srv.url, job_id)
        full = httpx.get(f"{srv.url}/api/jobs/{job_id}/events", params={"after": 0}).json()
        last = events[-1]["seq"]
        assert httpx.get(f"{srv.url}/api/jobs/{job_id}/events?after={last}").json() == []
        mid = httpx.get(f"{srv.url}/api/jobs/{job_id}/events?after=5").json()
        bad = httpx.get(f"{srv.url}/api/jobs/{job_id}/events?after=-1")

    assert len(batches) > 1  # 真的是一路輪詢看到中間的事件，不是只看最後
    assert events == full
    assert [e["seq"] for e in mid] == list(range(6, last + 1))
    assert bad.status_code == 400
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert contract_errors("event_list", events) == []
    # ROY-727：stub 只有 mcp_call 有值（fixture runner 全是假站 → true），其他 phase 是 null
    assert {e["stub"] for e in events if e["phase"] == "mcp_call"} == {True}
    assert all(e["stub"] is None for e in events if e["phase"] != "mcp_call")

    first, final = events[0], events[-1]
    assert (first["step_id"], first["phase"], first["state"]) == ("upload", "end", "done")
    assert isinstance(first["ms"], int)
    assert (final["step_id"], final["phase"], final["state"]) == ("done", "end", "done")
    assert final["ms"] is not None
    middle = events[1:-1]
    assert [e["step_id"] for e in middle if e["phase"] == "start"] == FIXTURE_STEPS
    assert [e["step_id"] for e in middle if e["phase"] == "end"] == FIXTURE_STEPS
    for e in middle:
        if e["phase"] == "end":
            assert e["state"] == "done" and isinstance(e["ms"], int)
        if e["phase"] == "start":
            assert e["ms"] is None
    assert any(e["phase"] == "mcp_call" for e in middle)
    assert any(e["phase"] == "progress" for e in middle)
    for e in events:  # C1 審查 Q3(a)：非 mcp_call 的 kind、name、ok 填 null，鍵一定在
        if e["phase"] != "mcp_call":
            assert (e["kind"], e["name"], e["ok"]) == (None, None, None), e


# ---- 8：run log 行數＝API 事件數；10 的後半：正常流程 grep 不到 data:image ----


def test_run_log_file_matches_api_and_has_no_images(api_settings, tiny_mp4):
    with LiveServer(create_app(api_settings)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        poll_job(srv.url, job_id)
        api_events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()
    path = api_settings.runs_dir / "jobs" / f"{job_id}.events.jsonl"
    text = path.read_text(encoding="utf-8")
    assert len(text.splitlines()) == len(api_events)
    assert "data:image" not in text and "base64," not in text

    # 換一個 app（同一個 runs 資料夾）事件還查得到；子程序重啟在 test_api_shell
    with LiveServer(create_app(api_settings)) as srv2:
        again = httpx.get(f"{srv2.url}/api/jobs/{job_id}/events").json()
    assert again == api_events


# ---- 9：步驟清單的欄位、報告的 trace 和步驟清單一致 ----


def test_stage_snapshot_and_report_trace(api_settings, tiny_mp4):
    with LiveServer(create_app(api_settings)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        report = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}/report").json()

    stages = final["stages"]
    assert [s["id"] for s in stages] == ["upload", *FIXTURE_STEPS]
    for s in stages:
        assert s["name"]["en"] and s["state"] == "done" and isinstance(s["ms"], int)
        assert s["started_at"]
        for call in s["tool_calls"]:
            assert set(call) == {"kind", "name", "ms", "ok", "stub"}
            assert call["ok"] is True and call["stub"] is True  # fixture runner 全是假的
    assert stages[0]["started_at"] == final["created_at"]
    judge = next(s for s in stages if s["id"] == "judge")
    n_reps = len(report["reps"])
    assert judge["progress"] == {"current": n_reps, "total": n_reps}
    assert len(judge["tool_calls"]) == n_reps
    assert judge["mcp_tool"] == "fixture_judge"

    trace = report["trace"]
    # 只比 D1e 負責的鍵；別的模組往 trace 加鍵不算錯
    assert (trace["job_id"], trace["total_ms"]) == (job_id, final["total_ms"])
    assert trace["stages"] == stages


# ---- 10：事件乾淨（先紅後綠）----


@pytest.mark.parametrize(
    "bad",
    [
        {"error": {"code": "x", "message": "data:image/png;base64,iVBORw0KGgo="}},
        {"note": "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'/>"},
        {"progress": {"current": 1, "total": 2, "frames": ["data:image/jpeg,abc"]}},
    ],
)
def test_event_with_image_is_rejected(tmp_path, bad):
    log = RunLog(tmp_path)
    ev = {**make_event("job_x", "pose", "Pose", "end", "done", ms=3), **bad, "seq": 1}
    with pytest.raises(EventRejected, match="image"):
        log.append("job_x", ev)
    assert not log.path("job_x").exists()


def test_store_drops_image_event_without_consuming_seq(tmp_path, capsys):
    store = JobStore(tmp_path)
    req = JobRequest("job_x", "s_x", "demo", "bicep_curl", "en", "uploads/job_x/source.mp4",
                     now_iso())  # fmt: skip
    store.create(req)
    assert store.on_event("job_x", make_event("job_x", "upload", "Upload", "end", "done", ms=1))
    bad = make_event("job_x", "pose", "Pose", "start", "running")
    bad["step_name"] = "data:image/png;base64,AAAA"
    assert store.on_event("job_x", bad) is None
    assert "event rejected for job_x" in capsys.readouterr().err
    ok = store.on_event("job_x", make_event("job_x", "pose", "Pose", "start", "running"))
    assert ok["seq"] == 2
    lines = store.run_log.path("job_x").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and "data:image" not in "".join(lines)
    assert [s["id"] for s in store.get("job_x")["stages"]] == ["upload", "pose"]


# ---- 接真的流程總管（D1d run_stations）：暫存資料夾放站檔，MCP 走真的 FastMCP ----


@pytest.fixture
def stations(tmp_path):
    d = tmp_path / "stations"
    d.mkdir()

    def write(filename: str, body: str, **kw) -> None:
        name = filename.removesuffix(".py").split("_", 1)[1]
        (d / filename).write_text(station_source(name, body, **kw), encoding="utf-8")

    write.dir = d
    return write


def _open_mcp(probe: ServerProbe):
    """D1f 的 groundedcoach.agents.runner.open_mcp 同一個形狀：進去後給 McpCaller。"""

    @contextlib.asynccontextmanager
    async def open_mcp(job):
        async with Client(make_server(probe)) as client:
            yield McpCaller(client, job_id=job.job_id)

    return open_mcp


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_real_orchestrator_events_become_contract_stages(api_settings, tiny_mp4, stations, mode):
    report = json.loads(
        (api_settings.contracts_dir / "fixtures/report/all_verified.json").read_text("utf-8")
    )
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "profile"})',
             display="Read profile")  # fmt: skip
    stations("10_standards.py", 'await ctx.mcp.read_resource("rules://bicep_curl")',
             display="Read standards")  # fmt: skip
    stations("20_ingest.py", "pass", display="Check upload",
             extra="def skip_if(self, ctx):\n    return True")  # fmt: skip
    stations("30_vision.py", """
        with ctx.substep("pose", "Pose"):
            await ctx.mcp.call_tool("slow_read", {"tag": "pose"})
        with ctx.substep("count", "Count reps"):
            pass
    """, display="Vision")  # fmt: skip
    stations("40_judge.py", """
        for i in range(1, 4):
            await ctx.mcp.call_tool("slow_read", {"tag": f"rep{i}"})
            ctx.progress(i, 3)
    """, display="Ask decision model")  # fmt: skip
    stations("50_coach.py", "import asyncio\nawait asyncio.sleep(5)", display="Write report",
             required=False, extra="timeout_s = 0.2")  # fmt: skip
    stations("65_report.py", f"import json\nctx.report.update(json.loads({json.dumps(report)!r}))",
             display="Report fallback")  # fmt: skip
    stations("70_persist.py", 'raise StationError("persist_down", "store unavailable")',
             display="Save", required=False)  # fmt: skip
    probe = ServerProbe()
    runner = OrchestratorRunner(stations_dir=stations.dir, mode=mode, open_mcp=_open_mcp(probe))

    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4, compare="true").json()["job_id"]
        events, batches = _poll_events(srv.url, job_id)
        final = httpx.get(f"{srv.url}/api/jobs/{job_id}").json()
        rep = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}/report").json()
        health = httpx.get(f"{srv.url}/api/health").json()

    assert health["runner"] == "orchestrator"
    assert set(probe.job_ids) == {job_id}  # 每次 MCP 呼叫都帶這個 job_id（經真的 MCP 協定）
    assert len(batches) > 1  # 一路輪詢看到中間的事件
    # seq：upload 佔 1，總管的事件接著編，done 最後
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[0]["step_id"] == "upload" and events[-1]["step_id"] == "done"
    for e in events:
        assert contract_errors("event", e) == [], e
    # Q3(b)：跳過的站只有一則 end＋skipped
    assert [(e["phase"], e["state"]) for e in events if e["step_id"] == "ingest"] == [
        ("end", "skipped")
    ]
    # Q3(c)：總管發的 timeout 落檔成 failed＋error.code=timeout
    assert not any(e["state"] == "timeout" for e in events)
    coach_end = next(e for e in events if e["step_id"] == "coach" and e["phase"] == "end")
    assert coach_end["state"] == "failed" and coach_end["error"]["code"] == "timeout"
    # 每站 start／end 各一（跳過的站只有 end）
    for step in ("profile", "standards", "vision", "pose", "count", "judge", "coach", "report"):
        phases = [e["phase"] for e in events if e["step_id"] == step]
        assert phases.count("start") == 1 and phases.count("end") == 1, (step, phases)

    assert final["state"] == "done"  # 失敗的只有非必要的站
    # PM 12/11（ab7634f7 下的回覆）：done 時不能有 running／pending；非必要站失敗記 failed
    assert {s["state"] for s in final["stages"]} == {"done", "failed", "skipped"}
    assert contract_errors("job_status", final) == []
    by_id = {s["id"]: s for s in final["stages"]}
    assert list(by_id)[0] == "upload"
    assert set(list(by_id)[1:3]) == {"profile", "standards"}
    assert list(by_id)[3:] == ["ingest", "vision", "pose", "count", "judge", "coach", "report",
                               "persist"]  # fmt: skip
    assert by_id["standards"]["tool_calls"][0]["kind"] == "resource"
    assert by_id["standards"]["mcp_tool"] is None
    assert by_id["profile"]["mcp_tool"] == "slow_read"
    assert by_id["ingest"]["state"] == "skipped"
    assert [c["name"] for c in by_id["pose"]["tool_calls"]] == ["slow_read"]
    assert by_id["count"]["state"] == "done" and by_id["count"]["tool_calls"] == []
    assert by_id["judge"]["progress"] == {"current": 3, "total": 3}
    assert len(by_id["judge"]["tool_calls"]) == 3
    assert all(c["ok"] and c["stub"] is False for c in by_id["judge"]["tool_calls"])
    assert by_id["coach"]["state"] == "failed" and by_id["coach"]["error"]["code"] == "timeout"
    assert by_id["persist"]["error"] == {"code": "persist_down", "message": "store unavailable"}
    assert rep["trace"]["stages"] == final["stages"]
    assert contract_errors("report", rep) == []


# ---- C1 審查 Q3(d)：job failed 時不能還有 running 的站 ----


def test_required_station_failure_fails_job_without_running_stages(api_settings, tiny_mp4,
                                                                   stations):  # fmt: skip
    stations("10_pose.py", 'raise StationError("pose_failed", "no person found\\nsecond line")',
             display="Pose")  # fmt: skip
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "p"})',
             display="Read profile")  # fmt: skip
    stations("30_judge.py", "pass", display="Ask decision model")
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()

    assert final["state"] == "failed"
    assert final["error"] == {"code": "pose_failed", "message": "no person found second line"}
    assert final["session_id"] is None
    states = {s["id"]: s["state"] for s in final["stages"]}
    assert states == {"upload": "done", "pose": "failed", "profile": "done", "judge": "skipped"}
    judge = next(s for s in final["stages"] if s["id"] == "judge")
    assert judge["error"] is None  # 合約：只有 failed 有 error；D1d 給的 upstream_failed 不落
    judge_end = next(e for e in events if e["step_id"] == "judge")
    assert (judge_end["phase"], judge_end["state"], judge_end["error"]) == ("end", "skipped", None)
    pose = next(s for s in final["stages"] if s["id"] == "pose")
    assert pose["ms"] is not None and pose["started_at"]  # failed 的站要有 ms、started_at
    assert contract_errors("job_status", final) == []
    assert events[-1]["step_id"] == "done" and events[-1]["state"] == "failed"
    assert events[-1]["error"] == final["error"]


def test_orchestrator_without_report_fails_with_no_report(api_settings, tiny_mp4, stations):
    """站都跑完但沒有人填報告：job 標 failed（no_report），不會假裝完成。

    站清單用暫存資料夾，不依賴 agents/stations/ 裡現在有哪些站（別的票會一直加）。
    """
    stations("10_noop.py", "pass", display="No-op")
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()
    assert final["state"] == "failed" and final["error"]["code"] == "no_report"
    assert events[0]["step_id"] == "upload" and events[-1]["step_id"] == "done"
    assert [e["phase"] for e in events if e["step_id"] == "noop"] == ["start", "end"]


def test_orchestrator_runner_from_settings(api_settings):
    """GC_API_RUNNER=orchestrator 時 app 用 OrchestratorRunner（預設站資料夾；不跑 job、不看有哪些站）。"""
    settings = dataclasses.replace(api_settings, runner="orchestrator")
    app = create_app(settings)
    assert isinstance(app.state.runner, OrchestratorRunner)
    assert app.state.runner.stations_dir is None  # 交給 D1d 用預設的 agents/stations/
    with LiveServer(app) as srv:
        assert httpx.get(srv.url + "/api/health").json()["runner"] == "orchestrator"


def test_late_event_after_finish_is_dropped(tmp_path, capsys):
    store = JobStore(tmp_path)
    store.create(JobRequest("job_z", "s_z", "demo", "bicep_curl", "en", "uploads/job_z/source",
                            now_iso()))  # fmt: skip
    store.on_event("job_z", make_event("job_z", "pose", "Pose", "start", "running"))
    store.finish("job_z", "failed", error={"code": "pose_failed", "message": "x"})
    assert store.on_event("job_z", make_event("job_z", "late", "Late", "start", "running")) is None
    assert "late event dropped" in capsys.readouterr().err
    # 收尾替還在跑的 pose 補一則 end（failed），再寫 done
    assert [(e["step_id"], e["phase"], e["state"]) for e in store.events("job_z")] == [
        ("pose", "start", "running"),
        ("pose", "end", "failed"),
        ("done", "end", "failed"),
    ]
    assert [s["state"] for s in store.get("job_z")["stages"]] == ["failed"]


def test_finish_twice_writes_one_done(tmp_path):
    store = JobStore(tmp_path)
    store.create(JobRequest("job_y", "s_y", "demo", "bicep_curl", "en", "uploads/job_y/source",
                            now_iso()))  # fmt: skip
    first = store.finish("job_y", "failed", error={"code": "interrupted", "message": "x"})
    second = store.finish("job_y", "failed", error={"code": "other", "message": "y"})
    assert second == first
    assert [e["step_id"] for e in store.events("job_y")] == ["done"]


# ---- 用合約正本的 Zod 驗（含跨欄位規則；JSON Schema 驗不到的那些）----


@needs_zod
def test_fixture_flow_passes_zod_contract(api_settings, tiny_mp4, tmp_path):
    slow = dataclasses.replace(api_settings, fixture_delay_ms=10)
    with LiveServer(create_app(slow)) as srv:
        created = post_job(srv.url, tiny_mp4).json()
        snaps = poll_job(srv.url, created["job_id"])
        events = httpx.get(f"{srv.url}/api/jobs/{created['job_id']}/events").json()
        after5 = httpx.get(f"{srv.url}/api/jobs/{created['job_id']}/events?after=5").json()
        err400 = post_job(srv.url, tiny_mp4, exercise=None).json()
        err404 = httpx.get(f"{srv.url}/api/jobs/job_nope").json()
        report = httpx.get(f"{srv.url}/api/sessions/{snaps[-1]['session_id']}/report").json()
    out = tmp_path / "zod"
    assert len(snaps) > 2
    checks = [("JobCreated", created), ("ProgressEventList", events),
              ("ProgressEventList", after5), ("ErrorResponse", err400),
              ("ErrorResponse", err404), ("job_status", snaps[0]),
              ("job_status", snaps[len(snaps) // 2]), ("job_status", snaps[-1]),
              ("report", report)]  # fmt: skip
    for name, obj in checks:
        assert zod_errors(name, obj, out) == [], name


@needs_zod
def test_required_failure_passes_zod_contract(api_settings, tiny_mp4, stations, tmp_path):
    stations("10_pose.py", 'raise StationError("pose_failed", "no person found")')
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "p"})')
    stations("30_judge.py", "pass")  # 上游失敗 → skipped
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()
    assert final["state"] == "failed"
    assert zod_errors("job_status", final, tmp_path / "zod") == []
    assert zod_errors("ProgressEventList", events, tmp_path / "zod") == []


@needs_zod
def test_optional_failure_done_job_passes_zod_contract(api_settings, tiny_mp4, stations, tmp_path):
    report = json.loads(
        (api_settings.contracts_dir / "fixtures/report/all_verified.json").read_text("utf-8")
    )
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "p"})')
    stations("65_report.py", f"import json\nctx.report.update(json.loads({json.dumps(report)!r}))")
    stations("70_persist.py", 'raise StationError("persist_down", "store unavailable")',
             required=False)  # fmt: skip
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
    # 語意照 PM 決定：job done、非必要站 failed、沒有 running／pending（這幾條現在就要過）
    assert final["state"] == "done"
    assert {s["id"]: s["state"] for s in final["stages"]}["persist"] == "failed"
    assert not {s["state"] for s in final["stages"]} & {"running", "pending"}
    # 合約（contracts/api.md §1）：done 時失敗的非必要站記 failed，Zod 要過
    assert zod_errors("job_status", final, tmp_path / "zod") == []


# ---- 收尾防呆：done 時沒收到 end 的站、done 沒報告、run log 半行、mcp_call 的 stub ----


def _store_with_job(runs_dir, job_id: str = "job_w") -> JobStore:
    store = JobStore(runs_dir)
    sid = "s_" + job_id.removeprefix("job_")
    store.create(JobRequest(job_id, sid, "demo", "bicep_curl", "en", f"uploads/{job_id}/source",
                            now_iso()))  # fmt: skip
    return store


@needs_zod
def test_done_closes_stage_without_end_and_trace_matches(api_settings, tmp_path):
    report = json.loads(
        (api_settings.contracts_dir / "fixtures/report/all_verified.json").read_text("utf-8")
    )
    store = _store_with_job(tmp_path / "runs")
    store.on_event("job_w", make_event("job_w", "upload", "Upload", "end", "done", ms=1))
    store.on_event("job_w", make_event("job_w", "coach", "Coach", "start", "running"))  # end 沒到
    final = store.finish("job_w", "done", report=report)
    assert final["state"] == "done" and final["session_id"] == "s_w"
    coach = next(s for s in final["stages"] if s["id"] == "coach")
    assert coach["state"] == "failed" and coach["error"]["code"] == "internal"
    assert coach["ms"] is not None
    assert zod_errors("job_status", final, tmp_path / "zod") == []
    assert store.report("s_w")["trace"]["stages"] == final["stages"]  # trace 和步驟清單一致


def test_done_without_report_becomes_failed_no_report(tmp_path):
    store = _store_with_job(tmp_path)
    final = store.finish("job_w", "done")
    assert final["state"] == "failed" and final["session_id"] is None
    assert final["error"]["code"] == "no_report"
    assert contract_errors("job_status", final) == []
    assert "job_w" not in store._seq  # 收尾後不留 seq 快取


def test_truncated_run_log_line_is_skipped_and_restart_still_works(tmp_path, capsys):
    store = _store_with_job(tmp_path)
    store.on_event("job_w", make_event("job_w", "upload", "Upload", "end", "done", ms=1))
    store.on_event("job_w", make_event("job_w", "pose", "Pose", "start", "running"))
    with open(store.run_log.path("job_w"), "ab") as f:
        f.write('{"seq":3,"step_name":"姿'.encode()[:-1])  # 寫到一半當機：連中文字都切一半

    fresh = JobStore(tmp_path)  # 重啟
    assert fresh.recover_interrupted() == ["job_w"]
    events = fresh.events("job_w")
    assert [e["seq"] for e in events] == [1, 2, 3, 4]  # 半行不佔 seq
    assert [(e["step_id"], e["phase"]) for e in events[2:]] == [("pose", "end"), ("done", "end")]
    assert all(e["error"]["code"] == "interrupted" for e in events[2:])
    assert "unreadable line skipped" in capsys.readouterr().err
    assert fresh.get("job_w")["state"] == "failed"


def test_mcp_call_event_stub_goes_to_tool_calls(tmp_path):
    store = _store_with_job(tmp_path)
    for stub in (True, None):
        ev = make_event("job_w", "pose", "Pose", "mcp_call", "done", ms=3, kind="tool",
                        name="vision_pose", ok=True)  # fmt: skip
        if stub is not None:
            ev["stub"] = stub  # D1d 從 MCP 回應 meta 帶進來（PM 12/11）
        store.on_event("job_w", ev)
    calls = store.get("job_w")["stages"][0]["tool_calls"]
    assert [c["stub"] for c in calls] == [True, False]
    # 落檔的事件也照合約帶布林：沒帶 stub 的 mcp_call 補 false（真站），不是 null（ROY-727）
    logged = [e["stub"] for e in store.run_log.read("job_w") if e["phase"] == "mcp_call"]
    assert logged == [True, False]


@needs_zod
def test_end_event_with_image_is_dropped_but_done_job_passes_zod(
    api_settings, tiny_mp4, stations, tmp_path
):
    """某站的 end 帶 data:image 被拒寫：job 照樣 done，但那站不能停在 running（合約 C1c）。"""
    report = json.loads(
        (api_settings.contracts_dir / "fixtures/report/all_verified.json").read_text("utf-8")
    )
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "p"})')
    stations("65_report.py", f"import json\nctx.report.update(json.loads({json.dumps(report)!r}))")
    stations("70_persist.py", 'raise StationError("persist_down", "data:image/png;base64,AAAA")',
             required=False)  # fmt: skip
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()
    assert final["state"] == "done"
    persist = next(s for s in final["stages"] if s["id"] == "persist")
    assert persist["state"] == "failed" and persist["error"]["code"] == "internal"
    assert zod_errors("job_status", final, tmp_path / "zod") == []
    # 事件流：被拒的那則換成收尾補的 end（failed），每站 start、end 各一則
    persist_phases = [e["phase"] for e in events if e["step_id"] == "persist"]
    assert persist_phases == ["start", "end"]
    assert zod_errors("ProgressEventList", events, tmp_path / "zod") == []
    log = (api_settings.runs_dir / "jobs" / f"{job_id}.events.jsonl").read_text("utf-8")
    assert "data:image" not in log


def test_saved_report_user_id_is_the_uploader(api_settings, tiny_mp4, stations, tmp_path):
    """站回的報告帶別人的 user_id（例：合約範例的 demo-user）：存下來的要換成上傳的人。"""
    report = json.loads(
        (api_settings.contracts_dir / "fixtures/report/all_verified.json").read_text("utf-8")
    )
    assert report["user_id"] != "demo"  # 前提：範例報告不是這個使用者的
    stations("10_profile.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "p"})')
    stations("65_report.py", f"import json\nctx.report.update(json.loads({json.dumps(report)!r}))")
    runner = OrchestratorRunner(stations_dir=stations.dir, open_mcp=_open_mcp(ServerProbe()))
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]  # user_id=demo
        final = poll_job(srv.url, job_id)[-1]
        rep = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}/report")
    assert final["state"] == "done", final["error"]
    assert rep.status_code == 200 and rep.json()["user_id"] == "demo"
    if fake_report_store.is_active():  # 替身看得到存檔呼叫：參數和內容都是上傳的人
        assert fake_report_store.calls == [("demo", final["session_id"])]
