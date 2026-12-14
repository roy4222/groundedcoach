"""D6b3：每句都查，不過就改寫一次，再不過就換成「無法判斷」的固定句。

驗收 1–6、8、9 在這裡：三種注入錯句（自編 rule_id、有旗標卻說 perfect、次數寫錯）、改寫成功、
改寫一次還不過、改寫的數字不在事實裡、語言模型逾時、提示詞來自 MCP、查核紀錄、根據率守門。
站的測試走真的流程總管與 fastmcp.Client（in-memory）：多數用測試裡的小 server（好改提示詞內容），
最後一條用 D1a 的 build_main()，提示詞與 session 由 D1c 假站提供。語言模型一律是 X16 的 FakeClient。
"""

from __future__ import annotations

import asyncio
import csv
import textwrap
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from groundedcoach.agents import JobContext, McpCaller, job_state, run_stations
from groundedcoach.agents.verifier_agent import verify_report
from groundedcoach.counting.session import write_session
from groundedcoach.mcp.servers.verifier import check_claim as real_check_claim
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.rewrite import Rewriter
from tests.fixtures.verifier import d6b3

BAD = {"s1": d6b3.BAD_COUNT, "s3": d6b3.BAD_RULE, "s4": d6b3.BAD_PRAISE}
FIXED_COUNT = "You completed 6 reps in this set."
OVERVIEW_TEMPLATE = "I couldn't confirm the rep count for this set from the video."


class Prompts:
    def __init__(self, text: str = "Rewrite it.") -> None:
        self.text = text

    async def get_prompt(self, name, arguments=None):
        from types import SimpleNamespace as NS

        return NS(messages=[NS(role="user", content=NS(type="text", text=self.text))])


def _verify(client, report=None, timeout_s: float = 2.0):
    rw = Rewriter(Prompts(), client, session_id=d6b3.SESSION_ID, lang="en", timeout_s=timeout_s)
    return asyncio.run(
        verify_report(report or d6b3.draft(), d6b3.session(), d6b3.rules(), rewriter=rw)
    )


def _by_id(report: dict) -> dict[str, dict]:
    return {c["id"]: c for c in report["claims"] + report["removed"]}


def _shown_texts(report: dict) -> list[str]:
    """使用者看得到的主要內容：claims 的句子（removed 不顯示）。"""
    return [c["text"] for c in report["claims"]]


# ---- verify_report（不經 MCP）----


def test_injected_sentences_never_come_out_as_verified(tmp_path):
    """驗收 1（綠）：三句都不是 verified；改寫成功的留原句。"""
    client = d6b3.fake_llm(tmp_path, {d6b3.BAD_COUNT: FIXED_COUNT})
    out = _verify(client).report
    got = _by_id(out)
    for sid, text in BAD.items():
        assert got[sid]["verifier"]["status"] != "verified", sid
        assert got[sid]["verifier"]["reason_code"], sid
        assert text not in _shown_texts(out), sid
    assert got["s1"]["verifier"]["original_text"] == d6b3.BAD_COUNT
    assert got["s2"]["verifier"]["status"] == "verified"
    assert out["meta"]["verified_by"] == "verifier"


def test_rewrite_that_passes_is_rewritten_and_rechecked_supported(tmp_path):
    """驗收 2：次數句改對了 → rewritten；新句再查一次是 supported。"""
    client = d6b3.fake_llm(tmp_path, {d6b3.BAD_COUNT: FIXED_COUNT})
    result = _verify(client)
    s1 = _by_id(result.report)["s1"]
    assert s1["text"] == FIXED_COUNT
    assert s1["verifier"] == {
        "status": "rewritten",
        "inner_verdict": "contradicted",
        "check": "count",
        "reason": "claimed 8, reps_counted 6",
        "reason_code": "count_contradicted",
        "original_text": d6b3.BAD_COUNT,
    }
    o = next(o for o in result.outcomes if o.sentence_id == "s1")
    assert o.recheck is not None and o.recheck.verdict == "supported"
    assert result.report["sections"]["overview"]["sentence_id"] == "s1"


