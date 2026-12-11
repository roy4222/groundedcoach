"""D1i 步驟 1（ROY-681）e2e_real 驅動的測試：檢查項用 main 上的合約範例報告，整條驅動用假的 HTTP API。

uv run pytest -q experiments/D1i_e2e_real/test_e2e_real.py
"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.eval.vlog_md import UnsafeContent

_spec = importlib.util.spec_from_file_location("d1i_e2e", Path(__file__).with_name("e2e_real.py"))
e2e = importlib.util.module_from_spec(_spec)
sys.modules["d1i_e2e"] = e2e  # dataclass 要在 sys.modules 找得到模組
_spec.loader.exec_module(e2e)

REPORTS = REPO_ROOT / "contracts" / "fixtures" / "report"


def fixture(name: str = "all_verified") -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def names(checks) -> dict[str, bool]:
    return {c.name: c.ok for c in checks}


# ---------------------------------------------------------------- 純檢查


def test_all_verified_fixture_passes_every_content_check():
    r = fixture()
    reps = r["sections"]["overview"]["reps_counted"]
    assert all(names(e2e.check_report(r, reps, real=True)).values())


@pytest.mark.parametrize(
    ("mutate", "failing"),
    [
        (lambda r: None, "reps_vs_analyze"),  # analyze 給錯的數
        (lambda r: r["meta"].update(source="fixture"), "source"),
        (lambda r: r["meta"].update(verified_by=None), "source"),
        (lambda r: r["meta"].update(llm_fallback=True), "source"),
        (lambda r: r["sections"]["next_set"].update(rest_sec=None), "sections"),
        (lambda r: r["sections"].pop("did_well"), "sections"),
        (lambda r: r["reps"][0].update(checks=[]), "rep_checks"),
        (lambda r: r["reps"].pop(), "rep_checks"),
        (lambda r: [c["basis"].update(model=None) for c in r["claims"]], "model_basis"),
    ],
)
def test_each_check_can_fail(mutate, failing):
    r = fixture()
    reps = r["sections"]["overview"]["reps_counted"]
    mutate(r)
    analyze = reps + 1 if failing == "reps_vs_analyze" else reps
    got = names(e2e.check_report(r, analyze, real=True))
    assert got[failing] is False
    assert all(ok for n, ok in got.items() if n != failing)


def test_llm_fallback_allowed_only_in_mock():
    r = fixture()
    r["meta"]["llm_fallback"] = True
    assert names(e2e.check_report(r, 6, real=False))["source"] is True


def test_grounding_uses_d6b3_definition():
    r = fixture()
    ok, total, bad = e2e.grounding(r)
    assert ok == total and total >= 1 and bad == []
    s = next(c for c in r["claims"] if c["section"] == "to_fix" and c["type"] in ("form", "tempo"))
    s.update(rule_id=None, evidence=[])
    s["basis"]["model"] = None
    ok2, total2, bad2 = e2e.grounding(r)
    assert (ok2, total2, bad2) == (ok - 1, total, [s["id"]])
    # 次數句、概況不算分母
    r2 = fixture()
    r2["claims"] = [c for c in r2["claims"] if c["section"] == "overview"]
    assert e2e.grounding(r2) == (0, 0, [])


def test_contract_errors_on_valid_and_invalid(tmp_path):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(fixture()), encoding="utf-8")
    assert e2e.contract_errors(good) == []
    bad = REPORTS / "invalid" / "total_score_field.json"
    assert e2e.contract_errors(bad)


def test_real_parts():
    real_llm = [{"model": "x/y", "provider": "P"}]
    real_judge = [{"provider": "openrouter", "model": "gemini"}]
    ok = e2e.real_parts({"model": {"pose": "mediapipe_full"}}, real_llm, real_judge)
    assert ok.ok
    assert not e2e.real_parts({"model": {"pose": "fake_sine"}}, real_llm, real_judge).ok
    assert not e2e.real_parts({"model": {"pose": "m"}}, [{"model": "fake"}], real_judge).ok
    assert not e2e.real_parts({"model": {"pose": "m"}}, real_llm, [{"provider": "fake"}]).ok
    assert not e2e.real_parts(None, [], []).ok


def test_read_videos(tmp_path):
    lst = tmp_path / "v.txt"
    lst.write_text("# c\n\nbicep_curl/a.mp4  # note\n/abs/b.mp4\n", encoding="utf-8")
    assert e2e.read_videos(lst, tmp_path / "vd") == [
        tmp_path / "vd" / "bicep_curl" / "a.mp4",
        Path("/abs/b.mp4"),
    ]
    lst.write_text("# only comments\n", encoding="utf-8")
    with pytest.raises(GCError, match="empty"):
        e2e.read_videos(lst, tmp_path)
    with pytest.raises(GCError, match="not found"):
        e2e.read_videos(tmp_path / "nope.txt", tmp_path)


def test_default_video_list_has_three_cc_by_clips():
    vids = e2e.read_videos(e2e.DEFAULT_VIDEOS, Path("vd"))
    sources = (REPO_ROOT / "docs" / "standards" / "SOURCES.md").read_text(encoding="utf-8")
    assert len(vids) == 3
    for v in vids:
        assert f"bicep_curl/{v.name}" in sources


# ---------------------------------------------------------------- 整條驅動（假 API）


class FakeApiHandler(BaseHTTPRequestHandler):
    report: dict = {}
    uploads: list = []

    def log_message(self, *a):  # 安靜
        pass

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        FakeApiHandler.uploads.append(self.path)
        self._json(202, {"job_id": f"j{len(FakeApiHandler.uploads)}"})

    def do_GET(self):
        sid = self.report["session_id"]
        if self.path == "/api/health":
            return self._json(200, {"ok": True})
        if self.path.startswith("/api/jobs/") and self.path.endswith("/events"):
            return self._json(200, [{"seq": 1}])
        if self.path.startswith("/api/jobs/"):
            stages = [
                {"id": "upload", "state": "done", "ms": 3},
                {"id": "judge", "state": "done", "ms": 40},
            ]
            job_id = self.path.rsplit("/", 1)[1]
            return self._json(
                200, {"job_id": job_id, "state": "done", "session_id": sid, "stages": stages}
            )
        if self.path == f"/api/sessions/{sid}/report":
            return self._json(200, self.report)
        if self.path == f"/api/sessions/{sid}":
            return self._json(200, {"model": {"pose": "fake_sine"}, "framing": None})
        return self._json(404, {"error": "not found"})


@pytest.fixture
def fake_api(monkeypatch):
    FakeApiHandler.report = fixture()
    FakeApiHandler.uploads = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeApiHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    envs: list[dict] = []

    class FakeServer:
        def __init__(self, env, log_path):
            envs.append(env)

        def __enter__(self):
            return f"http://127.0.0.1:{srv.server_address[1]}"

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(e2e, "ApiServer", FakeServer)
    monkeypatch.setattr(e2e, "analyze_reps", lambda video, env: (6, ""))
    monkeypatch.delenv("GC_FIXED_CLIP", raising=False)
    yield envs
    srv.shutdown()


def test_mock_run_passes_and_writes_evidence(fake_api, tmp_path, capsys):
    out = tmp_path / "out"
    rc = e2e.main(["--allow-fake", "--out", str(out), "--runs-dir", str(tmp_path / "runs")])
    text = capsys.readouterr().out
    assert rc == 0, text
    assert "e2e_real: PASS (mock)" in text and "MOCK RUN" in text
    assert e2e.FIXED_SKIP in text
    assert len(FakeApiHandler.uploads) == 3
    summary = json.loads((out / "summary.json").read_text())
    assert [v["label"] for v in summary["videos"]] == ["video1", "video2", "video3"]
    assert summary["videos"][0]["steps"][1] == {"id": "judge", "state": "done", "ms": 40}
    assert (out / "video1" / "report.json").is_file()
    rows = (out / "result_rows.md").read_text()
    assert "upload 3, judge 40" in rows and "| PASS |" in rows and "network TBD" in rows
    assert "Clip sources and licenses" in rows
    assert summary["videos"][0]["credit"]  # mock 合成片：表上沒有，照實寫
    # MOCK：API 子程序拿掉金鑰、用假站
    assert all(
        e["GC_ENV_FILE"] == os.devnull and e["GC_JUDGE_PROVIDER"] == "fake" for e in fake_api
    )


def test_broken_inputs_are_run_and_checked(fake_api, tmp_path, capsys):
    rc = e2e.main(["--allow-fake", "--broken", "--out", str(tmp_path / "o")])
    text = capsys.readouterr().out
    # 假 API 一律回同一份全過的報告 ⇒ 三個壞掉的檢查都該紅
    assert rc == 1
    assert "FAIL  zero_reps: reps=6" in text
    assert "FAIL  llm_fallback: meta.llm_fallback=False" in text
    assert "FAIL  no_model_answer" in text
    assert len(fake_api) == 3  # 主 API＋壞的決策模型＋拿掉金鑰，各起一次


def test_fixed_clip_counted_when_present(fake_api, tmp_path, capsys, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setenv("GC_FIXED_CLIP", str(clip))
    rc = e2e.main(["--allow-fake", "--out", str(tmp_path / "o")])
    text = capsys.readouterr().out
    assert rc == 0, text
    assert "PASS  fixed_reps: 6 vs 6" in text and "framing ok=None" in text
    assert "clip.mp4" not in (tmp_path / "o" / "summary.json").read_text()


def test_evidence_inside_repo_is_guarded(fake_api, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(e2e, "REPO_ROOT", tmp_path)
    leaky = copy.deepcopy(fixture())
    leaky["summary"] = "saved under /Users" + "/someone/x"  # 拆開：別讓公開前掃描抓到
    FakeApiHandler.report = leaky
    rc = e2e.main(["--allow-fake", "--out", str(tmp_path / "experiments" / "raw")])
    err = capsys.readouterr().err
    assert rc == 2 and "field 'video1/report.json' contains an absolute host path" in err
    assert UnsafeContent.__name__ in err


def test_real_mode_api_and_analyze_share_pose_backend(fake_api, tmp_path, monkeypatch, capsys):
    vd = tmp_path / "vd"
    (vd / "bicep_curl").mkdir(parents=True)
    lst = tmp_path / "v.txt"
    lst.write_text("bicep_curl/a.mp4\n", encoding="utf-8")
    (vd / "bicep_curl" / "a.mp4").write_bytes(b"x")
    monkeypatch.setenv("GC_VIDEO_DIR", str(vd))
    monkeypatch.delenv("GC_POSE_BACKEND", raising=False)
    seen = []
    monkeypatch.setattr(e2e, "analyze_reps", lambda video, env: (seen.append(env), (6, ""))[1])
    rc = e2e.main(["--videos", str(lst), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert rc == 1  # 假 API：session.model.pose 是 fake ⇒ real_parts 紅
    assert "FAIL  real_parts" in out
    assert fake_api[0]["GC_POSE_BACKEND"] == "mediapipe" == seen[0]["GC_POSE_BACKEND"]
    assert fake_api[0]["GC_POSE_MODEL"] == "" == seen[0]["GC_POSE_MODEL"]


def test_default_clips_have_credit_lines():
    from groundedcoach.eval.flaw_cases import NOT_LISTED, clip_credit

    for v in e2e.read_videos(e2e.DEFAULT_VIDEOS, Path("vd")):
        credit = clip_credit(v.name)
        assert credit != NOT_LISTED and "CC BY" in credit and "youtube.com/watch" in credit
