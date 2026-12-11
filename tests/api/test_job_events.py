"""D1e 步驟 2：進度事件落檔與查詢（事件順序、after、run log、步驟清單、trace、影像拒寫）。"""

from __future__ import annotations

import asyncio
import dataclasses
import time
import types
from datetime import datetime, timezone

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import (
    JobRequest,
    JobStore,
    OrchestratorRunner,
    make_event,
    now_iso,
)
from groundedcoach.api.run_log import EventRejected, RunLog
from tests.api.conftest import LiveServer, contract_errors, poll_job, post_job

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
    for e in events:
        assert contract_errors("event", e) == [], e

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
    assert trace == {"job_id": job_id, "total_ms": final["total_ms"], "stages": stages}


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


# ---- 假的流程總管（D1d 的事件格式；D1d 合併後改接真的 run_stations）----


def _ts() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class FakeOrchestrator:
    """照 D1d 票面：事件自己從 seq 1 編；段號 10 的兩站同時跑；有 substep、progress、
    mcp_call、逾時與跳過的站。跑完把報告放進 ctx.report。"""

    def __init__(self, report: dict):
        self.report = report

    async def run_stations(self, ctx, *, stations_dir=None, mode="parallel", on_event=None):
        seq = 0

        def emit(step_id, step_name, phase, state, ms=None, progress=None, error=None, **call):
            nonlocal seq
            seq += 1
            ev = {"seq": seq, "ts": _ts(), "job_id": ctx.job_id, "step_id": step_id,
                  "step_name": step_name, "phase": phase, "state": state, "ms": ms,
                  "progress": progress, "error": error, **call}  # fmt: skip
            on_event(ev)

        async def station(step_id, name, calls):
            emit(step_id, name, "start", "running")
            for c in calls:
                await asyncio.sleep(0.01)
                emit(step_id, name, "mcp_call", "done", ms=10, kind=c[0], name=c[1], ok=c[2])
            emit(step_id, name, "end", "done", ms=20)

        await asyncio.gather(  # 段號 10：兩站同時
            station("standards", "Read standards", [("resource", "gc://standards/rules/x", True)]),
            station("profile", "Read profile", [("tool", "profile_get_policy", True)]),
        )
        emit("ingest", "Check upload", "end", "skipped", ms=0)  # skip_if：只有一則 end
        emit("pose", "Pose", "start", "running")
        emit("pose", "Pose", "mcp_call", "done", ms=30, kind="tool", name="vision_pose", ok=True)
        emit("pose", "Pose", "end", "done", ms=40)
        emit("count", "Count reps", "start", "running")  # substep
        emit("count", "Count reps", "end", "done", ms=5)
        emit("judge", "Ask decision model", "start", "running")
        for i in (1, 2, 3):
            emit("judge", "Ask decision model", "mcp_call", "done", ms=7, kind="tool",
                 name="judge_ask", ok=i != 2)  # fmt: skip
            emit("judge", "Ask decision model", "progress", "running",
                 progress={"current": i, "total": 3})  # fmt: skip
        emit("judge", "Ask decision model", "end", "done", ms=50)
        emit("coach", "Write report", "start", "running")
        emit("coach", "Write report", "end", "timeout", ms=9000)
        emit("verify", "Verify", "start", "running")
        emit("verify", "Verify", "end", "failed", ms=3,
             error={"code": "verifier_down", "message": "verifier unavailable"})  # fmt: skip
        ctx.report = self.report
        return []