def test_rewrite_that_still_fails_becomes_template_in_cannot_judge(tmp_path):
    """驗收 3：改寫一次還錯 → undecidable，固定句進 cannot_judge，原句離開主要建議；每句只叫 1 次。"""
    client = d6b3.fake_llm(tmp_path)  # X16 FakeClient，一律回原句＝改不好
    result = _verify(client)
    out = result.report
    # 次數、稱讚錯在文字本身：各叫 1 次；自編 rule_id 改文字也救不了：不叫（直接固定句）
    calls = {sid: d6b3.calls_for(client, text) for sid, text in BAD.items()}
    print("LLM json_calls per sentence", calls, "total", len(client.json_calls))
    assert calls == {"s1": 1, "s3": 0, "s4": 1}
    assert len(client.json_calls) == 2  # s2、s5 是對的，不叫語言模型
    assert "not_fixable_by_text" in _by_id(out)["s3"]["verifier"]["reason"]
    removed = {c["id"]: c for c in out["removed"]}
    assert set(removed) == {"s1", "s3", "s4"}  # 三句錯句的原句都整句留在 removed（不顯示）
    assert {sid: removed[sid]["text"] for sid in removed} == BAD
    assert removed["s3"]["verifier"]["status"] == "undecidable"
    assert removed["s3"]["verifier"]["reason_code"] == "rule_exists_unsupported"
    assert removed["s4"]["verifier"]["reason_code"] == "praise_contradicted"
    assert (
        removed["s3"]["verifier"]["original_text"] is None
    )  # 合約：只有 rewritten 留 original_text
    assert {
        "topic": "elbow_wobble",
        "reason": "I can't judge elbow wobble: it is not one of this exercise's rules.",
    } in out["cannot_judge"]
    assert {
        "topic": "praise_contradicted",
        "reason": "I can't call this set perfect: some reps were flagged or not counted.",
    } in out["cannot_judge"]
    assert out["sections"]["to_fix"] == ["s2"]
    assert out["sections"]["did_well"] is None
    # 概況句也一樣：原句整句移到 removed；合約必填的概況段改指一句新的固定句
    assert d6b3.BAD_COUNT in {c["text"] for c in out["removed"]}
    overview = _by_id(out)[out["sections"]["overview"]["sentence_id"]]
    assert overview["text"] == OVERVIEW_TEMPLATE
    assert overview["verifier"]["status"] == "undecidable" and overview["evidence"] == []
    for text in BAD.values():
        assert text not in _shown_texts(out)


def test_rewrite_with_number_not_in_facts_is_blocked(tmp_path):
    """驗收 4：改寫的句子帶事實裡沒有的數字（45 秒、7 下都不在事實裡）→ 沒過，走固定句。"""
    client = d6b3.fake_llm(
        tmp_path,
        {
            d6b3.BAD_COUNT: "You completed 6 reps; rest 45 seconds.",
            d6b3.BAD_PRAISE: "Solid effort across all 7 reps.",
        },
    )
    result = _verify(client)
    got = _by_id(result.report)
    assert got["s1"]["verifier"]["status"] == "undecidable"
    assert "45" in got["s1"]["verifier"]["reason"]
    assert got["s4"]["verifier"]["status"] == "undecidable"
    assert "numbers_not_in_facts 7" in got["s4"]["verifier"]["reason"]
    assert all(o.llm_calls <= 1 for o in result.outcomes)
    assert len(client.json_calls) == 2  # 不會因為沒過就再叫一輪


def test_llm_timeout_goes_straight_to_template_and_report_still_comes_out(tmp_path):
    """驗收 5：改寫逾時 → 直接固定句；多句改寫同時跑。"""
    client = d6b3.fake_llm(tmp_path, delay_s=0.5)
    result = _verify(client, timeout_s=0.1)
    got = _by_id(result.report)
    assert {got[s]["verifier"]["status"] for s in BAD} == {"undecidable"}
    assert "llm_timeout" in got["s4"]["verifier"]["reason"]
    assert client.max_inflight == 2  # s1、s4 同時改寫（asyncio），不是一句一句等


def test_verified_report_is_left_as_is(tmp_path):
    report = d6b3.draft()
    report["claims"] = [c for c in report["claims"] if c["id"] in ("s2", "s5")]
    report["sections"]["to_fix"] = ["s2"]
    client = d6b3.fake_llm(tmp_path)
    out = _verify(client, report).report
    assert [c["verifier"]["status"] for c in out["claims"]] == ["verified", "verified"]
    assert client.json_calls == [] and out["removed"] == []


def _draft_with_copies() -> dict:
    """合約規定 summary、next_set_tip 照抄概況句、下一組句：草稿照抄（錯的也照抄）。"""
    report = d6b3.draft()
    report["claims"][4]["text"] = "Next set: keep your wrists straight."  # C2：彎舉看不到手腕
    report["summary"] = report["claims"][0]["text"]
    report["next_set_tip"] = report["claims"][4]["text"]
    return report


def test_summary_and_next_set_tip_follow_rewritten_sentences(tmp_path):
    """概況句、下一組句改寫成功：summary、next_set_tip 跟著換，不留錯的原句。"""
    fixed_next = "Next set: keep your torso still."
    client = d6b3.fake_llm(
        tmp_path, {d6b3.BAD_COUNT: FIXED_COUNT, "Next set: keep your wrists straight.": fixed_next}
    )
    out = _verify(client, _draft_with_copies()).report
    got = _by_id(out)
    assert got["s5"]["verifier"]["status"] == "rewritten"
    assert (out["summary"], out["next_set_tip"]) == (FIXED_COUNT, fixed_next)


def test_summary_follows_overview_template_when_undecidable(tmp_path):
    out = _verify(d6b3.fake_llm(tmp_path), _draft_with_copies()).report
    assert _by_id(out)["s1"]["verifier"]["status"] == "undecidable"
    assert out["summary"] == OVERVIEW_TEMPLATE
    assert d6b3.BAD_COUNT not in out["summary"]


