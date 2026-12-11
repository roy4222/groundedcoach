"""事件格式（agents/events.py）：欄位和合約 C1 的 ProgressEvent 同一組，seq 連續，不放參數值。"""

from __future__ import annotations

import re

import pytest

from groundedcoach.agents.events import EVENT_KEYS, EventLog, make_error, one_line

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def _sample(log: EventLog) -> None:
    log.emit(step_id="skeleton", step_name="Skeleton", phase="start", state="running")
    log.emit(
        step_id="skeleton",
        step_name="Skeleton",
        phase="progress",
        state="running",
        progress={"current": 2.0, "total": 6},
    )
    log.emit(
        step_id="skeleton",
        step_name="Skeleton",
        phase="mcp_call",
        state="done",
        ms=12,
        kind="tool",
        name="vision_analyze",
        ok=True,
    )
    log.emit(step_id="skeleton", step_name="Skeleton", phase="end", state="done", ms=230)


def test_every_event_has_all_keys_in_contract_order():
    log = EventLog("job-1")
    _sample(log)
    assert [e["seq"] for e in log.events] == [1, 2, 3, 4]
    for e in log.events:
        assert tuple(e) == EVENT_KEYS
        assert e["job_id"] == "job-1"
        assert TS_RE.match(e["ts"]), e["ts"]
    start, progress, call, end = log.events
    assert start["ms"] is None and start["progress"] is None and start["error"] is None
    assert start["kind"] is None and start["name"] is None and start["ok"] is None
    assert start["stub"] is None and end["stub"] is None  # stub 只有 mcp_call 有
    assert call["stub"] is False  # 沒給＝回應沒標 stub＝false（合約預設）
    assert progress["progress"] == {"current": 2, "total": 6}
    assert isinstance(progress["progress"]["current"], int)
    assert (call["kind"], call["name"], call["ok"], call["ms"]) == (
        "tool",
        "vision_analyze",
        True,
        12,
    )
    assert end["ms"] == 230 and end["state"] == "done"


def test_seq_is_shared_with_events_the_api_emits_itself():
    # D1e 自己發的 upload／done 也走同一個 EventLog，seq 才會連續
    log = EventLog("job-2")
    log.emit(step_id="upload", step_name="Upload", phase="end", state="done", ms=5)
    _sample(log)
    log.emit(step_id="done", step_name="Done", phase="end", state="done", ms=400)
    assert [e["seq"] for e in log.events] == list(range(1, 7))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"phase": "start", "state": "running", "ms": 3},  # start 不放 ms
        {"phase": "end", "state": "done"},  # end 一定要 ms
        {"phase": "mcp_call", "state": "done", "ms": 1, "name": "x", "ok": True},  # 缺 kind
        {
            "phase": "mcp_call",
            "state": "done",
            "ms": 1,
            "kind": "sampling",
            "name": "x",
            "ok": True,
        },
        {"phase": "end", "state": "done", "ms": 1, "name": "x"},  # name 只給 mcp_call
        {"phase": "finish", "state": "done", "ms": 1},
        {"phase": "end", "state": "pending", "ms": 1},
        # 合約 C1 的跨欄位規則（contracts/src/job.ts 的 ProgressEvent）
        {"phase": "end", "state": "skipped", "ms": 0, "error": {"code": "x", "message": "y"}},
        {"phase": "end", "state": "done", "ms": 1, "error": {"code": "x", "message": "y"}},
        {"phase": "end", "state": "failed", "ms": 1},  # failed 一定要有 error
        {"phase": "start", "state": "done"},  # start／progress 的 state 是 running
        {"phase": "end", "state": "running", "ms": 1},
        {"phase": "progress", "state": "running"},  # progress 一定要有 progress
        {"phase": "progress", "state": "running", "progress": {"current": 7, "total": 6}},
        {"phase": "progress", "state": "running", "progress": {"current": 0.5, "total": 1}},
        {"phase": "mcp_call", "state": "failed", "ms": 1, "kind": "tool", "name": "x", "ok": True},
        # stub（ROY-727）：只有 mcp_call 有，而且是布林
        {"phase": "end", "state": "done", "ms": 1, "stub": False},
        {"phase": "start", "state": "running", "stub": True},
        {
            "phase": "mcp_call",
            "state": "done",
            "ms": 1,
            "kind": "tool",
            "name": "x",
            "ok": True,
            "stub": "yes",
        },
    ],
)
def test_malformed_events_are_rejected(kwargs):
    log = EventLog("job-3")
    with pytest.raises(ValueError):
        log.emit(step_id="s", step_name="S", **kwargs)
    assert log.events == []  # 擋下的不佔 seq
    log.emit(step_id="s", step_name="S", phase="start", state="running")
    assert log.events[0]["seq"] == 1


def test_listener_gets_a_copy_and_its_errors_do_not_stop_the_job(caplog):
    log = EventLog("job-4")
    got: list[dict] = []

    def mutating(e):
        got.append(e)
        e["state"] = "tampered"

    def broken(e):
        raise RuntimeError("sink is down")

    with log.listen(mutating), log.listen(broken):
        _sample(log)
    assert len(got) == 4
    assert all(e["state"] != "tampered" for e in log.events)
    assert "sink is down" in caplog.text
    # listen 區塊結束後不再收到
    log.emit(step_id="s", step_name="S", phase="start", state="running")
    assert len(got) == 4


def test_error_is_one_line_and_bounded():
    err = make_error("boom", "line one\n  line two\t\tend")
    assert err == {"code": "boom", "message": "line one line two end"}
    long = one_line("x" * 1000)
    assert len(long) == 300 and long.endswith("…")


def test_end_event_carries_error_code():
    log = EventLog("job-5")
    e = log.emit(
        step_id="judge",
        step_name="Judge",
        phase="end",
        state="failed",
        ms=40,
        error={"code": "judge_unavailable", "message": "provider 503\nretry later"},
    )
    assert e["error"] == {"code": "judge_unavailable", "message": "provider 503 retry later"}


def test_events_pass_the_exported_contract():
    """D1d 發的事件拿匯出的合約（job.schema.json 的 ProgressEventList）驗，鍵和跨欄位規則都對得上。"""
    from groundedcoach import contracts

    log = EventLog("job-6")
    log.emit(step_id="upload", step_name="Upload", phase="end", state="done", ms=5)
    _sample(log)
    log.emit(
        step_id="judge",
        step_name="Judge",
        phase="mcp_call",
        state="done",
        ms=3,
        kind="tool",
        name="judge_ask",
        ok=True,
        stub=True,
    )
    assert log.events[-1]["stub"] is True
    assert contracts.validate("ProgressEventList", log.events) == []
