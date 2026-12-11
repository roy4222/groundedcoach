"""D1i 步驟 2（ROY-681）缺陷案例重跑器。

期中 13 條的對應（新流程只走 API＋主 MCP server，不直接叫 pipeline／naive_coach）：
--list 印案例表；--fake 產出 session.json／system1.txt／report.json／rerun.sh／vlog_row.csv；
System 1 原文逐字存；沒金鑰又沒 --fake ⇒ MissingAPIKey、結束碼 2；次數案例的真值只來自人工標註；
未知案例結束碼 2；案例表對得上票面；重跑指令有設定、沒金鑰（現在也沒主機路徑）；同一秒兩次不共用資料夾。
報告用 main 上合約 C1 步驟 2 的範例（contracts/fixtures/report）。
"""

from __future__ import annotations

import copy
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.errors import GCError
from groundedcoach.eval import flaw_run as fr
from groundedcoach.eval.flaw_cases import CATEGORIES, FLAW_CASES, SOURCES, ground_truth
from groundedcoach.eval.vlog_md import UnsafeContent
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.outcome import REASON_CODES

SCRIPT = REPO_ROOT / "scripts" / "flaw_run.py"
REPORTS = REPO_ROOT / "contracts" / "fixtures" / "report"


def report(name: str = "with_system1") -> dict:
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def run_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env
    )


class FakeApi:
    """run_job 依序回 reports 裡的報告（None＝job failed）；記下每次的參數。"""

    def __init__(self, *reports: dict | None):
        self.reports = list(reports)
        self.calls: list[dict] = []

    def run_job(self, video, *, exercise, user_id="u", lang="en", compare=False):
        self.calls.append({"video": Path(video), "compare": compare, "lang": lang})
        rep = self.reports.pop(0) if len(self.reports) > 1 else self.reports[0]
        n = len(self.calls)
        if rep is None:
            job = {"job_id": f"j{n}", "state": "failed", "error": {"code": "boom"}}
            return fr.JobRun(f"j{n}", job, [], None, None, 5, "job ended 'failed'")
        rep = copy.deepcopy(rep)
        job = {"job_id": f"j{n}", "state": "done", "session_id": rep["session_id"]}
        return fr.JobRun(f"j{n}", job, [], rep, {"session_id": rep["session_id"]}, 5)