def test_malformed_evidence_rep_does_not_crash_the_report(tmp_path):
    """evidence 的 rep 是 list（不能當表的鍵）：C5 擋下、換固定句，整份報告照出。"""
    report = d6b3.draft()
    report["claims"][1]["evidence"] = [{"rep": [4, 5], "field": "bogus", "value": 1}]
    client = d6b3.fake_llm(tmp_path)
    out = _verify(client, report).report
    s2 = _by_id(out)["s2"]
    assert (s2["verifier"]["status"], s2["verifier"]["check"]) == ("undecidable", "evidence")
    assert d6b3.calls_for(client, d6b3.GOOD_SWING) == 0  # 證據錯，改文字救不了，不叫語言模型


@pytest.mark.parametrize(
    "ev",
    [
        {"rep": 4, "field": "flags", "value": 3.0},  # ROY-791：表上是清單、引用數字
        {"rep": 4, "field": "flags", "value": [1, "a"]},
        {"rep": 4, "field": "trunk_swing_deg", "value": {"deg": 12.6}},
        {"rep": [4], "field": "flags", "value": ["trunk_swing"]},
    ],
    ids=["flags_number", "flags_mixed_list", "number_dict", "rep_list"],
)
def test_wrong_evidence_type_does_not_crash_the_report(tmp_path, ev):
    """evidence 型別對不上（語言模型寫錯格式）：C5 判不通過、換固定句，整份報告照出。"""
    report = d6b3.draft()
    report["claims"][1]["evidence"] = [ev]
    client = d6b3.fake_llm(tmp_path)
    out = _verify(client, report).report
    s2 = _by_id(out)["s2"]
    assert (s2["verifier"]["status"], s2["verifier"]["check"]) == ("undecidable", "evidence")


def test_unobservable_joint_is_not_sent_to_rewrite(tmp_path):
    """C2 命中的是 joint 欄（程式填的）：只改文字永遠過不了，不叫語言模型，直接固定句。"""
    report = d6b3.draft()
    report["claims"][1]["joint"] = "wrist_flexion"
    client = d6b3.fake_llm(tmp_path)
    result = _verify(client, report)
    s2 = _by_id(result.report)["s2"]
    assert s2["verifier"]["status"] == "undecidable"
    assert s2["verifier"]["check"] == "unobservable_topic"
    assert "not_fixable_by_text" in s2["verifier"]["reason"]
    assert d6b3.calls_for(client, d6b3.GOOD_SWING) == 0


# ---- 60_verify 站（流程總管＋MCP）----

COACH_STATION = """
import copy
from groundedcoach.agents import Station


class _Coach(Station):
    name = "coach"
    display_name = "Coach"
    required = True

    async def run(self, ctx):
        from tests.fixtures.verifier import d6b3

        ctx.report.update(d6b3.draft())


station = _Coach()
"""

VERIFY_STATION = """
import importlib

station = importlib.import_module("groundedcoach.agents.stations.60_verify").station
"""


def _mcp_server(prompt_text: str, session_delay_s: float = 0.0) -> FastMCP:
    main = FastMCP("main")
    verifier = FastMCP("verifier")

    @verifier.prompt(name="rewrite")
    def rewrite(session_id: str, claim_text: str, reason_code: str) -> str:
        return f"{prompt_text} [{reason_code}]"

    # 查核經 MCP（ROY-788）：真的 verifier_check_claim，讀 GC_RUNS_DIR/sessions 的 session 檔
    verifier.tool(name="check_claim", annotations={"readOnlyHint": True})(real_check_claim)

    session = FastMCP("session")

    @session.tool(name="get_session", annotations={"readOnlyHint": True})
    async def get_session(session_id: str) -> dict:
        await asyncio.sleep(session_delay_s)
        return d6b3.session()

    main.mount(verifier, namespace="verifier")
    main.mount(session, namespace="session")
    return main


