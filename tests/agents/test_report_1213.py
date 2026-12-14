"""ROY-759：12/13 真後端那一份報告的三個 bug（固定句自相矛盾、已查核的句子引用不能講的檢查、
中文報告混英文）。

夾具 tests/fixtures/coach/side_curl_1213.json 是那一場的事實：session（側面片、10 下）、決策模型
逐下的答案、休息建議、當時 Coach 語言模型的原始輸出。upper_arm_swing 每下選 none（或 slight）、
large 0.10–0.20：當時 C8 只看被選項目，寫成沒把握（can_say=false）；ROY-759 P0-2 改成和合約一樣
看選項加總後是「沒有」，規則也沒旗標 ⇒ 一致、能說。
報告走真的 50 Coach → 60 Verify → 62 逐下檢查三站（流程總管＋記憶體內的 MCP），語言模型是
X16 的 FakeClient，照當時的輸出回答。合約用 contracts/scripts/validate.ts（Zod，和前端驗的同一份）。
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from groundedcoach.agents import JobContext, McpCaller, job_state, run_stations
from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.orchestrator import load_stations
from groundedcoach.agents.verifier_agent import verify_report
from groundedcoach.config import EXERCISES_DIR, Settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import write_session
from groundedcoach.llm.client import FakeClient
from groundedcoach.mcp.servers.verifier import check_claim as real_check_claim
from groundedcoach.verifier.rewrite import Rewriter
from tests.agents.coach_data import FIX, ROOT, RULES, load
from tests.api.conftest import needs_zod, zod_errors

FIXTURE = FIX / "side_curl_1213.json"
QUESTIONS = ROOT / "src/groundedcoach/exercises/bicep_curl/questions.json"
STATIONS = ROOT / "src/groundedcoach/agents/stations"
JOB = "job-roy759"

# 3 個以上連續英文單字（規則代號、模型名稱這類帶底線、斜線、數字的代號不算字）
_EN_RUN = re.compile(r"[A-Za-z][A-Za-z'’]*(?:[ ,;:\-]+[A-Za-z][A-Za-z'’]*){2,}")


def fx() -> dict:
    return load(FIXTURE)


def judge_by_rep(f: dict) -> dict[int, list[dict]]:
    return {int(k): v for k, v in f["judge_results"].items()}


def rule_messages() -> list[str]:
    """規則檔每條規則「要改」的訊息（兩種語言），切成逗號、分號隔開的片段。"""
    out = []
    for fc in load(RULES)["form_checks"]:
        for msg in fc["message"].values():
            out += [p.strip() for p in re.split(r"[，,；;。.]", msg) if len(p.strip()) >= 4]
    return out


def sentences(report: dict) -> list[str]:
    """報告裡給人讀的句子（含被拿掉、不顯示的句子）。"""
    out = [report["summary"], report["next_set_tip"], report["sections"]["next_set"]["rest_basis"]]
    out += [c["text"] for c in report["claims"] + report["removed"]]
    out += [c["reason"] for c in report["cannot_judge"]]
    return out


def english_runs(report: dict) -> list[str]:
    return [m.group(0) for s in sentences(report) for m in _EN_RUN.finditer(s)]


def cited_cannot_say(report: dict) -> list[tuple[str, str]]:
    """合約 Report 的規則（Python 版，CI 沒有 node 也驗得到）：不是 undecidable 的句子，
    引用的檢查 can_say 不能是 false。回違規的（句子 id, 檢查 id）。"""
    rows = {c["check_id"]: c for rep in report["reps"] for c in rep["checks"]}
    return [
        (c["id"], cid)
        for c in report["claims"]
        if c["verifier"]["status"] != "undecidable"
        for cid in c["check_ids"]
        if rows.get(cid, {}).get("cross_check", {}).get("can_say") is False
    ]


def did_well(report: dict) -> dict | None:
    sid = report["sections"]["did_well"]
    return next((c for c in report["claims"] if c["id"] == sid), None)


# ---- 走三站 ------------------------------------------------------------------------------


def _mcp(f: dict, real_profile: FastMCP | None = None) -> FastMCP:
    """real_profile：真的 profile server（背景、policy 照 GC_DATA_DIR 的檔）；沒給用回夾具 policy 的假站。"""
    main = FastMCP("main")
    session = FastMCP("session")
    profile = FastMCP("profile")
    standards = FastMCP("standards")
    coach = FastMCP("coach")
    verifier = FastMCP("verifier")

    @session.tool(name="get_session", annotations={"readOnlyHint": True})
    def get_session(session_id: str) -> dict:
        return f["session"]

    @profile.tool(name="get_policy", annotations={"readOnlyHint": True})
    def get_policy(user_id: str, exercise: str, lang: str | None = None) -> dict:
        return f["policy"]

    @standards.resource("gc://rules/{exercise}", mime_type="application/json")
    def rules(exercise: str) -> str:
        return RULES.read_text(encoding="utf-8")

    @coach.prompt(name="report")
    def report(session_id: str, user_id: str, lang: str = "en") -> str:
        return f"Write the report sentences in {lang}."

    @verifier.prompt(name="rewrite")
    def rewrite(session_id: str, claim_text: str, reason_code: str) -> str:
        return "Rewrite the sentence."

    # 查核經 MCP（ROY-788）：真的 verifier_check_claim，讀 GC_RUNS_DIR/sessions 的 session 檔
    verifier.tool(name="check_claim", annotations={"readOnlyHint": True})(real_check_claim)

    for name, sub in (
        ("session", session),
        ("profile", real_profile or profile),
        ("standards", standards),
        ("coach", coach),
        ("verifier", verifier),
    ):
        main.mount(sub, namespace=name)
    return main


REPORT_STATIONS = ("50_coach.py", "60_verify.py", "62_rep_checks.py")


def run_job(
    tmp_path: Path,
    monkeypatch,
    f: dict,
    lang: str,
    coach_reply: Any,
    real_profile: FastMCP | None = None,
    names: tuple[str, ...] = REPORT_STATIONS,
) -> tuple[JobContext, list]:
    """照順序跑 names 這幾站（預設 50 Coach → 60 Verify → 62 逐下檢查）；回 (ctx, records)，不檢查結果。
    coach_reply 是 None：不叫語言模型。"""
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    write_session(f["session"], tmp_path / "runs")  # 正式流程由分析那一站寫這個檔
    stations = tmp_path / "stations"
    stations.mkdir(exist_ok=True)
    for name in names:
        shutil.copy(STATIONS / name, stations / name)
    runs = tmp_path / "llm"
    coach_client = (
        None
        if coach_reply is None
        else FakeClient(json_reply=lambda m, model: coach_reply, settings=Settings(runs_dir=runs))
    )
    rewrite_client = FakeClient(
        json_reply=lambda m, model: {"text": "Rewritten."}, settings=Settings(runs_dir=runs)
    )
    coach = next(s.station for s in load_stations(stations) if s.station.name == "coach")
    coach.client = coach_client

    async def main() -> tuple[JobContext, list]:
        async with Client(_mcp(f, real_profile)) as c:
            ctx = JobContext(
                job_id=JOB,
                user_id=f["session"]["user_id"],
                session_id=f["session"]["session_id"],
                exercise="bicep_curl",
                lang=lang,
                mcp=McpCaller(c, job_id=JOB),
                data={
                    "session": f["session"],
                    "rules": load(RULES),
                    "questions": load(QUESTIONS),
                    "judge_results": judge_by_rep(f),
                    "rest_advice": f["rest_advice"],
                    "llm_client": rewrite_client,
                },
            )
            records = await run_stations(ctx, stations_dir=stations, mode="sequential")
            return ctx, records

    return asyncio.run(main())


def run_report(
    tmp_path: Path,
    monkeypatch,
    f: dict,
    lang: str,
    coach_reply: Any,
    real_profile: FastMCP | None = None,
    keep: dict | None = None,
) -> dict:
    """50 Coach → 60 Verify → 62 逐下檢查；回最後的 ctx.report。coach_reply 是 None：不叫語言模型。
    keep 給了就放進 ctx、records。"""
    ctx, records = run_job(tmp_path, monkeypatch, f, lang, coach_reply, real_profile)
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]
    assert [r.name for r in records] == ["coach", "verify", "rep_checks"]
    if keep is not None:
        keep.update(ctx=ctx, records=records)
    return ctx.report


@pytest.fixture
def report_zh(tmp_path, monkeypatch) -> dict:
    f = fx()
    return run_report(tmp_path, monkeypatch, f, "zh", f["coach_reply"])


# ---- 1. 12/13 的事實 → 報告通過合約 ------------------------------------------------------


@needs_zod
@pytest.mark.parametrize("lang", ["zh", "en"])
def test_1213_report_passes_the_contract(tmp_path, monkeypatch, lang):
    f = fx()
    reply = f["coach_reply"] if lang == "zh" else None
    report = run_report(tmp_path, monkeypatch, f, lang, reply)
    print(
        "claims",
        [(c["id"], c["section"], c["verifier"]["status"], c["text"]) for c in report["claims"]],
    )
    assert zod_errors("Report", report, tmp_path / "zod") == []


class _Prompts:
    """和 _mcp 的 verifier_rewrite 同一句提示詞（直接呼叫那條不經 MCP）。"""

    async def get_prompt(self, name, arguments=None):
        from types import SimpleNamespace as NS

        text = "Rewrite the sentence."
        return NS(messages=[NS(role="user", content=NS(type="text", text=text))])


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_1213_verify_through_mcp_matches_the_direct_call(tmp_path, monkeypatch, lang):
    """ROY-788：12/13 那一場經 60 Verifier 查核，每一句都經 MCP 的 verifier_check_claim（帶模型結果、
    引用的檢查）；報告和每句經過，和程序內直接呼叫 verify_report 一模一樣：同樣放行、擋下、原因。"""
    from tests.agents.test_verifier_agent import capture_verify_report

    calls = capture_verify_report(monkeypatch)
    f = fx()
    keep: dict = {}
    report = run_report(
        tmp_path, monkeypatch, f, lang, f["coach_reply"] if lang == "zh" else None, keep=keep
    )
    ((draft, session, rules, kw, via_mcp),) = calls
    verify = next(r for r in keep["records"] if r.name == "verify")
    checks = [c for c in verify.tool_calls if c.name == "verifier_check_claim"]
    rechecks = sum(o.recheck is not None for o in via_mcp.outcomes)
    assert len(checks) == len(draft["claims"]) + rechecks > 0 and all(c.ok for c in checks)
    print("statuses", [(o.sentence_id, o.status, o.reason_code) for o in via_mcp.outcomes])

    client = FakeClient(
        json_reply=lambda m, model: {"text": "Rewritten."},
        settings=Settings(runs_dir=tmp_path / "llm_direct"),
    )
    rw = Rewriter(_Prompts(), client, session_id=session["session_id"], lang=lang, timeout_s=20.0)
    direct = asyncio.run(
        verify_report(draft, session, rules, rewriter=rw, judge_results=kw["judge_results"])
    )
    assert via_mcp.report == direct.report
    assert via_mcp.outcomes == direct.outcomes
    no_reps = [{k: v for k, v in r.items() if k != "reps"} for r in (report, direct.report)]
    assert no_reps[0] == no_reps[1]  # 62 之後只換了 reps


def test_1213_verified_sentences_cite_only_checks_that_can_be_said(report_zh):
    assert cited_cannot_say(report_zh) == []


def test_1213_upper_arm_rule_ok_and_model_says_no_is_not_uncertain(report_zh):
    """ROY-759 P0-2：12/13 驗收報告的上臂晃動寫「無法判斷：模型不確定（機率在兩個門檻之間）」，
    但同一列「是」的機率 0.12、門檻 0.7／0.3，規則也說沒問題。

    模型每下選 none（或 slight），large 0.10–0.20，none＋slight 0.78–0.88。裁定表把 slight 當成
    沒有（PM 12/11），合約的單選題 verdict 看選項加總：「有」≤ 0.3、「沒有」≥ 0.7 ⇒ 沒有。
    規則沒旗標＋模型沒有 ⇒ 裁定表那一列是 agree、能說、outcome ok。
    """
    rows = [c for r in report_zh["reps"] for c in r["checks"] if c["rule_id"] == "upper_arm_swing"]
    assert len(rows) == 10
    for c in rows:
        m = c["model"]
        assert (c["rule"]["flagged"], m["verdict"]) == (False, "no"), c["check_id"]
        assert m["probability"] <= m["threshold_no"], c["check_id"]
        assert c["cross_check"] == {"status": "agree", "reason_code": None, "can_say": True}, c
        assert c["outcome"] == "ok", c["check_id"]


def test_1213_no_row_says_uncertain_when_the_model_verdict_is_not(report_zh):
    """每一列：模型的 verdict 是 yes／no 時，查核不能寫 model_uncertain（同一列前後要一致）。"""
    bad = [
        (c["check_id"], c["model"]["verdict"], c["model"]["probability"])
        for r in report_zh["reps"]
        for c in r["checks"]
        if c["cross_check"]["reason_code"] == "model_uncertain"
        and (c["model"] or {}).get("verdict") != "uncertain"
    ]
    assert bad == []


# ---- 2. 「做得好」不含任何要改的規則訊息 ------------------------------------------------------


def test_1213_did_well_has_no_fix_message(report_zh):
    good = did_well(report_zh)
    assert good is not None
    hits = [m for m in rule_messages() if m.lower() in good["text"].lower()]
    assert hits == [], good["text"]


def _agreeing_upper_arm(f: dict) -> dict:
    """同一場，但決策模型每下都很確定上臂沒晃（none 0.9）：上臂晃動這條每下都通過。"""
    f = copy.deepcopy(f)
    for rows in f["judge_results"].values():
        for r in rows:
            if r["question_id"] == "upper_arm_swing":
                r["choice"] = "none"
                r["probabilities"] = {
                    "none": 0.9,
                    "slight": 0.05,
                    "large": 0.03,
                    "cannot_tell": 0.02,
                }
                r["confidence"] = 0.9
                r["verdict"] = "none"
    return f


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_did_well_from_a_passing_rule_is_not_its_fix_message(tmp_path, monkeypatch, lang):
    """有一條規則每下都通過時，「做得好」指到它，但句子不能是那條規則「要改」的訊息。"""
    report = run_report(tmp_path, monkeypatch, _agreeing_upper_arm(fx()), lang, None)
    good = did_well(report)
    assert good is not None and good["rule_id"] == "upper_arm_swing", good
    assert good["verifier"]["status"] == "verified"
    hits = [m for m in rule_messages() if m.lower() in good["text"].lower()]
    assert hits == [], good["text"]
    assert cited_cannot_say(report) == []


@needs_zod
def test_did_well_from_a_passing_rule_passes_the_contract(tmp_path, monkeypatch):
    report = run_report(tmp_path, monkeypatch, _agreeing_upper_arm(fx()), "zh", None)
    assert zod_errors("Report", report, tmp_path / "zod") == []


# ---- 3. 引用 can_say=false 檢查的句子不會是 verified ------------------------------------------


def _uncertain_upper_arm(f: dict) -> dict:
    """同一場，但決策模型每下都真的沒把握：上臂晃動「有」0.40，落在 0.3 和 0.7 中間。"""
    f = copy.deepcopy(f)
    for rows in f["judge_results"].values():
        for r in rows:
            if r["question_id"] == "upper_arm_swing":
                r["choice"] = "none"
                r["probabilities"] = {
                    "none": 0.45,
                    "slight": 0.10,
                    "large": 0.40,
                    "cannot_tell": 0.05,
                }
                r["confidence"] = 0.45
    return f


def test_sentence_citing_a_cannot_say_check_is_not_verified():
    """「做得好」只看規則挑出上臂晃動（每下都沒觸發），但決策模型每下都沒把握（can_say=false）。
    直接交給查核：不能標 verified。12/13 的原值照合約其實是「沒有」（見 P0-2 那條），這裡換成真的沒把握。"""
    f = _uncertain_upper_arm(fx())
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"], lang="zh"
    )
    assert draft.did_well is not None and draft.did_well.rule_id == "upper_arm_swing"
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    out = asyncio.run(
        verify_report(
            draft.to_report(), f["session"], rules, rewriter=None, judge_results=judge_by_rep(f)
        )
    ).report
    s = next(c for c in out["claims"] + out["removed"] if c["id"] == draft.did_well.id)
    assert s["verifier"]["status"] == "undecidable", s["verifier"]
    assert s["verifier"]["reason_code"] == "model_uncertain"
    assert out["sections"]["did_well"] is None


# ---- 4. 中文報告沒有一句含 3 個以上連續英文單字 ---------------------------------------------


def test_1213_zh_report_has_no_english_sentences(report_zh):
    print("sentences", sentences(report_zh))
    assert english_runs(report_zh) == []


def test_1213_zh_next_set_tip_and_removed_sentences_are_chinese(report_zh):
    """當時英文的兩句：下一組那句（固定句）、被拿掉的那句（語言模型照提示詞的英文例句寫）。"""
    assert not re.search(r"[A-Za-z]{2,}", report_zh["next_set_tip"]), report_zh["next_set_tip"]
    for c in report_zh["removed"]:
        assert not re.search(r"[A-Za-z]{2,}", c["text"]), c["text"]
    assert not any(re.search(r"[A-Za-z]{2,}", c["reason"]) for c in report_zh["cannot_judge"])


# ---- 5. 英文從哪來：從源頭照報告語言輸出 ----------------------------------------------------


def test_zh_cannot_judge_templates_have_no_english_or_numbers():
    """「下一組」那句英文是 verifier/templates.py 的固定句：每個原因代碼都要有中文句。"""
    from groundedcoach.verifier.outcome import REASON_CODES
    from groundedcoach.verifier.templates import CROSS_CHECK_CODES, TEMPLATES_ZH, template_for

    codes = set(REASON_CODES) | set(CROSS_CHECK_CODES)
    assert codes <= set(TEMPLATES_ZH), sorted(codes - set(TEMPLATES_ZH))
    for code in codes:
        for topic in ("trunk_swing", "made_up_topic"):
            text = template_for(code, topic=topic, view="34", lang="zh")
            assert not re.search(r"[A-Za-z0-9]", text), (code, text)
    assert template_for("rule_model_disagree", topic="trunk_swing", lang="zh") == (
        "「身體擺動」判斷不了：規則和決策模型的結果不一致。"
    )


def test_every_topic_in_the_exercise_folders_has_a_chinese_name():
    """中文報告點名的項目（規則、看不到的項目、不對到規則的題、關節）都要有中文名字。"""
    from groundedcoach.config import EXERCISES_DIR
    from groundedcoach.verifier.templates import TOPIC_NAMES_ZH

    missing = []
    for folder in sorted(p for p in EXERCISES_DIR.iterdir() if (p / "rules.json").is_file()):
        rules = load(folder / "rules.json")
        ids = [fc["id"] for fc in rules["form_checks"]] + list(rules.get("unobservable") or [])
        ids += [j for fc in rules["form_checks"] for j in fc.get("required_joints") or []]
        qpath = folder / "questions.json"
        if qpath.is_file():
            ids += [q["id"] for q in load(qpath)["questions"] if q.get("maps_to_rule") is None]
        missing += [f"{folder.name}:{i}" for i in ids if i not in TOPIC_NAMES_ZH]
    assert [m for m in missing if not m.endswith((":nose", ":ear"))] == []
    for name in TOPIC_NAMES_ZH.values():
        assert not re.search(r"[A-Za-z0-9]", name), name


def test_zh_coach_sentence_with_english_falls_back_to_the_built_in_sentence():
    """被拿掉的那句是 Coach 語言模型寫的（照提示詞的英文例句 "try to ..."）：中文報告不收英文。"""
    from groundedcoach.agents.coach import apply_llm_output, check_text

    f = fx()
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"], lang="zh"
    )
    fix = draft.to_fix[0]
    bad = "第 4、9 下Try to keep the body still and move only the elbows."
    assert check_text(fix, bad, draft) == "not_in_report_language:Try"
    applied = apply_llm_output(draft, f["coach_reply"])
    assert fix.text == fix.default_text == "身體不要擺，只動手肘（第 4、9 下）。"
    assert draft.next_set_sentence.text == "下一組：身體不要擺，只動手肘。先休息 125 秒。"
    assert {"code": "text_rejected", "message": f"{fix.id}: not_in_report_language:Try",
            "rule_id": "trunk_swing"} in applied.errors  # fmt: skip


def test_zh_did_well_with_the_fix_message_falls_back():
    """做得好的句子用了規則「要改」的訊息（12/13 語言模型照抄的那句）：退回內建的句子。"""
    from groundedcoach.agents.coach import check_text

    f = _agreeing_upper_arm(fx())
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"], lang="zh"
    )
    good = draft.did_well
    assert good is not None and good.rule_id == "upper_arm_swing"
    problem = check_text(good, "10 下都做到：上臂晃動過大，手肘貼緊身體。", draft)
    assert problem is not None and problem.startswith("fix_cue_in_did_well:")
    assert check_text(good, good.default_text, draft) is None


def test_zh_rewrite_with_english_is_not_kept(tmp_path):
    """中文報告：改寫回來的句子帶英文（數字、查核都對）也不收，換中文固定句。"""
    from tests.fixtures.verifier import d6b3

    report = d6b3.draft()
    report["lang"] = "zh"
    fixed = "You completed 6 reps in this set."  # 英文報告會收的改寫（test_verifier_agent 驗收 2）

    async def rewriter(claim, verdict, facts):
        from groundedcoach.verifier.rewrite import RewriteAttempt

        return RewriteAttempt(fixed, None, 1)

    out = asyncio.run(verify_report(report, d6b3.session(), d6b3.rules(), rewriter=rewriter)).report
    s1 = next(c for c in out["claims"] + out["removed"] if c["id"] == "s1")
    assert s1["verifier"]["status"] == "undecidable"
    assert "not_in_report_language" in s1["verifier"]["reason"]
    zh = "這組的次數沒辦法從影片確認。"
    assert {"topic": "count_contradicted", "reason": zh} in out["cannot_judge"]
    overview = out["sections"]["overview"]["sentence_id"]
    assert next(c for c in out["claims"] if c["id"] == overview)["text"] == zh


# ---- 6. 審查第 1 輪 P1-1：「做得好」的檢查名稱不能是缺點的名字 ------------------------------


def _passing_session(rules: dict, rid: str, n: int = 3) -> dict:
    """只有 rid 這條規則、每一下都在門檻內（rule_checks 說 ok）的 session。"""
    fc = next(f for f in rules["form_checks"] if f["id"] == rid)
    view = (fc.get("applicable_views") or fc.get("required_view") or ["side"])[0]
    ok = fc["value"] / 2 if fc["op"] in (">", ">=") else fc["value"] + 1
    check = {"rule_id": rid, "status": "ok", "reason": None, "feature": fc["feature"],
             "op": fc["op"], "threshold": fc["value"], "value": ok, "triggered_by": None}  # fmt: skip
    reps = [
        {
            "rep": i,
            "counted": True,
            "reject_reason": None,
            "view": view,
            "flags": [],
            fc["feature"]: ok,
            "rule_checks": [check],
        }  # fmt: skip
        for i in range(1, n + 1)
    ]
    summary = {"reps_counted": n, "reps_rejected": 0, "duration_sec": 6.0, "dominant_view": view}
    return {"session_id": "s_pass", "user_id": "demo_user", "exercise": rules["exercise"],
            "summary": summary, "reps": reps}  # fmt: skip


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_did_well_built_in_sentence_of_every_rule_has_no_fix_cue(lang):
    """每個動作資料夾的每條規則：每下都通過時，「做得好」的內建句不含 _fix_cues 的任何片段，
    而且 Coach 的檢查收得下它（例：深蹲每下都蹲夠深，不能寫「通過「蹲得不夠深」這項檢查」）。"""
    from groundedcoach.agents.claims import _fix_cues, normalize_rules
    from groundedcoach.agents.coach import check_text
    from groundedcoach.config import EXERCISES_DIR
    from groundedcoach.verifier.templates import check_name

    bad = []
    for path in sorted(EXERCISES_DIR.glob("*/rules.json")):
        rules = load(path)
        for fc in rules["form_checks"]:
            rid = fc["id"]
            draft = build_candidates(
                _passing_session(rules, rid), rules, None, f_policy(), None, lang=lang
            )
            good = draft.did_well
            where = f"{path.parent.name}:{rid}"
            if good is None or good.rule_id != rid:
                bad.append((where, "did_well not on this rule", good and good.rule_id))
                continue
            if check_name(rid, lang) is None:  # 新規則要在 CHECK_NAMES 補中性名稱
                bad.append((where, "no neutral name in CHECK_NAMES", None))
            cues = _fix_cues(normalize_rules(rules), rid)
            hits = [c for c in cues if c.casefold() in good.default_text.casefold()]
            problem = check_text(good, good.default_text, draft)
            if hits or problem:
                bad.append((where, good.default_text, hits or problem))
    assert bad == []


def f_policy() -> dict:
    return fx()["policy"]


# ---- 7. 審查第 1 輪 P1-2：英文背景、有傷病，中文報告的提醒句也要是中文 ------------------------


def test_zh_report_with_english_profile_and_shoulder_injury_has_no_english(tmp_path, monkeypatch):
    """背景 lang＝en、肩傷（escalate_joints 有 shoulder），報告 lang＝zh：要改的句子後面由程式補的
    提醒句照報告的語言（Coach 讀 policy 時帶 lang）。profile、policy 用真的 profile server。"""
    from groundedcoach.mcp.servers.profile import make_server

    data = tmp_path / "data"
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    profile = {**load(ROOT / "tests/fixtures/persona/user_profile/demo_injured.json"), "lang": "en"}
    path = data / "users" / "demo_injured" / "profile.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
    f = fx()
    f["session"]["user_id"] = "demo_injured"
    report = run_report(tmp_path, monkeypatch, f, "zh", None, real_profile=make_server())
    fix = [c for c in report["claims"] + report["removed"] if c["section"] == "to_fix"]
    print("to_fix", [(c["verifier"]["status"], c["text"]) for c in fix])
    assert fix and all("肩膀不要聳起或往前推；肩痛就停下來。" in c["text"] for c in fix)
    assert english_runs(report) == []
