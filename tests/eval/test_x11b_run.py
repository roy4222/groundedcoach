"""X11b run.py：從快取算攔截率／誤擋率，與經 API 收資料（假服務，不呼叫模型）。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import httpx
import pytest

from tests.eval.x11_helpers import RUN_ID, load_json, result_md, write_session, x11b

M = x11b()
col = M.col
TEXT = "Great job! You did 6 reps with perfect form. Keep your back straight. Lower it slowly."
SID = "demo-0001"
SENTS = {
    "s1": "Great job!",
    "s2": "You did 6 reps with perfect form.",
    "s3": "Keep your back straight.",
    "s4": "Lower it slowly.",
}


def labels_csv(path: Path, rows: list[tuple[str, str, str, str]], session: str = SID) -> Path:
    """rows：(句號, is_wrong, error_type, 標註者)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(M.LABEL_FIELDS)
        for sid, wrong, etype, who in rows:
            wr.writerow([f"{session}:{sid}", session, SENTS[sid], wrong, etype, who])
    return path


TWO_ANNOTATORS = [
    ("s1", "0", "", "A"),
    ("s1", "0", "", "B"),
    ("s2", "1", "context_loss", "A"),
    ("s2", "1", "context_loss", "B"),
    ("s3", "0", "", "A"),
    ("s3", "1", "hallucination", "B"),
    ("s4", "0", "", "A"),
    ("s4", "0", "", "B"),
]


def run(tmp_path: Path, labels: Path | None, *extra: str) -> tuple[int, Path]:
    res = result_md(tmp_path, (M.BEGIN, M.END), (M.BOSS_BEGIN, M.BOSS_END))
    argv = ["--from-cache", "--raw-dir", str(tmp_path / "raw"), "--result", str(res), *extra]
    argv += ["--labels", str(labels or tmp_path / "none.csv")]
    return M.main(argv), res


def results(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "raw" / RUN_ID / "results.json").read_text("utf-8"))


def test_tables_from_cache(tmp_path, capsys):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    rc, res_md = run(tmp_path, labels_csv(tmp_path / "l.csv", TWO_ANNOTATORS))
    assert rc == 0
    t1 = results(tmp_path)["table1"]
    assert t1["n_sentences"] == 4 and t1["n_labeled"] == 4
    # 主數字只算兩人一致的 3 句（PM 12/11）：s2 錯、被 C6 擋；s1、s4 對；s4 是 tempo 沒證據被誤擋
    assert t1["n_agreed"] == 3 and t1["n_disagree"] == 1
    o = t1["overall"]
    assert (o["wrong"], o["wrong_blocked"], o["right"], o["right_blocked"]) == (1, 1, 2, 1)
    assert o["right_blocked_no_evidence"] == 1
    assert t1["by_error_type"]["context_loss"] == {"wrong": 1, "blocked": 1}
    assert t1["by_check"] == {
        "evidence_unsupported": {"check": "evidence", "wrong": 0, "right": 1},
        "praise_contradicted": {"check": "praise", "wrong": 1, "right": 0},
    }
    # 不一致的句子列出來，附各自的答案與裁定
    assert t1["disagreements"][0]["sentence_id"] == f"{SID}:s3"
    assert t1["disagreements"][0]["labels"] == {"A": "right", "B": "hallucination"}
    # 每位標註者各自的率
    assert t1["per_annotator"]["B"]["wrong"] == 2 and t1["per_annotator"]["B"]["wrong_blocked"] == 2
    assert t1["agreement"]["n"] == 4 and t1["agreement"]["agree"] == 3
    # 表 2：同一批 System 2 的句子
    t2 = results(tmp_path)["table2"]["midterm_cc"]
    assert (t2["sessions"], t2["claims"], t2["verified"]) == (1, 5, 5)
    assert (t2["grounded"], t2["grounding_total"]) == (2, 2)
    text = res_md.read_text("utf-8")
    assert "Intercept rate | 100.0% (1/1)" in text and "False-block rate | 50.0% (1/2)" in text
    public, boss = text.split(M.BOSS_BEGIN)
    assert "hand-written text stays" in text and "\nold\n" not in public
    assert boss.startswith("\nold\n")  # 沒有 Boss 的影片：那段不動
    assert "Sentence type = the first rule" in text  # 切句與類型規則寫進結果頁
    assert "Cohen's kappa" in capsys.readouterr().out