@pytest.fixture
def job(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    write_session(d6b3.session(), tmp_path / "runs")  # 正式流程由分析那一站寫這個檔
    stations = tmp_path / "stations"
    stations.mkdir()
    (stations / "50_coach.py").write_text(textwrap.dedent(COACH_STATION), encoding="utf-8")

    def _run(
        *,
        with_verify: bool,
        client=None,
        prompt_text: str = "PROMPT v1",
        job_id: str = "job-d6b3",
        session_delay_s: float = 0.0,
        exercise: str = "bicep_curl",
        session_id: str = d6b3.SESSION_ID,
        options: dict | None = None,
        data: dict | None = None,
    ):
        if with_verify:
            (stations / "60_verify.py").write_text(VERIFY_STATION, encoding="utf-8")

        async def main():
            async with Client(_mcp_server(prompt_text, session_delay_s)) as mcp:
                ctx = JobContext(
                    job_id=job_id,
                    user_id="demo-user",
                    session_id=session_id,
                    exercise=exercise,
                    options=options or {},
                    mcp=McpCaller(mcp, job_id=job_id),
                    data={"llm_client": client, **(data or {})},
                )
                records = await run_stations(ctx, stations_dir=stations, mode="sequential")
                return ctx, records

        return asyncio.run(main())

    return _run


def test_without_verify_station_bad_sentences_reach_the_report(job):
    """驗收 1（紅）：沒有這一站時，三句原樣留在報告的主要內容裡。"""
    ctx, records = job(with_verify=False)
    assert job_state(records) == "done"
    for text in BAD.values():
        assert text in _shown_texts(ctx.report)


def test_verify_station_blocks_bad_sentences(job, tmp_path):
    """驗收 1（綠）＋8：接上 60_verify，三句都不是 verified；不是 verified 的各寫一列查核紀錄。"""
    client = d6b3.fake_llm(tmp_path, {d6b3.BAD_COUNT: FIXED_COUNT})
    ctx, records = job(with_verify=True, client=client)
    assert job_state(records) == "done", [r.error for r in records]
    for text in BAD.values():
        assert text not in _shown_texts(ctx.report)
    assert ctx.report["meta"]["verified_by"] == "verifier"
    verify = next(r for r in records if r.name == "verify")
    assert [(c.kind, c.name) for c in verify.tool_calls].count(("prompt", "verifier_rewrite")) == 2

    log = tmp_path / "runs" / "verification_log.csv"
    with open(log, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == list(VLOG_FIELDS)
    assert sorted(r["llm_output_verbatim"] for r in rows) == sorted(BAD.values())
    for r in rows:
        assert all(r[k] != "" for k in VLOG_FIELDS), r
        assert r["mode"] == "system2"
    # 裁定照的是這份 session 的表（counting/session.py 寫在 <runs>/sessions/<id>.json）
    assert {r["evidence_file"] for r in rows} == {f"sessions/{d6b3.SESSION_ID}.json"}
    by_text = {r["llm_output_verbatim"]: r for r in rows}
    assert by_text[d6b3.BAD_COUNT]["status_after_fix"] == "rewritten"
    assert by_text[d6b3.BAD_COUNT]["error_type"] == "counting_error"
    assert by_text[d6b3.BAD_RULE]["verdict"] == "unsupported"
    assert by_text[d6b3.BAD_RULE]["status_after_fix"] == "undecidable"


def test_rewrite_prompt_comes_from_mcp(job, tmp_path):
    """驗收 6：改掉 MCP 上 prompt 的內容，送給語言模型的訊息跟著變。"""
    sent = []
    for text in ("PROMPT v1", "PROMPT v2 changed"):
        client = d6b3.fake_llm(tmp_path)
        job(with_verify=True, client=client, prompt_text=text, job_id=f"job-{len(sent)}")
        sent.append({messages[0]["content"] for _, messages in client.json_calls})
    assert sent[0] == {f"PROMPT v1 [{c}]" for c in ("count_contradicted", "praise_contradicted")}
    assert sent[1] == {
        f"PROMPT v2 changed [{c}]" for c in ("count_contradicted", "praise_contradicted")
    }


def test_no_llm_client_still_produces_report(job):
    """驗收 5（站）：沒有語言模型 client，錯句直接固定句，工作照樣完成。"""
    ctx, records = job(with_verify=True, client=None)
    assert job_state(records) == "done", [r.error for r in records]
    statuses = {
        c["id"]: c["verifier"]["status"] for c in ctx.report["claims"] + ctx.report["removed"]
    }
    overview_id = ctx.report["sections"]["overview"]["sentence_id"]
    assert statuses == {
        "s1": "undecidable",
        overview_id: "undecidable",  # 概況段的固定句（新 id）
        "s2": "verified",
        "s3": "undecidable",
        "s4": "undecidable",
        "s5": "verified",
    }
    assert overview_id != "s1"


UNGROUNDED_COACH = COACH_STATION.replace(
    "ctx.report.update(d6b3.draft())",
    """r = d6b3.draft()
        r["claims"][1]["rule_id"] = None  # s2 有 evidence、查核會過，但沒有規則代號也沒有模型機率
        r["claims"][1]["basis"] = {"kind": "none", "rule": None, "model": None}
        ctx.report.update(r)""",
)


def test_job_fails_when_grounding_is_not_100(job, tmp_path):
    """驗收 9：出站時根據率不是 100% ⇒ verify 站失敗，工作失敗。"""
    (tmp_path / "stations" / "50_coach.py").write_text(
        textwrap.dedent(UNGROUNDED_COACH), encoding="utf-8"
    )
    ctx, records = job(with_verify=True, client=d6b3.fake_llm(tmp_path))
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "grounding_below_100")
    assert verify.error == "grounded 0/1; ungrounded s2"  # s3 改不好已移到 removed，不算分母
    assert job_state(records) == "failed"


def capture_verify_report(monkeypatch) -> list[tuple]:
    """60 站呼叫 verify_report 時記下（呼叫前的草稿、session、rules、其他參數、結果）。"""
    import copy

    from groundedcoach.agents import verifier_agent

    calls: list[tuple] = []

    async def spy(report, session, rules, **kw):
        draft = copy.deepcopy(report)
        result = await verify_report(report, session, rules, **kw)
        calls.append((draft, session, rules, kw, result))
        return result

    monkeypatch.setattr(verifier_agent, "verify_report", spy)  # 從檔案重新載入的站
    monkeypatch.setattr(_verify_station_module(), "verify_report", spy)  # 已經 import 的站
    return calls


def test_verify_through_mcp_gives_the_same_report_as_the_direct_call(job, tmp_path, monkeypatch):
    """ROY-788：每一句（含改寫後再查）經 MCP 的 verifier_check_claim 查；報告與每句經過，和程序內
    直接呼叫 verify_report（同一份草稿、session、rules）一模一樣：同樣放行、擋下、原因。"""
    calls = capture_verify_report(monkeypatch)
    replies = {d6b3.BAD_COUNT: FIXED_COUNT}
    ctx, records = job(with_verify=True, client=d6b3.fake_llm(tmp_path, replies))
    assert job_state(records) == "done", [r.error for r in records]
    ((draft, session, rules, kw, via_mcp),) = calls
    assert kw["checker"] is not None
    assert {o.status for o in via_mcp.outcomes} == {"verified", "rewritten", "undecidable"}
    verify = next(r for r in records if r.name == "verify")
    checks = [c for c in verify.tool_calls if c.name == "verifier_check_claim"]
    rechecks = sum(o.recheck is not None for o in via_mcp.outcomes)
    assert len(checks) == len(draft["claims"]) + rechecks and rechecks > 0
    assert all(c.ok for c in checks)

    client = d6b3.fake_llm(tmp_path, replies)
    rw = Rewriter(Prompts(), client, session_id=d6b3.SESSION_ID, lang="en", timeout_s=20.0)
    direct = asyncio.run(
        verify_report(draft, session, rules, rewriter=rw, judge_results=kw["judge_results"])
    )
    assert via_mcp.report == direct.report
    assert via_mcp.outcomes == direct.outcomes
    assert ctx.report == direct.report


PERSIST_STATION = """
class _Persist:
    name = "persist"
    display_name = "Persist"
    required = True

    async def run(self, ctx):
        ctx.data["persisted"] = True


station = _Persist()
"""


def test_check_tool_failure_fails_the_station_and_nothing_goes_out(job, tmp_path):
    """ROY-788：verifier_check_claim 失敗（session 檔不見＝工具錯誤）時和取 session 失敗一樣：
    站失敗、工作失敗，後面存報告的站不跑。沒查過的句子不會因為 MCP 壞掉而出去。"""
    (tmp_path / "runs" / "sessions" / f"{d6b3.SESSION_ID}.json").unlink()
    (tmp_path / "stations" / "70_persist.py").write_text(PERSIST_STATION, encoding="utf-8")
    ctx, records = job(with_verify=True, client=None)
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "tool_error")
    assert d6b3.SESSION_ID not in verify.error  # 工具的訊息帶參數值，不進事件
    persist = next(r for r in records if r.name == "persist")
    assert (persist.status, persist.error_code) == ("skipped", "upstream_failed")
    assert "persisted" not in ctx.data and job_state(records) == "failed"
    assert ctx.report["meta"]["verified_by"] is None  # 還是 Coach 草稿，沒有標查核過


