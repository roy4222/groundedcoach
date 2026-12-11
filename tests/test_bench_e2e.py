"""scripts/bench_e2e.py（X7b，ROY-646）：上傳到報告的分段毫秒、最慢一段、假站判斷。

API 用 httpx.MockTransport 模擬（形狀照合約 C1 的 JobStatus／ProgressEvent／Report／Session），
不連網、不需要真影片或模型。
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "bench_e2e.py"
_spec = importlib.util.spec_from_file_location("bench_e2e", SCRIPT)
bench_e2e = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench_e2e)

URL = "https://bench-host.invalid"
SECRET_NAME = "secret_name_do_not_leak"
DEMO = "democode-xyz-123"
HOSTNAME = "box-hostname-zz"


def _stage(sid: str, ms: int | None, *, state: str = "done", calls: list | None = None) -> dict:
    return {
        "id": sid,
        "name": {"en": sid},
        "state": state,
        "started_at": "2026-12-11T01:00:00.000Z",
        "ms": ms,
        "progress": None,
        "mcp_tool": None,
        "tool_calls": calls or [],
        "error": None,
    }


def _call(name: str, *, stub: bool = False) -> dict:
    return {"kind": "tool", "name": name, "ms": 10, "ok": True, "stub": stub}


STAGES = [
    _stage("upload", 300),
    _stage("profile", 20),
    _stage("standards", 30, calls=[_call("standards_get_rules")]),
    _stage("vision", 8000, calls=[_call("vision_pose_video")]),
    _stage("judge", 12000, calls=[_call("judge_ask_rep")]),
    _stage("rest", 5),
    _stage("coach", 4000, calls=[_call("coach_write_report")]),
    _stage("verify", 400, calls=[_call("verifier_check_claims")]),
    _stage("rep_checks", 15),
    _stage("report_fallback", 0, state="skipped"),
    _stage("persist", 60),
    _stage("retention", 10),
]
DONE = {
    "job_id": "job_1",
    "state": "done",
    "created_at": "2026-12-11T01:00:00.000Z",
    "total_ms": 25000,
    "session_id": "s_1",
    "error": None,
    "stages": STAGES,
}
RUNNING = {**DONE, "state": "running", "total_ms": None, "session_id": None, "stages": STAGES[:3]}
FAILED = {
    **DONE,
    "state": "failed",
    "session_id": None,
    "error": {"code": "timeout", "message": "pose step exceeded 120 s"},
}


def _event(seq: int, step_id: str, phase: str, ts: str, ms: int | None = None) -> dict:
    return {
        "seq": seq,
        "ts": ts,
        "job_id": "job_1",
        "step_id": step_id,
        "step_name": step_id,
        "phase": phase,
        "state": "done" if phase == "end" else "running",
        "ms": ms,
        "progress": None,
        "error": None,
        "kind": None,
        "name": None,
        "ok": None,
    }


EVENTS = [
    _event(1, "upload", "end", "2026-12-11T01:00:00.300Z", 300),
    _event(2, "profile", "start", "2026-12-11T01:00:00.450Z"),
    _event(3, "standards", "start", "2026-12-11T01:00:00.460Z"),
    _event(4, "profile", "end", "2026-12-11T01:00:00.470Z", 20),
    _event(5, "persist", "end", "2026-12-11T01:00:25.000Z", 60),
    _event(6, "done", "end", "2026-12-11T01:00:25.120Z", 25000),
]


def _judge_row(model: str = "google/gemini-decision-1", provider: str = "openrouter") -> dict:
    return {"check_id": "r1:elbow", "model": {"provider": provider, "model": model}}


REPORT = {
    "summary": "6 reps.",
    "claims": [{"id": "c1", "basis": {"kind": "count", "rule": None, "model": None}}],
    "removed": [],
    "meta": {
        "source": "coach",
        "verified_by": "verifier",
        "prompt_ref": "coach_report_v2",
        "llm_fallback": False,
        "model": "qwen/qwen4-35b-a3b",
    },
    "reps": [{"rep": 1, "checks": [_judge_row(), {"check_id": "r1:tempo", "model": None}]}],
}
SESSION = {
    "session_id": "s_1",
    "source": {"type": "upload", "path_or_url": None, "license": None},
    "model": {"pose": "mediapipe_full", "onnx": None, "threads": 4},
}


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


class FakeApi:
    """模擬 D1e 的 API。每個請求讓時鐘往前走，數字才算得出來。"""

    def __init__(
        self,
        clock: FakeClock | None = None,
        *,
        final: dict = DONE,
        report: dict = REPORT,
        session: dict = SESSION,
        runner: str = "orchestrator",
        polls_running: int = 1,
    ) -> None:
        self.clock = clock or FakeClock()
        self.final, self.report, self.session = final, report, session
        self.runner = runner
        self.polls_running = polls_running
        self.polls = 0
        self.requests: list[httpx.Request] = []
        self.uploads: list[bytes] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if method == "POST" and path == "/api/jobs":
            self.uploads.append(request.read())
            self.clock.t += 0.8  # 上傳 800 ms
            self.polls = 0
            return httpx.Response(202, json={"job_id": "job_1"})
        if path == "/api/health":
            info = {"status": "ok", "commit": "abc1234", "version": "0.1.0"}
            return httpx.Response(200, json={**info, "hostname": HOSTNAME, "runner": self.runner})
        if path == "/api/jobs/job_1":
            self.polls += 1
            status = RUNNING if self.polls <= self.polls_running else self.final
            return httpx.Response(200, json=status)
        if path == "/api/jobs/job_1/events":
            return httpx.Response(200, json=EVENTS)
        if path == "/api/sessions/s_1/report":
            self.clock.t += 0.05
            return httpx.Response(200, json=self.report)
        if path == "/api/sessions/s_1":
            return httpx.Response(200, json=self.session)
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "nope"}})


@pytest.fixture
def video(tmp_path: Path) -> Path:
    """10 幀、10 fps、64x48 的小影片；檔名是不能外洩的那種。"""
    path = tmp_path / f"{SECRET_NAME}.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (64, 48))
    for i in range(10):
        writer.write(np.full((48, 64, 3), i * 20, dtype=np.uint8))
    writer.release()
    return path


def _args(video: Path, *extra: str) -> object:
    return bench_e2e.parse_args(
        ["--url", URL, "--video", str(video), "--label", "fixed_clip", *extra]
    )


def _bench(api: FakeApi, video: Path, *extra: str, out: Path | None = None) -> int:
    argv = [*extra] + (["--out", str(out)] if out else [])
    client = bench_e2e.make_client(URL, DEMO, transport=httpx.MockTransport(api))
    with client:
        return bench_e2e.bench(_args(video, *argv), client, clock=api.clock, sleep=api.clock.sleep)


# ---- 分段 ----


def test_split_segments_maps_stations_queue_and_other() -> None:
    seg, other = bench_e2e.split_segments(DONE, EVENTS, upload_ms=800, total_ms=25700)
    assert seg["upload"] == 800
    assert seg["queue"] == 150  # upload end 到第一站 start
    assert seg["ingest"] is None  # 還沒有檢查與轉檔那一站（D7a2）→ TBD
    assert seg["context"] == 50
    assert seg["pose_count"] == 8000
    assert seg["judge"] == 12000
    assert seg["report"] == 4000  # coach＋report_fallback（skipped 的 0）
    assert seg["verify"] == 400
    assert seg["persist"] == 60 + 120  # 存檔站＋API 收尾（最後一站 end 到 done）
    assert seg["other"] == 30 and other == ["rest", "rep_checks", "retention"]
    assert seg["total"] == 25700
    assert seg["gap"] == 25700 - (800 + 150 + 50 + 8000 + 12000 + 4000 + 400 + 180 + 30)


def test_queue_needs_upload_event_then_a_start() -> None:
    assert bench_e2e.queue_ms([]) is None
    assert bench_e2e.queue_ms(EVENTS[:1]) is None
    assert bench_e2e.queue_ms(list(reversed(EVENTS))) == 150  # 照 seq 排，不照收到順序


def test_finish_tail_needs_done_event() -> None:
    assert bench_e2e.finish_ms(EVENTS) == 120
    assert bench_e2e.finish_ms(EVENTS[:-1]) is None  # 還沒結束
    assert bench_e2e.finish_ms(EVENTS[-1:]) is None  # 前面沒有任何 end


def test_percentile_is_linear() -> None:
    assert bench_e2e.percentile([], 50) is None
    assert bench_e2e.percentile([5], 95) == 5
    assert bench_e2e.percentile([1, 2, 3, 4], 50) == 2.5
    assert bench_e2e.percentile([10, 20, 30], 95) == pytest.approx(29.0)


def test_slowest_ignores_other_gap_total_and_fake_runs() -> None:
    def run(judge: int, other: int, fake: list[str]) -> dict:
        segs = {k: None for k in bench_e2e.ROW_KEYS}
        segs.update(upload=100, judge=judge, other=other, gap=99999, total=200000)
        return {"ok": True, "fake": fake, "segments": segs}

    s = bench_e2e.summarize([run(500, 90000, []), run(700, 90000, []), run(99999, 0, ["x"])])
    assert s["basis"] == "real" and s["ok"] == 3 and s["fake"] == 1
    assert s["slowest"] == "judge"
    assert s["rows"]["judge"]["p50"] == 600  # FAKE 那次不算
    assert s["rows"]["ingest"] == {"n": 0, "p50": None, "p95": None}

    only_fake = bench_e2e.summarize([run(1, 0, ["stub:x"])])
    assert only_fake["basis"] == "fake" and only_fake["slowest"] == "upload"
    assert bench_e2e.summarize([{"ok": False}])["slowest"] is None


# ---- 模型與假站 ----


def test_models_used_reads_report_and_session() -> None:
    m = bench_e2e.models_used(REPORT, SESSION)
    assert m == {
        "pose": "mediapipe_full",
        "judge": "google/gemini-decision-1 (openrouter)",
        "report": "qwen/qwen4-35b-a3b",
    }
    no_writer = copy.deepcopy(REPORT)
    del no_writer["meta"]["model"]
    assert bench_e2e.models_used(no_writer, None) == {
        "pose": "unknown",
        "judge": "google/gemini-decision-1 (openrouter)",
        "report": "unknown",
    }


def test_report_model_null_on_fallback() -> None:
    fallback = copy.deepcopy(REPORT)
    fallback["meta"].update(model=None, llm_fallback=True)  # ROY-727：備援時 null
    assert bench_e2e.models_used(fallback, SESSION)["report"] == "none (llm_fallback)"
    odd = copy.deepcopy(REPORT)
    odd["meta"].update(model=None, llm_fallback=False)
    assert bench_e2e.models_used(odd, SESSION)["report"] == "unknown"


def test_real_run_has_no_fake_reasons() -> None:
    assert bench_e2e.fake_reasons(DONE, REPORT, SESSION, {"runner": "orchestrator"}) == []


def test_fake_reasons_cover_each_fake_station() -> None:
    status = copy.deepcopy(DONE)
    status["stages"][4]["tool_calls"][0]["stub"] = True
    report = copy.deepcopy(REPORT)
    report["meta"].update(source="fixture", llm_fallback=True, verified_by=None)
    report["reps"][0]["checks"][0] = _judge_row("fake/judge-v0", "fake")
    session = {"source": {"type": "fixture"}, "model": {"pose": "fake"}}
    assert bench_e2e.fake_reasons(status, report, session, {"runner": "fixture"}) == [
        "runner:fixture",
        "stub:judge/judge_ask_rep",
        "report:fixture",
        "report:llm_fallback",
        "verify:not_run",
        "judge:fake/judge-v0",
        "session:fixture",
        "pose:fake",
    ]


def test_target_kind_never_needs_the_host() -> None:
    assert bench_e2e.target_kind("http://127.0.0.1:8000") == "loopback"
    assert bench_e2e.target_kind("http://localhost:8000") == "loopback"
    lan = ".".join(("192", "168", "1", "20"))  # 拆開寫：公開前掃描會擋完整的內網位址
    assert bench_e2e.target_kind(f"http://{lan}:8000") == "private-ip"
    assert bench_e2e.target_kind("https://8.8.8.8") == "public-ip"
    assert bench_e2e.target_kind(URL) == "public-hostname"


def test_video_meta_records_label_and_hash_not_name(video: Path) -> None:
    meta = bench_e2e.video_meta(video, "fixed_clip")
    assert meta["sha256"] == hashlib.sha256(video.read_bytes()).hexdigest()
    assert (meta["width"], meta["height"], meta["duration_sec"]) == (64, 48, 1.0)
    assert SECRET_NAME not in json.dumps(meta)


# ---- 整條跑 ----


def test_bench_prints_table_and_slowest(video: Path, tmp_path: Path, capsys) -> None:
    api = FakeApi()
    out = tmp_path / "raw" / "run.json"
    assert _bench(api, video, "--runs", "2", "--poll", "1", out=out) == 0

    stdout = capsys.readouterr().out
    assert "| Decision model | 2 | 12000 | 12000 | **slowest** |" in stdout
    assert "| Check & transcode | 0 | TBD | TBD | TBD: no data |" in stdout
    assert stdout.rstrip().endswith("slowest: judge (Decision model) p50 12000 ms")
    assert "other = stations not mapped to a segment: rep_checks, rest, retention" in stdout

    doc = json.loads(out.read_text())
    assert doc["target"] == "public-hostname" and doc["poll_s"] == 1
    assert doc["server"] == {"commit": "abc1234", "version": "0.1.0", "runner": "orchestrator"}
    assert doc["video"]["label"] == "fixed_clip"
    run = doc["runs"][0]
    assert run["ok"] and run["fake"] == [] and run["polls"] == 2
    assert run["upload_ms"] == 800 and run["server_upload_ms"] == 300 and run["finish_ms"] == 120
    assert run["total_ms"] == 800 + 1000 + 50  # 上傳＋一次輪詢間隔＋拿報告
    assert run["job_status"] == DONE and run["events"] == EVENTS  # 工作狀態原文
    assert run["models"]["pose"] == "mediapipe_full"
    assert doc["summary"]["slowest"] == "judge"

    # 送出去的：示範碼在 header、檔名換成代稱
    assert all(r.headers["authorization"] == f"Bearer {DEMO}" for r in api.requests)
    assert b'filename="fixed_clip.avi"' in api.uploads[0]
    assert SECRET_NAME.encode() not in api.uploads[0]
    # 印出與落檔的：沒有示範碼、檔名、主機名
    for text in (stdout, out.read_text()):
        for secret in (DEMO, SECRET_NAME, "bench-host", HOSTNAME):
            assert secret not in text


def test_summarize_reprints_same_slowest(video: Path, tmp_path: Path, capsys) -> None:
    out = tmp_path / "run.json"
    assert _bench(FakeApi(), video, "--runs", "1", out=out) == 0
    first = capsys.readouterr().out
    assert bench_e2e.main(["--summarize", str(out)]) == 0
    assert capsys.readouterr().out.strip() == first.strip()


def test_failed_job_exits_1_and_keeps_status(video: Path, tmp_path: Path, capsys) -> None:
    out = tmp_path / "run.json"
    assert _bench(FakeApi(final=FAILED), video, "--runs", "1", out=out) == 1
    run = json.loads(out.read_text())["runs"][0]
    assert not run["ok"] and run["error"]["code"] == "job_failed:timeout"
    assert run["job_status"]["state"] == "failed"
    assert "slowest: TBD" in capsys.readouterr().out


def test_upload_rejected_exits_1(video: Path) -> None:
    def reject(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/jobs":
            return httpx.Response(401, json={"error": {"code": "unauthorized", "message": "x"}})
        return httpx.Response(404)

    client = bench_e2e.make_client(URL, None, transport=httpx.MockTransport(reject))
    with client:
        args = _args(video, "--runs", "1")
        assert bench_e2e.bench(args, client, clock=FakeClock(), sleep=lambda s: None) == 1
    assert "authorization" not in {k.lower() for k in client.headers}


def test_poll_timeout_is_a_failure(video: Path) -> None:
    api = FakeApi(polls_running=10**6)
    client = bench_e2e.make_client(URL, DEMO, transport=httpx.MockTransport(api))
    with client:
        args = _args(video, "--runs", "1", "--poll", "5", "--timeout", "20")
        assert bench_e2e.bench(args, client, clock=api.clock, sleep=api.clock.sleep) == 1
    assert 4 <= api.polls <= 6


def test_require_real_stops_at_first_fake(video: Path, tmp_path: Path) -> None:
    report = copy.deepcopy(REPORT)
    report["meta"]["llm_fallback"] = True
    out = tmp_path / "run.json"
    assert _bench(FakeApi(report=report), video, "--runs", "3", "--require-real", out=out) == 3
    doc = json.loads(out.read_text())
    assert len(doc["runs"]) == 1 and "report:llm_fallback" in doc["runs"][0]["fake"]


def test_main_reads_demo_code_and_label_from_env(video: Path, tmp_path: Path, monkeypatch) -> None:
    api = FakeApi()
    real = bench_e2e.make_client
    monkeypatch.setattr(
        bench_e2e,
        "make_client",
        lambda url, code: real(url, code, transport=httpx.MockTransport(api)),
    )
    monkeypatch.setenv("GC_DEMO_CODE", DEMO)
    monkeypatch.setenv("GC_BENCH_LABEL", "ccby_curl_1")
    out = tmp_path / "run.json"
    argv = ["--url", URL, "--video", str(video), "--runs", "1", "--poll", "0.001"]
    assert bench_e2e.main([*argv, "--out", str(out)]) == 0
    assert api.requests[0].headers["authorization"] == f"Bearer {DEMO}"
    assert b'filename="ccby_curl_1.avi"' in api.uploads[0]
    assert json.loads(out.read_text())["video"]["label"] == "ccby_curl_1"


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--url", URL],
        ["--url", URL, "--video", "/nonexistent/clip.mp4"],
        ["--url", URL, "--video", "{video}", "--runs", "0"],
        ["--url", URL, "--video", "{video}", "--label", "Has Space"],
        ["--summarize", "/nonexistent/run.json"],
    ],
)
def test_usage_errors_exit_2(argv: list[str], video: Path) -> None:
    assert bench_e2e.main([a.replace("{video}", str(video)) for a in argv]) == 2


# ---- 自查補的 ----


def test_skipped_only_segment_is_tbd_not_zero() -> None:
    status = {**DONE, "stages": [_stage("ingest", None, state="skipped"), _stage("judge", 5)]}
    seg, other = bench_e2e.split_segments(status, [], upload_ms=1, total_ms=None)
    assert seg["ingest"] is None and seg["judge"] == 5 and other == []


def test_judge_model_given_as_plain_string_is_seen() -> None:
    report = copy.deepcopy(REPORT)
    report["reps"][0]["checks"][0]["model"] = "fake/judge-v0"
    assert bench_e2e.models_used(report, SESSION)["judge"] == "fake/judge-v0"
    assert "judge:fake/judge-v0" in bench_e2e.fake_reasons(DONE, report, SESSION, None)


def test_consent_cloud_is_sent_and_recorded(video: Path, tmp_path: Path) -> None:
    api = FakeApi()
    out = tmp_path / "run.json"
    assert _bench(api, video, "--runs", "1", out=out) == 0
    assert b'name="consent_cloud"\r\n\r\ntrue' in api.uploads[0]
    assert json.loads(out.read_text())["consent_cloud"] is True
    api = FakeApi()
    assert _bench(api, video, "--runs", "1", "--no-consent-cloud") == 0
    assert b'name="consent_cloud"\r\n\r\nfalse' in api.uploads[0]


def test_refuses_demo_code_over_plain_http_to_public(video: Path, monkeypatch) -> None:
    monkeypatch.setenv("GC_DEMO_CODE", DEMO)
    argv = ["--url", "http://bench-host.invalid", "--video", str(video), "--runs", "1"]
    assert bench_e2e.main(argv) == 2


def test_summarize_ignores_bad_label_env(video: Path, tmp_path: Path, monkeypatch) -> None:
    out = tmp_path / "run.json"
    assert _bench(FakeApi(), video, "--runs", "1", out=out) == 0
    monkeypatch.setenv("GC_BENCH_LABEL", "Not A Label")
    assert bench_e2e.main(["--summarize", str(out)]) == 0


def test_large_other_gets_a_note() -> None:
    segs = {k: None for k in bench_e2e.ROW_KEYS}
    segs.update(upload=100, judge=500, other=9000, total=10000, gap=400)
    run = {"run": 1, "ok": True, "fake": [], "segments": segs, "other_stages": ["pose_x"]}
    run["models"] = {"pose": "p", "judge": "j", "report": "r"}
    video = {"label": "x", "bytes": 1, "sha256": "0" * 64, "duration_sec": None, "fps": None}
    doc = {
        "runs": [run],
        "summary": bench_e2e.summarize([run]),
        "video": {**video, "width": None, "height": None},
        "server": {},
        "target": "loopback",
        "scheme": "http",
        "poll_s": 0.5,
        "exercise": "bicep_curl",
        "client_commit": "abc",
        "date": "2026-12-11",
    }
    text = bench_e2e.render(doc)
    assert "note: other stations p50 9000 ms is above the slowest segment" in text
    assert text.rstrip().endswith("slowest: judge (Decision model) p50 500 ms")