def test_fake_orchestrator_events_become_contract_stages(api_settings, tiny_mp4):
    from groundedcoach.api.jobs import _load_fixture

    report = _load_fixture(api_settings.contracts_dir, "report/all_verified.json")
    fake = FakeOrchestrator(report)
    seen_ctx = []

    def make_context(job):
        ctx = types.SimpleNamespace(**dataclasses.asdict(job), report=None)
        seen_ctx.append(ctx)
        return ctx

    runner = OrchestratorRunner(
        "parallel", run_stations=fake.run_stations, make_context=make_context
    )
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4, compare="true").json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()
        rep = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}/report").json()
        health = httpx.get(f"{srv.url}/api/health").json()

    assert health["runner"] == "orchestrator"
    assert seen_ctx[0].options == {"consent_cloud": False, "compare": True}
    # seq 重編：upload 佔 1，總管自己的 seq 接在後面，done 最後
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert events[0]["step_id"] == "upload" and events[-1]["step_id"] == "done"
    for e in events:
        assert contract_errors("event", e) == [], e
    # Q3(a)：總管沒帶 kind、name、ok 的事件補 null；其他欄位原樣
    assert all({"kind", "name", "ok"} <= set(e) for e in events)
    # Q3(b)：跳過的站只有一則 end＋skipped，沒有 start
    assert [(e["phase"], e["state"]) for e in events if e["step_id"] == "ingest"] == [
        ("end", "skipped")
    ]
    # Q3(c)：逾時記 failed＋error.code=timeout（事件和步驟都一樣）
    assert not any(e["state"] == "timeout" for e in events)
    coach_end = next(e for e in events if e["step_id"] == "coach" and e["phase"] == "end")
    assert coach_end["state"] == "failed" and coach_end["ms"] == 9000
    assert coach_end["error"] == {"code": "timeout", "message": "station timed out"}

    assert contract_errors("job_status", final) == []
    by_id = {s["id"]: s for s in final["stages"]}
    assert list(by_id)[:3] == ["upload", "standards", "profile"]
    assert by_id["standards"]["tool_calls"] == [
        {"kind": "resource", "name": "gc://standards/rules/x", "ms": 10, "ok": True, "stub": False}
    ]
    assert by_id["standards"]["mcp_tool"] is None  # 只讀了 resource，沒有呼叫 tool
    assert by_id["ingest"]["state"] == "skipped"
    assert by_id["pose"]["mcp_tool"] == "vision_pose"
    assert by_id["judge"]["progress"] == {"current": 3, "total": 3}
    assert [c["ok"] for c in by_id["judge"]["tool_calls"]] == [True, False, True]
    assert by_id["coach"]["state"] == "failed"  # 合約沒有 timeout：failed＋error.code
    assert by_id["coach"]["error"] == {"code": "timeout", "message": "station timed out"}
    assert by_id["verify"]["error"]["code"] == "verifier_down"
    assert final["state"] == "done"  # 總管有交出報告（65 報告保底）就算完成
    assert rep["trace"]["stages"] == final["stages"]


# ---- C1 審查 Q3(d)：job failed 時不能還有 running 的站 ----


def test_failed_job_has_no_running_stage_and_drops_late_events(api_settings, tiny_mp4):
    class Boom(Exception):
        code, message = "pose_failed", "no person found"

    async def run_stations(ctx, *, mode, on_event=None):
        def ev(step_id, phase, state):
            return {"seq": 1, "ts": _ts(), "job_id": ctx.job_id, "step_id": step_id,
                    "step_name": step_id.title(), "phase": phase, "state": state, "ms": None,
                    "progress": None, "error": None}  # fmt: skip

        async def straggler():  # 總管丟錯後還沒收掉的站，晚一點才發事件
            await asyncio.sleep(0.2)
            on_event(ev("late", "start", "running"))

        on_event(ev("standards", "start", "running"))
        on_event(ev("pose", "start", "running"))
        ctx.straggler = asyncio.create_task(straggler())
        raise Boom()

    def make_context(job):
        return types.SimpleNamespace(job_id=job.job_id, report=None)

    runner = OrchestratorRunner(run_stations=run_stations, make_context=make_context)
    with LiveServer(create_app(api_settings, runner=runner)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        time.sleep(0.4)  # 等晚到的事件
        again = httpx.get(f"{srv.url}/api/jobs/{job_id}").json()
        events = httpx.get(f"{srv.url}/api/jobs/{job_id}/events").json()

    assert final["state"] == "failed"
    assert final["error"] == {"code": "pose_failed", "message": "no person found"}
    assert again == final  # 晚到的事件沒有改到快照
    states = {s["id"]: s["state"] for s in final["stages"]}
    assert states == {"upload": "done", "standards": "failed", "pose": "failed"}
    assert "running" not in states.values() and "pending" not in states.values()
    assert all(s["error"] == final["error"] for s in final["stages"] if s["id"] != "upload")
    assert events[-1]["step_id"] == "done" and events[-1]["state"] == "failed"
    assert "late" not in {e["step_id"] for e in events}
    assert contract_errors("job_status", final) == []


def test_finish_twice_writes_one_done(tmp_path):
    store = JobStore(tmp_path)
    store.create(JobRequest("job_y", "s_y", "demo", "bicep_curl", "en", "uploads/job_y/source",
                            now_iso()))  # fmt: skip
    first = store.finish("job_y", "failed", error={"code": "interrupted", "message": "x"})
    second = store.finish("job_y", "failed", error={"code": "other", "message": "y"})
    assert second == first
    assert [e["step_id"] for e in store.events("job_y")] == ["done"]