def test_check_tool_answer_without_a_verdict_fails_the_station(job, monkeypatch):
    monkeypatch.setattr(_verify_station_module(), "tool_data", lambda res: {"verdict": "maybe"})
    ctx, records = job(with_verify=True, client=None)
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "bad_verdict")
    assert job_state(records) == "failed"


def _added_field(s: dict) -> None:
    s["note"] = "added in ctx"


def _rep4_unflagged(s: dict) -> None:
    s["reps"][3]["flags"] = []


@pytest.mark.parametrize("change", [_rep4_unflagged, _added_field], ids=["value", "extra_field"])
def test_ctx_session_unlike_the_session_file_fails_the_station(job, tmp_path, change):
    """ROY-790：裁定以 session 檔為準（verifier_check_claim 自己讀檔）。ctx 放了同代號、內容不同的
    session（改一個值，或多一個欄位）⇒ 站失敗（session_mismatch），一句都不查，不出事實和裁定
    來自兩份 session 的報告。"""
    session = d6b3.session()
    change(session)
    ctx, records = job(with_verify=True, client=None, data={"session": session})
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "session_mismatch")
    assert d6b3.SESSION_ID not in verify.error and "/" not in verify.error
    assert [c for c in verify.tool_calls if c.name == "verifier_check_claim"] == []
    assert ctx.report["meta"]["verified_by"] is None and job_state(records) == "failed"
    assert not (tmp_path / "runs" / "verification_log.csv").exists()