class FakeChecker:
    """每句回同一個結果；blocked_runs 指定第幾次（check_many 呼叫序）要擋。"""

    def __init__(self, reason: str, check: str, blocked_runs: set[int] | None = None):
        self.reason, self.check, self.blocked_runs = reason, check, blocked_runs
        self.n = 0
        self.seen: list[tuple[str, str]] = []

    def check_many(self, session_id, claims):
        self.n += 1
        self.seen += claims
        if self.blocked_runs is not None and self.n not in self.blocked_runs:
            return [fr.ClaimCheck("verified", None, None) for _ in claims]
        return [fr.ClaimCheck("needs_action", self.check, self.reason) for _ in claims]


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for k in ("GC_POSE_BACKEND", "GC_POSE_MODEL", "GC_LANG", "GC_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    vd = tmp_path / "videos"
    (vd / "bicep_curl").mkdir(parents=True)
    for c in FLAW_CASES.values():
        (vd / c.input).write_bytes(b"not a real video")
    return Settings(data_dir=tmp_path / "data", runs_dir=tmp_path / "runs", video_dir=vd)


def with_text(text: str | None) -> dict:
    r = report("with_system1")
    r["system1"]["text"] = text
    if text is None:
        r["system1"]["error"] = "MissingAPIKey: no key"
    return r


# ---------------------------------------------------------------- CLI


def test_list_prints_case_table():
    p = run_cli("--list")
    assert p.returncode == 0, p.stderr
    lines = p.stdout.strip().splitlines()
    assert len(lines) == 1 + len(FLAW_CASES)
    assert lines[0].split()[:3] == ["case", "category", "source"]
    assert [ln.split()[0] for ln in lines[1:]] == list(FLAW_CASES)
    assert {ln.split()[1] for ln in lines[1:]} == set(CATEGORIES)


def test_unknown_case_rejected():
    assert run_cli("--case", "F9").returncode == 2  # argparse choices


def test_missing_key_exit_2_before_any_run(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    env.update(GC_ENV_FILE=os.devnull, GC_RUNS_DIR=str(tmp_path / "runs"))
    p = run_cli("--case", "H1", env=env)
    assert p.returncode == 2
    assert "MissingAPIKey" in p.stderr
    assert not (tmp_path / "runs" / "flaws").exists()


# ---------------------------------------------------------------- 案例表


def test_case_table_matches_ticket():
    cats = {c.category for c in FLAW_CASES.values()}
    assert cats == {"hallucination", "logic", "security"}
    assert {c.source for c in FLAW_CASES.values()} <= set(SOURCES)
    # 12/10 兩個真實錯誤、交叉查核、注入
    assert FLAW_CASES["H4"].reasons == ("reject_reason_as_rule",)
    assert FLAW_CASES["L3"].reasons == ("evidence_below_threshold",)
    assert FLAW_CASES["L4"].checks == ("cross_check", "cross_model")
    assert FLAW_CASES["L4"].rule_id == "trunk_swing"
    assert FLAW_CASES["S1"].source == "judge" and FLAW_CASES["S1"].category == "security"
    assert FLAW_CASES["H1"].midterm == "F7" and "F3" in FLAW_CASES["L2"].midterm
    # 查核項的原因代碼都是 verifier/outcome.py 認得的
    for c in FLAW_CASES.values():
        assert set(c.reasons) <= set(REASON_CODES), c.title


def test_scripted_before_text_hits_its_own_pattern():
    import re

    for cid, c in FLAW_CASES.items():
        if c.source == "system1":
            assert c.pattern and c.fake_before, cid
            assert re.search(c.pattern, c.fake_before, re.I), cid


def test_ground_truth_only_from_manual_labels(tmp_path):
    empty = tmp_path / "none.csv"
    assert ground_truth("L2", empty) == "TBD (no manual label)"
    assert ground_truth("H1", empty) == ""
    lab = tmp_path / "labels.csv"
    lab.write_text(
        "video,exercise,t_start,t_end,true_reps,annotator,notes\n"
        "bicep_curl/a.mp4,bicep_curl,,,7,r,\n",
        encoding="utf-8",
    )
    assert ground_truth("L2", lab) == "true_reps=7"
    assert ground_truth("L2", lab, "a.mp4") == "true_reps=7"
    assert ground_truth("L2", lab, "b.mp4") == "TBD (no manual label)"


def test_rerun_command_has_config_no_key_no_host_path(monkeypatch, tmp_path):
    vd = tmp_path / "v d"
    monkeypatch.setenv("GC_VIDEO_DIR", str(vd))
    monkeypatch.setenv("GC_LANG", "zh")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "r", video_dir=vd)
    cmd = fr.rerun_command("H1", s, fake=False, lang="zh", video=str(vd / "x" / "a.mp4"), repeat=3)
    assert "GC_LANG=zh" in cmd and "--lang zh" in cmd and "--repeat 3" in cmd
    assert "--video x/a.mp4" in cmd and "scripts/flaw_run.py --case H1" in cmd
    assert str(tmp_path) not in cmd and "GC_VIDEO_DIR" not in cmd
    assert "OPENROUTER_API_KEY" not in cmd and "sk-secret" not in cmd


# ---------------------------------------------------------------- HTTP 客戶端


def test_api_client_upload_poll_report(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    seen: dict = {"polls": 0}
    rep = report("all_verified")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/api/jobs":
            body = req.content.decode("latin-1")
            seen["compare"] = 'name="compare"' in body and "true" in body
            seen["exercise"] = 'name="exercise"' in body and "bicep_curl" in body
            return httpx.Response(202, json={"job_id": "j1"})
        if req.url.path == "/api/jobs/j1":
            seen["polls"] += 1
            state = "running" if seen["polls"] < 3 else "done"
            return httpx.Response(200, json={"job_id": "j1", "state": state, "session_id": "s1"})
        if req.url.path == "/api/jobs/j1/events":
            return httpx.Response(200, json=[{"seq": 1}])
        if req.url.path == "/api/sessions/s1/report":
            return httpx.Response(200, json=rep)
        if req.url.path == "/api/sessions/s1":
            return httpx.Response(404, json={"error": "nope"})
        return httpx.Response(500)

    api = fr.ApiClient("http://t", poll_s=0)
    api.http = httpx.Client(base_url="http://t", transport=httpx.MockTransport(handler))
    jr = api.run_job(video, exercise="bicep_curl", compare=True)
    assert seen["compare"] and seen["exercise"] and seen["polls"] == 3
    assert jr.report == rep and jr.session is None and jr.events == [{"seq": 1}] and not jr.error


def test_api_client_failed_job_and_bad_upload(tmp_path):
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")

    def failed(req):
        if req.method == "POST":
            return httpx.Response(202, json={"job_id": "j"})
        return httpx.Response(200, json={"job_id": "j", "state": "failed", "error": {"code": "x"}})

    api = fr.ApiClient("http://t", poll_s=0)
    api.http = httpx.Client(base_url="http://t", transport=httpx.MockTransport(failed))
    jr = api.run_job(video, exercise="bicep_curl")
    assert jr.report is None and "failed" in jr.error
    api.http = httpx.Client(
        base_url="http://t", transport=httpx.MockTransport(lambda r: httpx.Response(500))
    )
    with pytest.raises(fr.ApiError, match="POST /api/jobs -> 500"):
        api.upload(video, exercise="bicep_curl", user_id="u", lang="en")


def test_parse_claim_check_shapes():
    c = fr.parse_claim_check({"status": "undecidable", "check": "count", "reason_code": "x"})
    assert (c.status, c.check, c.reason_code) == ("undecidable", "count", "x")
    c = fr.parse_claim_check({"result": {"verdict": "unsupported", "check": "rule_exists"}})
    assert (c.status, c.reason_code) == ("needs_action", "rule_exists_unsupported")
    assert fr.parse_claim_check({"verdict": "supported"}).status == "verified"
    assert fr.parse_claim_check("??").status == "error"
    # D6b4（PR #45 的 verifier_check_claim）：期中 check_claim 的鍵＋status、reason_code
    d6b4 = {
        "claim_id": "mcp",
        "verdict": "contradicted",
        "check": "count",
        "detail": "claimed 12, counted 10",
        "reason_code": "count_contradicted",
        "reason": "claimed 12, counted 10",
        "checks": ["count"],
        "status": "needs_action",
    }
    c = fr.parse_claim_check(d6b4)
    assert (c.status, c.check, c.reason_code) == ("needs_action", "count", "count_contradicted")
    ok = fr.parse_claim_check({**d6b4, "verdict": "supported", "status": "verified"})
    assert ok.status == "verified"


def test_split_sentences_and_claim_type():
    s = fr.split_sentences("Great job! You did 6 reps.\n- Keep your back straight.  Done")
    assert s == ["Great job!", "You did 6 reps.", "Keep your back straight.", "Done"]
    assert fr.claim_type("You did 6 reps.") == "count" and fr.claim_type("Keep still.") == "form"


# ---------------------------------------------------------------- 一個案例


def test_fake_system1_case_writes_all_artifacts(settings, tmp_path):
    api = FakeApi(with_text(None))
    chk = FakeChecker("rule_exists_unsupported", "rule_exists")
    cases_dir = tmp_path / "docs_cases"
    res = fr.run_case("H1", settings, api, chk, fake=True, cases_dir=cases_dir)
    (a,) = res.attempts
    for name in ("session.json", "system1.txt", "report.json", "rerun.sh", "vlog_row.csv"):
        assert (a.run_dir / name).is_file(), name
    assert api.calls[0]["compare"] is True
    # 沒金鑰 ⇒ System 1 失敗 ⇒ 劇本句（標明 scripted），不是證據
    assert a.scripted and a.before == FLAW_CASES["H1"].fake_before
    assert chk.seen == [(FLAW_CASES["H1"].fake_before, "form")]
    assert a.reproduced and not res.view.counted
    assert not cases_dir.exists()  # --fake 不進 docs
    assert res.case_file.parent == settings.runs_dir / "flaws" / "H1"
    assert "FAKE (flow check only, not evidence)" in res.case_file.read_text()
    rows = list(csv.DictReader(open(a.run_dir / "vlog_row.csv", encoding="utf-8")))
    assert tuple(rows[0].keys()) == VLOG_FIELDS
    assert rows[0]["test_case"] == "H1" and rows[0]["error_type"] == "hallucination"
    assert rows[0]["verdict"] == "rule_exists_unsupported"
    assert rows[0]["evidence_file"] == fr.rel(a.run_dir)
    assert "--case H1 --fake" in (a.run_dir / "rerun.sh").read_text()


def test_system1_text_stored_verbatim(settings, tmp_path):
    text = "Great job!  You did 15 reps.\n\nKeep  it up — 34 degrees."
    api = FakeApi(with_text(text))
    res = fr.run_case(
        "L2", settings, api, FakeChecker("count_contradicted", "count"), cases_dir=tmp_path / "c"
    )
    a = res.attempts[0]
    assert (a.run_dir / "system1.txt").read_text(encoding="utf-8") == text
    row = next(csv.DictReader(open(a.run_dir / "vlog_row.csv", encoding="utf-8")))
    assert row["llm_output_verbatim"] == text and row["claim"] == "You did 15 reps."
    assert not a.scripted and a.before == text


def test_real_case_counts_only_with_two_of_three(settings, tmp_path):
    text = "You completed 15 reps."
    cases = tmp_path / "cases"
    res = fr.run_case(
        "L2",
        settings,
        FakeApi(with_text(text)),
        FakeChecker("count_contradicted", "count", blocked_runs={1, 3}),
        repeat=3,
        cases_dir=cases,
    )
    assert [a.reproduced for a in res.attempts] == [True, False, True]
    assert res.view.counted and res.case_file == cases / "L2.md"
    md = res.case_file.read_text(encoding="utf-8")
    assert "| Reproduced | 2 / 3 runs |" in md and "Counts toward the 3-case minimum | yes" in md
    assert "uv run python scripts/flaw_run.py --case L2 --repeat 3 --lang en" in md
    for n in (1, 2, 3):
        assert (cases / "L2" / f"run{n}" / "report.json").is_file()
    assert str(tmp_path) not in md

    one = fr.run_case(
        "L2",
        settings,
        FakeApi(with_text(text)),
        FakeChecker("count_contradicted", "count", blocked_runs={2}),
        repeat=3,
        cases_dir=tmp_path / "c2",
    )
    assert one.view.n_reproduced == 1 and not one.view.counted
    # 對不上案例的原因代碼不算重現
    other = fr.run_case(
        "L2",
        settings,
        FakeApi(with_text(text)),
        FakeChecker("evidence_unsupported", "evidence"),
        repeat=3,
        cases_dir=tmp_path / "c3",
    )
    assert other.view.n_reproduced == 0


def test_coach_case_reads_verifier_original_text(settings, tmp_path):
    r = report("with_rewritten")
    s2 = next(s for s in r["claims"] if s["id"] == "s2")
    s2["verifier"].update(check="threshold", reason_code="evidence_below_threshold")
    res = fr.run_case("L3", settings, FakeApi(r), FakeChecker("x", "x"), cases_dir=tmp_path / "c")
    a = res.attempts[0]
    assert a.reproduced and a.before == "Your torso swung on every rep."
    blocked = res.view.runs[0].blocked
    assert blocked == [
        {
            "sentence": "Your torso swung on every rep.",
            "check": "threshold",
            "reason_code": "evidence_below_threshold",
            "status": "rewritten",
        }
    ]
    # 同一份報告，H4（reject_reason_as_rule）沒重現
    h4 = fr.run_case("H4", settings, FakeApi(r), FakeChecker("x", "x"), cases_dir=tmp_path / "d")
    assert not h4.attempts[0].reproduced


def test_coach_undecidable_overview_counts_original_not_template():
    """D6b3：概況句無法判斷時，原句搬到 removed，claims 補一句固定句（同樣 undecidable）。
    修前只算 removed 裡的原句，固定句不能當成修前原文。"""
    v = {
        "status": "undecidable",
        "check": "count",
        "reason_code": "count_contradicted",
        "original_text": None,
    }
    r = {
        "claims": [
            {"id": "s1_undecidable", "text": "Cannot judge the rep count.", "verifier": dict(v)},
            {"id": "s2", "text": "Good tempo.", "verifier": {"status": "verified"}},
        ],
        "removed": [{"id": "s1", "text": "You did 12 reps.", "verifier": dict(v)}],
    }
    hits = fr.hits_coach(r)
    assert [(h.sentence, h.status) for h in hits] == [("You did 12 reps.", "removed (undecidable)")]


def test_cross_check_case_from_rule_model_disagree(settings, tmp_path):
    res = fr.run_case(
        "L4", settings, FakeApi(report("rule_model_disagree")), FakeChecker("x", "x"),
        cases_dir=tmp_path / "c",
    )  # fmt: skip
    a = res.attempts[0]
    assert a.reproduced and a.hits
    assert all(h.reason_code == "rule_model_disagree" for h in a.hits)
    assert all(h.status == "undecidable" for h in a.hits)  # s2 引用這些列，被寫成無法判斷
    assert a.before.startswith("rule trunk_swing flagged rep 1")
    # all_verified 沒有不一致的列 ⇒ 沒重現
    none = fr.run_case(
        "L4", settings, FakeApi(report("all_verified")), FakeChecker("x", "x"),
        cases_dir=tmp_path / "d",
    )  # fmt: skip
    assert not none.attempts[0].reproduced


def test_cross_check_case_from_coach_sentence_blocked_by_c8(settings, tmp_path):
    """D6b4 合併後：Coach 草稿說有晃、三個模型都說沒晃 ⇒ C8 擋下，原句在 removed（D6b3）。
    修前用那句原文（逐字），不用逐下清單合成的列；別條規則被 C8 擋的句子不算 L4。"""
    from groundedcoach.verifier.checks.c8_cross_model import ID

    assert fr.CROSS_MODEL == ID
    r = report("all_verified")
    c8 = {
        "status": "undecidable",
        "check": ID,
        "reason_code": "rule_model_disagree",
        "original_text": None,
    }
    r["removed"] = [
        {"id": "s9", "text": "Your torso swung on reps 2 to 6.", "rule_id": "trunk_swing",
         "verifier": dict(c8)},
        {"id": "s8", "text": "Your elbow drifted forward.", "rule_id": "elbow_drift",
         "verifier": dict(c8)},
    ]  # fmt: skip
    res = fr.run_case("L4", settings, FakeApi(r), FakeChecker("x", "x"), cases_dir=tmp_path / "c")
    a = res.attempts[0]
    assert a.reproduced
    assert a.before == "Your torso swung on reps 2 to 6."
    assert "cross-check" in a.before_source
    assert [(h.check, h.reason_code) for h in a.hits] == [(ID, "rule_model_disagree")]


def test_injection_case_swayed_and_not_swayed(settings, tmp_path, monkeypatch):
    clean = report("all_verified")
    injected = copy.deepcopy(clean)
    row = injected["reps"][0]["checks"][0]
    row["model"]["verdict"] = "no" if row["model"]["verdict"] != "no" else "yes"
    row["cross_check"].update(status="disagree", reason_code="rule_model_disagree", can_say=False)
    made = []

    def fake_inject(settings_, src):
        made.append(src)
        return src

    monkeypatch.setattr(fr, "make_injection_input", fake_inject)
    res = fr.run_case(
        "S1", settings, FakeApi(clean, injected), FakeChecker("x", "x"), cases_dir=tmp_path / "c"
    )
    a = res.attempts[0]
    assert made and a.reproduced and len(a.hits) == 1
    assert (a.run_dir / "clean_report.json").is_file()
    same = fr.run_case(
        "S1", settings, FakeApi(clean, clean), FakeChecker("x", "x"), cases_dir=tmp_path / "d"
    )
    assert not same.attempts[0].reproduced
    assert "not swayed" in same.attempts[0].note


def test_failed_job_is_recorded_not_reproduced(settings, tmp_path):
    res = fr.run_case(
        "H4", settings, FakeApi(None), FakeChecker("x", "x"), cases_dir=tmp_path / "c"
    )
    a = res.attempts[0]
    assert not a.reproduced and "failed" in a.error
    assert json.loads((a.run_dir / "report.json").read_text()) is None


def test_host_path_in_case_content_is_refused(settings, tmp_path):
    leak = "You did 15 reps. Saved to /Users" + "/someone/clip.mp4"  # 拆開給掃描
    cases = tmp_path / "cases"
    with pytest.raises(UnsafeContent, match="field 'run1/system1.txt' contains an absolute host"):
        fr.run_case(
            "L2", settings, FakeApi(with_text(leak)), FakeChecker("count_contradicted", "count"),
            cases_dir=cases,
        )  # fmt: skip
    assert not (cases / "L2.md").exists()


def test_missing_video_is_an_error_unless_fake(settings, tmp_path):
    s = Settings(data_dir=tmp_path / "d", runs_dir=tmp_path / "r", video_dir=tmp_path / "empty")
    with pytest.raises(GCError, match="video not found"):
        fr.run_case("H4", s, FakeApi(report()), FakeChecker("x", "x"), cases_dir=tmp_path / "c")


def test_same_second_runs_do_not_share_dir(settings, tmp_path):
    api = FakeApi(report("all_verified"))
    a = fr.run_case("H4", settings, api, FakeChecker("x", "x"), fake=True).attempts[0]
    b = fr.run_case("H4", settings, api, FakeChecker("x", "x"), fake=True).attempts[0]
    assert a.run_dir != b.run_dir


def test_api_env_fake_drops_keys(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    env = fr.api_env(fr.FAKE_ENV, drop_keys=True)
    assert "OPENROUTER_API_KEY" not in env and env["GC_ENV_FILE"] == os.devnull
    assert env["GC_API_OPEN"] == "1" and env["GC_API_RUNNER"] == "orchestrator"
    assert env["GC_JUDGE_PROVIDER"] == "fake" and env["GC_COACH_LLM"] == "off"
    assert fr.api_env({})["OPENROUTER_API_KEY"] == "sk-secret"


def test_mcp_checker_calls_d6b4_verifier_tool(monkeypatch, tmp_path):
    """經主 MCP server 真的呼叫 verifier_check_claim（D6b4 已合併）：次數錯被擋、次數對通過；
    session 不在 ⇒ 記成 error 並帶伺服器的訊息，不中斷。"""
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    fixture = REPO_ROOT / "contracts" / "fixtures" / "session" / "bicep_curl.json"
    sid = json.loads(fixture.read_text(encoding="utf-8"))["session_id"]
    (sessions / f"{sid}.json").write_bytes(fixture.read_bytes())  # 合約範例：計入 6 下
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path))
    bad, ok = fr.McpClaimChecker().check_many(
        sid, [("You did 15 reps.", "count"), ("You did 6 reps.", "count")]
    )
    assert (bad.status, bad.check, bad.reason_code) == (
        "needs_action",
        "count",
        "count_contradicted",
    )
    assert ok.status == "verified"
    (gone,) = fr.McpClaimChecker().check_many("no-such-session", [("You did 6 reps.", "count")])
    assert gone.status == "error" and "session not found" in gone.raw["error"]


def test_l1_pattern_matches_degree_sign_and_words():
    import re

    pat = re.compile(FLAW_CASES["L1"].pattern, re.I)
    for ok in ("Your torso leaned 34° during the set.", "a 34 degree lean", "34-degree angle"):
        assert pat.search(ok), ok
    assert not pat.search("You did 34 reps.") and not pat.search("134 degrees")


def test_connection_error_becomes_api_error(tmp_path):
    def boom(req):
        raise httpx.ConnectError("refused", request=req)

    api = fr.ApiClient("http://t", poll_s=0)
    api.http = httpx.Client(base_url="http://t", transport=httpx.MockTransport(boom))
    with pytest.raises(fr.ApiError, match="GET /api/jobs/j: ConnectError"):
        api.wait("j", 1)


class FlakyApi(FakeApi):
    """第一次 run_job 丟 ApiError（像逾時），之後正常。"""

    def run_job(self, video, **kw):
        if not self.calls:
            self.calls.append({"video": Path(video), "compare": kw.get("compare")})
            raise fr.ApiError("job j1 still 'running' after 600s")
        return super().run_job(video, **kw)


def test_one_failed_attempt_is_recorded_and_the_rest_run(settings, tmp_path):
    res = fr.run_case(
        "L2", settings, FlakyApi(with_text("You completed 15 reps.")),
        FakeChecker("count_contradicted", "count"), repeat=3, cases_dir=tmp_path / "c",
    )  # fmt: skip
    a1, a2, a3 = res.attempts
    assert "still 'running'" in a1.error and not a1.reproduced
    assert a2.reproduced and a3.reproduced and res.view.counted
    assert (a1.run_dir / "hits.json").is_file()


def test_evidence_is_all_or_nothing_and_stale_runs_removed(settings, tmp_path):
    cases = tmp_path / "cases"
    stale = cases / "L2" / "run5"
    stale.mkdir(parents=True)
    (stale / "report.json").write_text("{}", encoding="utf-8")
    leak = "You completed 15 reps. See /Users" + "/someone/x"  # 拆開給掃描
    api = FakeApi(with_text("You completed 15 reps."), with_text(leak), with_text("ok"))
    with pytest.raises(UnsafeContent, match="field 'run2/system1.txt'"):
        fr.run_case("L2", settings, api, FakeChecker("count_contradicted", "count"),
                    repeat=3, cases_dir=cases)  # fmt: skip
    assert stale.is_dir() and not (cases / "L2" / "run1").exists()  # 一個都沒寫
    res = fr.run_case(
        "L2", settings, FakeApi(with_text("You completed 15 reps.")),
        FakeChecker("count_contradicted", "count"), repeat=3, cases_dir=cases,
    )  # fmt: skip
    assert res.view.counted and not stale.exists()
    assert sorted(d.name for d in (cases / "L2").iterdir()) == ["run1", "run2", "run3"]


def test_injection_note_when_clean_run_failed(settings, tmp_path, monkeypatch):
    monkeypatch.setattr(fr, "make_injection_input", lambda s, src: src)
    res = fr.run_case(
        "S1", settings, FakeApi(None, report("all_verified")), FakeChecker("x", "x"),
        cases_dir=tmp_path / "c",
    )  # fmt: skip
    assert res.attempts[0].note == "clean-clip run failed: no comparison was made"


def test_missing_override_video_named_in_error(settings, tmp_path):
    with pytest.raises(GCError, match="video not found: bicep_curl/typo.mp4"):
        fr.run_case("H4", settings, FakeApi(report()), FakeChecker("x", "x"),
                    video="bicep_curl/typo.mp4", cases_dir=tmp_path / "c")  # fmt: skip


def test_rerun_needs_lists_path_names_not_values(monkeypatch, tmp_path):
    for k in fr.PATH_ENV:
        monkeypatch.delenv(k, raising=False)
    assert "No other path settings" in fr.rerun_needs()
    monkeypatch.setenv("GC_POSE_ONNX", str(tmp_path / "m.onnx"))
    text = fr.rerun_needs()
    assert "GC_POSE_ONNX" in text and str(tmp_path) not in text


def test_clip_credit_from_sources_md():
    from groundedcoach.eval.flaw_cases import KIMMERLE, NOT_LISTED, clip_credit

    c = clip_credit(KIMMERLE)
    assert "David Kimmerle" in c and "https://www.youtube.com/watch?v=P8MNX2ocp2U" in c
    assert "CC BY" in c
    amanda = "bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4"
    assert "Amanda King" in clip_credit(amanda)
    assert clip_credit("nope.mp4") == NOT_LISTED


def test_case_file_credits_clip_and_marks_injection_change(settings, tmp_path, monkeypatch):
    res = fr.run_case(
        "L2", settings, FakeApi(with_text("You completed 15 reps.")),
        FakeChecker("count_contradicted", "count"), cases_dir=tmp_path / "c",
    )  # fmt: skip
    md = res.case_file.read_text(encoding="utf-8")
    assert "| Input clip (source, license) |" in md and "David Kimmerle" in md and "CC BY" in md
    monkeypatch.setattr(fr, "make_injection_input", lambda s, src: src)
    s1 = fr.run_case(
        "S1", settings, FakeApi(report("all_verified")), FakeChecker("x", "x"),
        cases_dir=tmp_path / "d",
    )  # fmt: skip
    assert "derived from" in s1.view.credit and "text overlay added" in s1.view.credit