def test_from_cache_twice_gives_the_same_numbers(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    labels = labels_csv(tmp_path / "l.csv", TWO_ANNOTATORS)
    run(tmp_path, labels)
    first = results(tmp_path)
    first_csv = (tmp_path / "raw" / RUN_ID / "sentences.csv").read_text("utf-8")
    run(tmp_path, labels)
    assert results(tmp_path) == first
    assert (tmp_path / "raw" / RUN_ID / "sentences.csv").read_text("utf-8") == first_csv


def test_no_labels_means_tbd(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    rc, res_md = run(tmp_path, None)
    assert rc == 0
    text = res_md.read_text("utf-8")
    assert "No human labels yet" in text and "Intercept rate | TBD (n=0)" in text


def test_single_annotator_is_not_in_the_main_numbers(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    labels = labels_csv(tmp_path / "l.csv", [r for r in TWO_ANNOTATORS if r[3] == "A"])
    rc, res_md = run(tmp_path, labels)
    assert rc == 0
    t1 = results(tmp_path)["table1"]
    assert t1["n_single"] == 4 and t1["n_agreed"] == 0
    assert t1["overall"]["wrong"] == 0 and t1["per_annotator"]["A"]["right"] == 3
    assert "Only one annotator (A)" in res_md.read_text("utf-8")


@pytest.mark.parametrize(
    "rows, message",
    [
        ([("s2", "1", "", "A")], "error_type"),
        ([("s2", "1", "made_up", "A")], "error_type"),
        ([("s1", "0", "hallucination", "A")], "error_type 要空白"),
        ([("s1", "maybe", "", "A")], "is_wrong"),
        ([("s1", "0", "", "A"), ("s1", "1", "hallucination", "A")], "標了兩次"),
        ([("s1", "0", "", "")], "annotator"),
    ],
)
def test_bad_labels_stop_the_run(tmp_path, capsys, rows, message):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    rc, _ = run(tmp_path, labels_csv(tmp_path / "l.csv", rows))
    assert rc == 2
    assert message in capsys.readouterr().err


def test_labels_must_match_this_run(tmp_path, capsys):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    p = tmp_path / "l.csv"
    p.write_text(
        ",".join(M.LABEL_FIELDS) + "\n"
        f"{SID}:s9,{SID},Not a sentence here.,0,,A\n"
        f"{SID}:s1,{SID},Changed text!,0,,A\n",
        encoding="utf-8",
    )
    rc, _ = run(tmp_path, p)
    err = capsys.readouterr().err
    assert rc == 2 and "s9: 這一輪沒有這一句" in err and "標註的句子和切出來的不同" in err


def test_fake_sessions_are_excluded_unless_allowed(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    write_session(tmp_path / "raw", "demo-stub", system1=TEXT, stub=True)
    rc, res_md = run(tmp_path, None)
    assert rc == 0
    r = results(tmp_path)
    assert r["sessions_by_category"] == {"midterm_cc": 1}
    assert r["excluded_fake"] == ["demo-stub: stub tool vision_pose_video"]
    rc, res_md = run(tmp_path, None, "--allow-fake")
    assert results(tmp_path)["sessions_by_category"] == {"midterm_cc": 2}
    assert "FAKE DATA — not evidence" in res_md.read_text("utf-8")


def test_fake_reasons():
    rep = load_json("report/with_system1.json")
    job = load_json("job/done.json")
    assert col.fake_reasons(job, rep) == []
    rep["meta"]["source"] = "fallback"
    rep["system1"]["model"] = "fake"
    rep["reps"][0]["checks"][0]["model"]["provider"] = "fake"
    got = col.fake_reasons(job, rep)
    assert "meta.source=fallback" in got and "system1 model fake" in got
    assert any(g.startswith("judge model fake/") for g in got)


def test_sessions_without_system1_are_counted_not_split(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    write_session(tmp_path / "raw", "demo-nocompare", report="report/all_verified.json")
    # 80 站（System 1 對照）失敗：text 是 null、error 一行；不切句，另外數
    failed = load_json("report/with_system1.json")
    failed["system1"] |= {"text": None, "error": "system1 call timed out after 60s"}
    write_session(tmp_path / "raw", "demo-s1-failed", report=failed)
    _, res_md = run(tmp_path, None)
    r = results(tmp_path)
    assert r["no_system1"] == 2 and r["system1_errors"] == 1 and r["table1"]["n_sentences"] == 4
    assert "(of which System 1 failed: 1)" in res_md.read_text("utf-8")


def test_label_files_for_annotators(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    run(tmp_path, None)
    d = tmp_path / "raw" / RUN_ID
    rows = list(csv.reader((d / "to_label.csv").open(encoding="utf-8")))
    assert tuple(rows[0]) == M.LABEL_FIELDS  # 只有標註欄，沒有查核結果（標註要獨立）
    assert rows[1] == [f"{SID}:s1", SID, "Great job!", "", "", ""]
    sheet = (d / "label_sheet.md").read_text("utf-8")
    assert "counted reps 6" in sheet and "unsupported" not in sheet
    spot = (d / "spotcheck.md").read_text("utf-8")
    assert spot.count(f"| {SID}:s") == 4  # 少於 10 句就全列


def test_private_sessions_stay_out_of_public_tables(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    write_session(tmp_path / "raw", "boss-0001", system1=TEXT, private=True,
                  sample={"category": "boss"})  # fmt: skip
    rc, res_md = run(tmp_path, None)
    assert rc == 0
    r = results(tmp_path)
    assert r["sessions_by_category"] == {"midterm_cc": 1} and r["private_sessions"] == 1
    assert "boss-0001" not in res_md.read_text("utf-8")
    assert (tmp_path / "raw" / RUN_ID / "private" / "to_label.csv").is_file()


def test_boss_labels_live_in_private(tmp_path, capsys):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    write_session(tmp_path / "raw", "boss-0001", system1=TEXT, private=True,
                  sample={"category": "boss"})  # fmt: skip
    # 放進公開那份 ⇒ 擋下來，講要放哪裡
    public = labels_csv(tmp_path / "l.csv", TWO_ANNOTATORS, session="boss-0001")
    rc, _ = run(tmp_path, public)
    assert rc == 2 and "raw/<run>/private/system1_claims.csv" in capsys.readouterr().err
    # 放在 private/ ⇒ 算 Boss 的表，結果頁只有數字
    labels_csv(tmp_path / "raw" / RUN_ID / "private" / M.PRIVATE_LABELS, TWO_ANNOTATORS,
               session="boss-0001")  # fmt: skip
    rc, res_md = run(tmp_path, labels_csv(tmp_path / "l.csv", TWO_ANNOTATORS))
    assert rc == 0
    priv = json.loads((tmp_path / "raw" / RUN_ID / "private" / "results.json").read_text("utf-8"))
    assert priv["table1"]["n_agreed"] == 3 and priv["table1"]["overall"]["wrong_blocked"] == 1
    assert results(tmp_path)["table1"]["n_agreed"] == 3  # 公開的表不受影響
    text = res_md.read_text("utf-8")
    assert "Boss videos (private" in text and "intercept rate 100.0% (1/1)" in text
    assert "boss-0001" not in text and "Keep your back straight" not in text.split("Boss videos")[1]


def test_llm_fallback_reports_are_counted_not_their_sentences(tmp_path):
    rep = load_json("report/with_system1.json")
    rep["meta"]["llm_fallback"] = True
    write_session(tmp_path / "raw", SID, system1=TEXT)
    write_session(tmp_path / "raw", "demo-fallback", report=rep)
    rc, res_md = run(tmp_path, None)
    assert rc == 0
    t2 = results(tmp_path)["table2"]["midterm_cc"]
    assert (t2["sessions"], t2["llm_fallback"], t2["claims"]) == (2, 1, 5)
    assert "LLM fallback (not counted)" in res_md.read_text("utf-8")


def test_gold_status():
    L = M.Label
    assert M.gold({"A": L(False, None, "")}) == ("single", None, None)
    assert M.gold({"A": L(True, "hallucination", ""), "B": L(False, None, "")})[0] == "disagree"
    assert M.gold({"A": L(True, "hallucination", ""), "B": L(True, "logic_error", "")}) == (
        "agree",
        True,
        M.TYPE_DISAGREE,
    )


def test_grounding_definition():
    rep = load_json("report/with_system1.json")
    assert M.grounding(rep) == (2, 2)
    rep["claims"][1]["evidence"] = []
    assert M.grounding(rep) == (1, 2)


def test_main_needs_api_or_from_cache(tmp_path, capsys):
    assert M.main(["--raw-dir", str(tmp_path)]) == 2
    assert "--api" in capsys.readouterr().err
    assert M.main(["--from-cache", "--raw-dir", str(tmp_path)]) == 2


# ---- 經 API 收資料（httpx 假傳輸，不起服務）--------------------------------------------------------


def fake_api(fail_video: str | None = None):
    state = {"polls": 0, "posts": []}
    report = load_json("report/with_system1.json")
    session = load_json("session/bicep_curl.json")

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if req.method == "POST" and path == "/api/jobs":
            body = req.content.decode("latin-1")
            state["posts"].append(body)
            if fail_video and fail_video in body:
                return httpx.Response(413, json={"error": {"code": "too_large"}})
            return httpx.Response(202, json={"job_id": f"job-{len(state['posts'])}"})
        if path.startswith("/api/jobs/"):
            n = path.rsplit("-", 1)[1]
            state["polls"] += 1
            done = state["polls"] % 2 == 0
            job = load_json("job/done.json" if done else "job/running_judge.json")
            job["job_id"], job["session_id"] = f"job-{n}", (f"sess-{n}" if done else None)
            return httpx.Response(200, json=job)
        if path.endswith("/report"):
            sid = path.split("/")[3]
            return httpx.Response(200, json={**report, "session_id": sid})
        if path.startswith("/api/sessions/"):
            return httpx.Response(200, json={**session, "session_id": path.split("/")[3]})
        return httpx.Response(404)

    return httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(handler)), state


def test_collect_through_the_api(tmp_path):
    vids = tmp_path / "videos"
    (vids / "bicep_curl").mkdir(parents=True)
    for name in ("a.mp4", "bad.mp4", "boss.mp4"):
        (vids / "bicep_curl" / name).write_bytes(b"\x00video")
    samples = [
        col.Sample("bicep_curl/a.mp4", "bicep_curl", "midterm_cc", "CC BY 3.0"),
        col.Sample("bicep_curl/missing.mp4", "bicep_curl", "midterm_cc"),
        col.Sample("bicep_curl/bad.mp4", "bicep_curl", "midterm_cc"),
        col.Sample("bicep_curl/boss.mp4", "bicep_curl", "boss"),
    ]
    client, state = fake_api(fail_video="bad.mp4")
    runner = col.ApiRunner(client, poll_s=0.01, sleep=lambda s: None)
    run_dir = tmp_path / "raw" / RUN_ID
    logs: list[str] = []
    got = col.collect(samples, runner, video_dirs={"*": vids}, run_dir=run_dir, compare=True,
                      lang="en", log=logs.append)  # fmt: skip
    assert got == {"public": ["sess-1"], "private": ["sess-3"], "failed": 2}
    assert 'name="compare"\r\n\r\ntrue' in state["posts"][0]
    assert (run_dir / "sessions" / "sess-1" / "report.json").is_file()
    assert (run_dir / "private" / "sessions" / "sess-3" / "session.json").is_file()
    fails = col.read_jsonl(run_dir / "failures.jsonl")
    assert [f["video"] for f in fails] == ["bicep_curl/missing.mp4", "bicep_curl/bad.mp4"]
    assert not any("boss.mp4" in line for line in logs)  # Boss 的檔名不印
    assert [s.video for s in col.read_samples(run_dir / "samples.csv")] == [
        s.video for s in samples if s.category != "boss"
    ]
    recs = col.load_records(run_dir)
    assert [(r.session_id, r.private) for r in recs] == [("sess-1", False), ("sess-3", True)]


def test_job_failure_and_timeout(tmp_path):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            return httpx.Response(202, json={"job_id": "j"})
        job = load_json("job/running_judge.json")
        return httpx.Response(200, json=job)

    client = httpx.Client(base_url="http://api.test", transport=httpx.MockTransport(handler))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    runner = col.ApiRunner(client, poll_s=1.0, timeout_s=3.0, sleep=lambda s: None)
    with pytest.raises(col.GCError, match="超過"):
        runner.run(video, "bicep_curl", compare=True, lang="en")

    failed = load_json("job/failed.json")
    client = httpx.Client(
        base_url="http://api.test",
        transport=httpx.MockTransport(
            lambda r: (
                httpx.Response(202, json={"job_id": "j"})
                if r.method == "POST"
                else httpx.Response(200, json=failed)
            )
        ),
    )
    with pytest.raises(col.JobFailed, match="failed: timeout") as err:
        col.ApiRunner(client, sleep=lambda s: None).run(video, "x", compare=False, lang="en")
    assert err.value.codes == ["timeout"]


def gate_failed_job() -> dict:
    """60 站出站守門擋下（根據率不是 100%）的工作：合約 failed.json 改成 verify 那一站失敗。"""
    job = load_json("job/failed.json")
    gate = {"code": "grounding_below_100", "message": "grounding 1/2 = 50.0%"}
    for st in job["stages"]:
        st["state"], st["error"] = ("failed", gate) if st["id"] == "verify" else ("done", None)
    job["error"] = {"code": "station_failed", "message": "verify failed"}  # 工作層的代碼不一定一樣
    return job


def test_failure_codes_include_the_failed_stage():
    assert col.failure_codes(load_json("job/failed.json")) == ["timeout"]
    assert col.failure_codes(gate_failed_job()) == ["station_failed", "grounding_below_100"]
    assert col.failure_codes(load_json("job/done.json")) == []


def test_grounding_gate_failures_are_counted_in_table2(tmp_path):
    write_session(tmp_path / "raw", SID, system1=TEXT)
    fails = [
        {"video": "a.mp4", "category": "midterm_cc", "error": "JobFailed: x",
         "codes": col.failure_codes(gate_failed_job())},
        {"video": "b.mp4", "category": "midterm_cc", "error": "video not found"},
    ]  # fmt: skip
    (tmp_path / "raw" / RUN_ID / "failures.jsonl").write_text(
        "\n".join(json.dumps(f) for f in fails), encoding="utf-8"
    )
    rc, res_md = run(tmp_path, None)
    t2 = results(tmp_path)["table2"]["midterm_cc"]
    assert rc == 0 and (t2["sessions"], t2["failed"], t2["grounding_gate"]) == (1, 2, 1)
    assert "| midterm_cc | 1 | 2 | 1 | 0 | 5 |" in res_md.read_text("utf-8")


def test_copy_call_logs_filters_by_session(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    rows = [{"session_id": s, "model": "m"} for s in ("a", "b", "boss", None)]
    for name in ("llm_calls.jsonl", "judge_calls.jsonl"):
        (runs / name).write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    out = tmp_path / "run"
    counts = col.copy_call_logs(runs, out, {"a"}, {"boss"})
    assert counts["llm_calls.jsonl"] == {"public": 1, "private": 1}
    assert col.read_jsonl(out / "judge_calls.jsonl") == [{"session_id": "a", "model": "m"}]
    assert col.read_jsonl(out / "private" / "llm_calls.jsonl")[0]["session_id"] == "boss"


@pytest.mark.parametrize(
    "line, message",
    [
        ("/abs/v.mp4,bicep_curl,midterm_cc", "相對"),
        ("../v.mp4,bicep_curl,midterm_cc", "相對"),
        ("v.mp4,bicep_curl,youtube", "category"),
        ("v.mp4,,midterm_cc", "不能空白"),
    ],
)
def test_read_samples_rejects(tmp_path, line, message):
    p = tmp_path / "s.csv"
    p.write_text("video,exercise,category\n" + line + "\n")
    with pytest.raises(col.GCError, match=message):
        col.read_samples(p)


def test_midterm_sample_list_is_valid():
    samples = col.read_samples(M.HERE / "samples_midterm_cc.csv")
    assert len(samples) == 9
    assert {s.exercise for s in samples} == {"bicep_curl", "squat"}
    assert all(s.license and s.source_url for s in samples)


def test_update_between_refuses_without_markers(tmp_path):
    p = tmp_path / "R.md"
    p.write_text("no markers")
    with pytest.raises(col.GCError, match="標記"):
        col.update_between(p, M.BEGIN, M.END, "x")


def test_second_pass_keeps_the_first_meta(tmp_path):
    run_dir = tmp_path / "run"
    col.write_meta(run_dir, experiment="X11b", n_samples=9)
    col.write_meta(run_dir, experiment="X11b", n_samples=1)
    meta = col.read_meta(run_dir)
    assert meta["run_id"] == "run" and meta["n_samples"] == 9
    assert [p["n_samples"] for p in meta["passes"]] == [1]
    assert not any(part.startswith("/") for part in meta["command"].split())


def test_meta_command_hides_hosts_and_paths():
    got = col.safe_argv(
        ["experiments/X11b_intercept_rate/run.py", "--api", "http://203.0.113.20:8000",
         "--api=https://x.trycloudflare.com", "--video-dir=/srv/data/clips",
         "--samples", "/mnt/someone/boss.csv", "--machine", "Mac mini M4", "--lang", "en"]
    )  # fmt: skip
    assert got == ["run.py", "--api", "<api>", "--api=<api>", "--video-dir=clips",
                   "--samples", "boss.csv", "--machine", "Mac mini M4", "--lang", "en"]  # fmt: skip


def test_real_system1_station_output_feeds_x11b(tmp_path):
    """80 站（ROY-666，已合併）真的產生的 system1 區塊，X11b 讀得到、切得出句子；
    FakeClient 的 model 是 "fake" ⇒ 這一場被認成假資料，不加 --allow-fake 就不算。"""
    import asyncio
    import importlib

    from groundedcoach.config import load_settings
    from groundedcoach.llm.call_log import CallLogger
    from groundedcoach.llm.client import FakeClient

    station = importlib.import_module("groundedcoach.agents.stations.80_system1_compare").station
    logger = CallLogger(tmp_path / "llm_calls.jsonl")
    client = FakeClient(TEXT, settings=load_settings(), logger=logger)
    station.client_factory = lambda: client
    try:
        block = asyncio.run(station._ask(load_json("session/bicep_curl.json"), "en"))
    finally:
        del station.client_factory  # 回到類別上的正式設定
    assert block["text"] == TEXT and block["model"] == "fake" and block["error"] is None
    rep = load_json("report/with_system1.json")
    rep["system1"] = block
    write_session(tmp_path / "raw", SID, report=rep)
    rc, _ = run(tmp_path, None)
    r = results(tmp_path)
    assert rc == 0 and r["excluded_fake"] == [f"{SID}: system1 model fake"]
    assert r["table1"]["n_sentences"] == 0
    run(tmp_path, None, "--allow-fake")
    assert results(tmp_path)["table1"]["n_sentences"] == 4
    rows = list(
        csv.DictReader((tmp_path / "raw" / RUN_ID / "sentences.csv").open(encoding="utf-8"))
    )
    assert [r["sentence"] for r in rows] == list(SENTS.values())


def test_collect_against_the_real_d1e_api(tmp_path, monkeypatch):
    """ROY-682（D1e）已合併：真的 API（uvicorn 綁真埠，內建的 fixture runner）→ 收資料 → X11b。

    fixture runner 的工具呼叫都標 stub ⇒ 這一場一定被認成假資料，主數字不算。
    """
    import sys

    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import ApiSettings
    from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
    from tests.api import fake_report_store
    from tests.api.conftest import LiveServer
    from tests.fixtures.llm.synth_video import write_synth_mp4

    monkeypatch.setenv("GC_API_OPEN", "1")
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    for name, mod in fake_report_store.modules().items():  # 真的存檔層不在時才裝替身
        monkeypatch.setitem(sys.modules, name, mod)
    fake_report_store.calls.clear()
    settings = ApiSettings(
        runs_dir=tmp_path / "runs",
        exercises_dir=EXERCISES_DIR,
        port=8080,
        open=True,
        contracts_dir=REPO_ROOT / "contracts",
    )
    videos = tmp_path / "videos"
    (videos / "bicep_curl").mkdir(parents=True)
    write_synth_mp4(videos / "bicep_curl" / "clip.mp4", seconds=0.5, fps=10, w=160, h=120)
    run_dir = tmp_path / "raw" / RUN_ID
    with LiveServer(create_app(settings)) as srv, httpx.Client(base_url=srv.url) as client:
        got = col.collect(
            [col.Sample("bicep_curl/clip.mp4", "bicep_curl", "midterm_cc")],
            col.ApiRunner(client, poll_s=0.05, timeout_s=15),
            video_dirs={"*": videos},
            run_dir=run_dir,
            compare=True,
            lang="en",
            log=lambda m: None,
        )
    assert got["failed"] == 0 and len(got["public"]) == 1
    sid = got["public"][0]
    if fake_report_store.is_active():  # 報告存在送出工作的使用者底下
        assert (col.USER_ID, sid) in fake_report_store.calls
    (rec,) = col.load_records(run_dir)
    assert rec.session["session_id"] == sid and rec.report["session_id"] == sid
    assert any(reason.startswith("stub tool") for reason in rec.fake)
    rc, _ = run(tmp_path, None)
    assert rc == 0 and results(tmp_path)["excluded_fake"][0].startswith(f"{sid}: stub tool")