def test_ctx_rules_unlike_the_check_tools_rules_fail_the_station(job, tmp_path):
    """ROY-790：ctx 放了 ExerciseRules，但和工具自己算的（rules_for_session）不同 ⇒ rules_mismatch。"""
    import copy
    import dataclasses

    rules = d6b3.rules()
    checks = copy.deepcopy(rules.form_checks)
    checks[0]["value"] = checks[0]["value"] + 1
    ctx, records = job(
        with_verify=True,
        client=None,
        data={"rules": dataclasses.replace(rules, form_checks=checks)},
    )
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "rules_mismatch")
    assert [c for c in verify.tool_calls if c.name == "verifier_check_claim"] == []
    assert job_state(records) == "failed"
    assert not (tmp_path / "runs" / "verification_log.csv").exists()


@pytest.mark.parametrize(
    "kw",
    [
        {"data": {"session": d6b3.session(), "rules": d6b3.rules()}},
        # 即時模式：session 是別的工作做的，這個工作自己的代號和 session 檔的代號不同，不算不一致
        {"session_id": "s_live_job", "options": {"start_from_session": d6b3.SESSION_ID}},
        {
            "session_id": "s_live_job",
            "options": {"start_from_session": d6b3.SESSION_ID},
            "data": {"session": d6b3.session()},
        },
    ],
    ids=["same_session_and_rules", "live_fetched", "live_in_ctx"],
)
def test_ctx_session_and_rules_same_as_the_file_pass(job, kw):
    """ROY-790：ctx 的 session、規則和工具讀到的是同一份（含即時模式代號不同）⇒ 照常查完。"""
    ctx, records = job(with_verify=True, client=None, **kw)
    assert job_state(records) == "done", [r.error for r in records]
    verify = next(r for r in records if r.name == "verify")
    assert [c.name for c in verify.tool_calls].count("verifier_check_claim") > 0


def test_verify_station_skips_when_there_is_no_report(job, tmp_path):
    (tmp_path / "stations" / "50_coach.py").unlink()
    ctx, records = job(with_verify=True, client=d6b3.fake_llm(tmp_path))
    assert [(r.name, r.status) for r in records] == [("verify", "skipped")]
    assert job_state(records) == "done"


def test_removed_next_set_sentence_takes_its_tip_with_it(tmp_path):
    """下一組建議的句子被拿掉時，next_set_tip、focus_rule_id 不留被擋的建議。"""
    report = d6b3.draft()
    s5 = report["claims"][4]
    s5["text"] = "Next set: keep your wrists straight."  # C2：手腕在彎舉看不到
    out = _verify(d6b3.fake_llm(tmp_path), report).report
    assert "s5" in {c["id"] for c in out["removed"]}
    nxt = out["sections"]["next_set"]
    assert (nxt["sentence_id"], nxt["focus_rule_id"]) == (None, None)
    assert out["next_set_tip"] == "I can't judge trunk swing from this video."


@pytest.mark.parametrize("raw", ["", None])
def test_unset_rewrite_timeout_uses_default(raw):
    from groundedcoach.agents.verifier_agent import (
        DEFAULT_REWRITE_TIMEOUT_S,
        load_verifier_settings,
    )

    env = {} if raw is None else {"GC_VERIFIER_REWRITE_TIMEOUT": raw}
    assert load_verifier_settings(env).rewrite_timeout_s == DEFAULT_REWRITE_TIMEOUT_S
    assert load_verifier_settings({"GC_VERIFIER_REWRITE_TIMEOUT": "7.5"}).rewrite_timeout_s == 7.5


@pytest.mark.parametrize(
    "env",
    [
        {"GC_VERIFIER_REWRITE_TIMEOUT": "20s"},
        {"GC_VERIFIER_REWRITE_TIMEOUT": "0"},
        {"GC_VERIFIER_REWRITE_TIMEOUT": "-3"},
        {"GC_VERIFIER_REWRITE_TIMEOUT": "nan"},
        {"GC_VERIFIER_REWRITE_TIMEOUT": "inf"},
        {"GC_VERIFIER_REWRITE": "disable"},
        {"GC_VERIFIER_REWRITE": "of"},
    ],
)
def test_bad_verifier_setting_raises_instead_of_silently_using_default(env):
    from groundedcoach.agents.verifier_agent import VerifierSettingsError, load_verifier_settings

    with pytest.raises(VerifierSettingsError):
        load_verifier_settings(env)


@pytest.mark.parametrize(
    ("raw", "on"), [("on", True), ("OFF", False), (" off ", False), ("", True)]
)
def test_rewrite_switch_accepts_only_on_off(raw, on):
    from groundedcoach.agents.verifier_agent import load_verifier_settings

    assert load_verifier_settings({"GC_VERIFIER_REWRITE": raw}).rewrite is on


def _verify_station_module():
    import importlib

    return importlib.import_module("groundedcoach.agents.stations.60_verify")


def test_slow_session_tool_times_out_instead_of_hanging(job, monkeypatch):
    """session_get_session 帶逾時（agents/base.py：call_tool(..., timeout=秒)）：卡住就記 timeout。"""
    monkeypatch.setattr(_verify_station_module(), "MCP_TIMEOUT_S", 0.2, raising=False)
    ctx, records = job(with_verify=True, client=None, session_delay_s=3.0)
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "timeout")
    (call,) = [
        e
        for e in ctx.events.events
        if e["phase"] == "mcp_call" and e["name"] == "session_get_session"
    ]
    assert (call["ok"], call["error"]["code"]) == (False, "timeout")


@pytest.mark.parametrize(
    ("env", "value"),
    [("GC_VERIFIER_REWRITE", "disable"), ("GC_VERIFIER_REWRITE_TIMEOUT", "20s")],
)
def test_bad_setting_fails_the_station_without_echoing_the_value(job, monkeypatch, env, value):
    monkeypatch.setenv(env, value)
    ctx, records = job(with_verify=True, client=None)
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "bad_verifier_setting")
    assert value not in verify.error


def test_unknown_exercise_fails_with_fixed_message_without_path(job):
    ctx, records = job(with_verify=True, client=None, exercise="no_such_exercise")
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "unknown_exercise")
    assert "/" not in verify.error and "no_such_exercise" not in verify.error


def test_vlog_write_failure_fails_with_fixed_message_without_path(job, monkeypatch):
    from groundedcoach.errors import GCError

    def broken(path, row):
        raise GCError(f"lock timeout on {path}")

    monkeypatch.setattr(_verify_station_module(), "append_row", broken)
    ctx, records = job(with_verify=True, client=None)
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "vlog_write_failed")
    assert "/" not in verify.error


# ---- 合約 C1 步驟 2（ROY-618 #20）：查核後的報告照合約 ----


def _contract_errors(report: dict) -> list[str]:
    """JSON Schema（report.schema.json）＋合約 src/report.ts 裡 JSON Schema 驗不到的幾條跨欄位規則。"""
    from groundedcoach import contracts

    errors = contracts.validate("Report", report)  # D1c：用匯出的 JSON Schema 驗
    ids = {c["id"]: c for c in report["claims"]}
    for c in report["claims"] + report["removed"]:
        v = c["verifier"]
        if v["status"] != "verified" and v["reason_code"] is None:
            errors.append(f"{c['id']}: {v['status']} 沒有 reason_code")
        if (v["status"] == "rewritten") != (v["original_text"] is not None):
            errors.append(f"{c['id']}: original_text 只在 rewritten 時有值")
    if set(ids) & {c["id"] for c in report["removed"]}:
        errors.append("removed 和 claims 的 id 重複")
    s = report["sections"]
    refs = [("overview", s["overview"]["sentence_id"]), ("did_well", s["did_well"])]
    refs += [("to_fix", x) for x in s["to_fix"]] + [("next_set", s["next_set"]["sentence_id"])]
    for section, sid in refs:
        if sid is not None and (sid not in ids or ids[sid]["section"] != section):
            errors.append(f"sections.{section} 指到 {sid}，不在 claims 或段落不同")
    if len(s["to_fix"]) > report["policy"]["max_to_fix"]:
        errors.append("to_fix 超過 policy.max_to_fix")
    # report.ts：summary、next_set_tip 照抄查核過的概況句、下一組句
    ov, ns = s["overview"]["sentence_id"], s["next_set"]["sentence_id"]
    if ov in ids and report["summary"] != ids[ov]["text"]:
        errors.append("summary 要等於概況句的 text")
    if ns in ids and report["next_set_tip"] != ids[ns]["text"]:
        errors.append("next_set_tip 要等於下一組句的 text")
    return errors


def test_verified_report_follows_contract(tmp_path):
    case = d6b3.contract_case()
    draft = case.draft
    assert _contract_errors(draft) == []  # 草稿本身照合約（verifier 欄是範例的值）
    client = d6b3.fake_llm(tmp_path, {case.bad_count: case.fixed_count})
    rw = Rewriter(Prompts(), client, session_id=draft["session_id"], lang="en", timeout_s=2.0)
    out = asyncio.run(verify_report(draft, case.session, d6b3.rules(), rewriter=rw)).report
    assert _contract_errors(out) == []
    got = _by_id(out)
    assert got["s1"]["verifier"]["status"] == "rewritten"
    assert got["s2"]["verifier"]["status"] == "undecidable"
    assert got["s4"]["verifier"]["status"] == "undecidable"
    assert out["meta"]["verified_by"] == "verifier"
    # 檢查本身會抓錯：rewritten 卻沒留原句、多一個合約沒有的鍵
    import copy

    broken = copy.deepcopy(out)
    next(c for c in broken["claims"] if c["id"] == "s1")["verifier"]["original_text"] = None
    broken["total_score"] = 80
    errors = _contract_errors(broken)
    assert any("total_score" in e for e in errors) and any("s1: original_text" in e for e in errors)


def test_undecidable_overview_keeps_original_in_removed_and_points_to_fixed_sentence():
    """概況句改不好（這裡沒有語言模型）：原句整句移到 removed（text 不改），固定句放 cannot_judge；
    合約必填的概況段改指一句新 id 的固定句，summary 跟著換。"""
    case = d6b3.contract_case()
    out = asyncio.run(verify_report(case.draft, case.session, d6b3.rules(), rewriter=None)).report
    removed = {c["id"]: c for c in out["removed"]}
    assert removed["s1"]["text"] == case.bad_count
    assert removed["s1"]["verifier"]["status"] == "undecidable"
    overview_id = out["sections"]["overview"]["sentence_id"]
    claims = {c["id"]: c for c in out["claims"]}
    assert overview_id != "s1" and overview_id in claims and "s1" not in claims
    overview = claims[overview_id]
    assert overview["section"] == "overview" and overview["text"] == OVERVIEW_TEMPLATE
    assert overview["evidence"] == [] and overview["verifier"]["status"] == "undecidable"
    assert out["summary"] == OVERVIEW_TEMPLATE
    assert OVERVIEW_TEMPLATE in {e["reason"] for e in out["cannot_judge"]}
    assert case.bad_count not in [c["text"] for c in out["claims"]] + [out["summary"]]
    assert _contract_errors(out) == []


# ---- 前置都接真的：D1a 主 server＋D1c 假站＋X16 FakeClient ----

CONTRACT_COACH_STATION = COACH_STATION.replace(
    "ctx.report.update(d6b3.draft())", "ctx.report.update(d6b3.contract_case().draft)"
)


def test_station_through_main_server_stubs_and_x16_fake_client(tmp_path, monkeypatch):
    """主 server 用 D1a 的 build_main()：命名表上的 verifier_rewrite（提示詞）由 verifier 子站
    （mcp/servers/verifier.py）提供；session_get_session 是真的（ROY-675），讀 runs/sessions 裡的
    合約範例 session。語言模型是 X16 的 FakeClient。Coach 草稿是合約範例注入三種錯句。"""
    import shutil

    from groundedcoach.contracts import contracts_dir
    from groundedcoach.mcp import build_main

    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_MCP_STUBS", "on")
    case = d6b3.contract_case()
    sessions = tmp_path / "runs" / "sessions"  # 正式流程由分析那一站寫這個檔
    sessions.mkdir(parents=True)
    shutil.copy(
        contracts_dir() / "fixtures/session/bicep_curl.json",
        sessions / f"{case.draft['session_id']}.json",
    )
    stations = tmp_path / "stations"
    stations.mkdir()
    (stations / "50_coach.py").write_text(textwrap.dedent(CONTRACT_COACH_STATION), encoding="utf-8")
    (stations / "60_verify.py").write_text(VERIFY_STATION, encoding="utf-8")
    client = d6b3.fake_llm(tmp_path, {case.bad_count: case.fixed_count})

    async def main():
        async with Client(build_main()) as mcp:
            ctx = JobContext(
                job_id="job-main",
                user_id="demo-user",
                session_id=case.draft["session_id"],
                exercise="bicep_curl",
                mcp=McpCaller(mcp, job_id="job-main"),
                data={"llm_client": client},  # 不放 session：站自己經 MCP 拿
            )
            return ctx, await run_stations(ctx, stations_dir=stations, mode="sequential")

    ctx, records = asyncio.run(main())
    assert job_state(records) == "done", [r.error for r in records]
    verify = next(r for r in records if r.name == "verify")
    calls = [(c.kind, c.name) for c in verify.tool_calls]
    assert ("tool", "session_get_session") in calls
    assert calls.count(("prompt", "verifier_rewrite")) == 2  # 次數句、稱讚句各取一次
    # 送給語言模型的第一則訊息就是 verifier 子站真的提示詞，帶原句
    first = sorted(messages[0]["content"] for _, messages in client.json_calls)
    print("prompt from main server:", first[0][:80])
    assert len(first) == 2
    assert all(m.startswith("You are the verifier of a fitness coach") for m in first)
    assert all(any(text in m for m in first) for text in (case.bad_count, d6b3.BAD_PRAISE))
    got = _by_id(ctx.report)
    assert got["s1"]["text"] == case.fixed_count
    assert got["s1"]["verifier"]["status"] == "rewritten"
    assert got["s1"]["verifier"]["original_text"] == case.bad_count
    assert got["s2"]["verifier"]["status"] == "undecidable"
    assert got["s4"]["verifier"]["status"] == "undecidable"
    for text in (case.bad_count, d6b3.BAD_PRAISE):
        assert text not in _shown_texts(ctx.report)
    assert ctx.report["meta"]["verified_by"] == "verifier"
    assert _contract_errors(ctx.report) == []
    assert ctx.data["grounding"].ok
