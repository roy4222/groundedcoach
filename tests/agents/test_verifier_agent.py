"""D6b3：每句都查，不過就改寫一次，再不過就換成「無法判斷」的固定句。

驗收 1–6、8、9 在這裡：三種注入錯句（自編 rule_id、有旗標卻說 perfect、次數寫錯）、改寫成功、
改寫一次還不過、改寫的數字不在事實裡、語言模型逾時、提示詞來自 MCP、查核紀錄、根據率守門。
站的測試走真的流程總管與 fastmcp.Client（in-memory），提示詞由假的 verifier server 提供。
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
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.rewrite import Rewriter
from tests.fixtures.verifier import d6b3

BAD = {"s1": d6b3.BAD_COUNT, "s3": d6b3.BAD_RULE, "s4": d6b3.BAD_PRAISE}
FIXED_COUNT = "You completed 6 reps in this set."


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


def test_injected_sentences_never_come_out_as_verified():
    """驗收 1（綠）：三句都不是 verified；改寫成功的留原句。"""
    client = d6b3.FakeRewriteClient(replies={d6b3.BAD_COUNT: FIXED_COUNT})
    out = _verify(client).report
    got = _by_id(out)
    for sid, text in BAD.items():
        assert got[sid]["verifier"]["status"] != "verified", sid
        assert got[sid]["verifier"]["reason_code"], sid
        assert text not in _shown_texts(out), sid
    assert got["s1"]["verifier"]["original_text"] == d6b3.BAD_COUNT
    assert got["s2"]["verifier"]["status"] == "verified"
    assert out["meta"]["verified_by"] == "verifier"


def test_rewrite_that_passes_is_rewritten_and_rechecked_supported():
    """驗收 2：次數句改對了 → rewritten；新句再查一次是 supported。"""
    client = d6b3.FakeRewriteClient(replies={d6b3.BAD_COUNT: FIXED_COUNT})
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


def test_rewrite_that_still_fails_becomes_template_in_cannot_judge():
    """驗收 3：改寫一次還錯 → undecidable，固定句進 cannot_judge，原句離開主要建議；每句只叫 1 次。"""
    client = d6b3.FakeRewriteClient()  # 一律回原句＝改不好
    result = _verify(client)
    out = result.report
    # 次數、稱讚錯在文字本身：各叫 1 次；自編 rule_id 改文字也救不了：不叫（直接固定句）
    calls = {sid: client.calls_for(text) for sid, text in BAD.items()}
    assert calls == {"s1": 1, "s3": 0, "s4": 1}
    assert len(client.calls) == 2  # s2、s5 是對的，不叫語言模型
    assert "not_fixable_by_text" in _by_id(out)["s3"]["verifier"]["reason"]
    removed = {c["id"]: c for c in out["removed"]}
    assert set(removed) == {"s3", "s4"}
    assert removed["s3"]["text"] == d6b3.BAD_RULE  # 原句整句留在 removed（不顯示）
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
    # 概況句是合約必填的那一段：原地換成固定句，不留錯的次數
    s1 = _by_id(out)["s1"]
    assert s1["text"] == "I couldn't confirm the rep count for this set from the video."
    assert s1["verifier"]["status"] == "undecidable" and s1["evidence"] == []
    for text in BAD.values():
        assert text not in _shown_texts(out)


def test_rewrite_with_number_not_in_facts_is_blocked():
    """驗收 4：改寫的句子帶事實裡沒有的數字（45 秒、7 下都不在事實裡）→ 沒過，走固定句。"""
    client = d6b3.FakeRewriteClient(
        replies={
            d6b3.BAD_COUNT: "You completed 6 reps; rest 45 seconds.",
            d6b3.BAD_PRAISE: "Solid effort across all 7 reps.",
        }
    )
    result = _verify(client)
    got = _by_id(result.report)
    assert got["s1"]["verifier"]["status"] == "undecidable"
    assert "45" in got["s1"]["verifier"]["reason"]
    assert got["s4"]["verifier"]["status"] == "undecidable"
    assert "numbers_not_in_facts 7" in got["s4"]["verifier"]["reason"]
    assert all(o.llm_calls <= 1 for o in result.outcomes)


def test_llm_timeout_goes_straight_to_template_and_report_still_comes_out():
    """驗收 5：改寫逾時 → 直接固定句；多句改寫同時跑。"""
    client = d6b3.FakeRewriteClient(delay_s=0.5)
    result = _verify(client, timeout_s=0.1)
    got = _by_id(result.report)
    assert {got[s]["verifier"]["status"] for s in BAD} == {"undecidable"}
    assert "llm_timeout" in got["s4"]["verifier"]["reason"]
    assert client.max_inflight == 2  # s1、s4 同時改寫（asyncio），不是一句一句等


def test_verified_report_is_left_as_is():
    report = d6b3.draft()
    report["claims"] = [c for c in report["claims"] if c["id"] in ("s2", "s5")]
    report["sections"]["to_fix"] = ["s2"]
    client = d6b3.FakeRewriteClient()
    out = _verify(client, report).report
    assert [c["verifier"]["status"] for c in out["claims"]] == ["verified", "verified"]
    assert client.calls == [] and out["removed"] == []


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


def _mcp_server(prompt_text: str) -> FastMCP:
    main = FastMCP("main")
    verifier = FastMCP("verifier")

    @verifier.prompt(name="rewrite")
    def rewrite(session_id: str, claim_text: str, reason_code: str) -> str:
        return f"{prompt_text} [{reason_code}]"

    session = FastMCP("session")

    @session.tool(name="get_session", annotations={"readOnlyHint": True})
    def get_session(session_id: str) -> dict:
        return d6b3.session()

    main.mount(verifier, namespace="verifier")
    main.mount(session, namespace="session")
    return main


@pytest.fixture
def job(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    stations = tmp_path / "stations"
    stations.mkdir()
    (stations / "50_coach.py").write_text(textwrap.dedent(COACH_STATION), encoding="utf-8")

    def _run(
        *, with_verify: bool, client=None, prompt_text: str = "PROMPT v1", job_id: str = "job-d6b3"
    ):
        if with_verify:
            (stations / "60_verify.py").write_text(VERIFY_STATION, encoding="utf-8")

        async def main():
            async with Client(_mcp_server(prompt_text)) as mcp:
                ctx = JobContext(
                    job_id=job_id,
                    user_id="demo-user",
                    session_id=d6b3.SESSION_ID,
                    exercise="bicep_curl",
                    mcp=McpCaller(mcp, job_id=job_id),
                    data={"llm_client": client},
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
    client = d6b3.FakeRewriteClient(replies={d6b3.BAD_COUNT: FIXED_COUNT})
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
    by_text = {r["llm_output_verbatim"]: r for r in rows}
    assert by_text[d6b3.BAD_COUNT]["status_after_fix"] == "rewritten"
    assert by_text[d6b3.BAD_COUNT]["error_type"] == "counting_error"
    assert by_text[d6b3.BAD_RULE]["verdict"] == "unsupported"
    assert by_text[d6b3.BAD_RULE]["status_after_fix"] == "undecidable"


def test_rewrite_prompt_comes_from_mcp(job):
    """驗收 6：改掉 MCP 上 prompt 的內容，送給語言模型的訊息跟著變。"""
    sent = []
    for text in ("PROMPT v1", "PROMPT v2 changed"):
        client = d6b3.FakeRewriteClient()
        job(with_verify=True, client=client, prompt_text=text, job_id=f"job-{len(sent)}")
        sent.append({c["messages"][0]["content"] for c in client.calls})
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
    assert statuses == {
        "s1": "undecidable",
        "s2": "verified",
        "s3": "undecidable",
        "s4": "undecidable",
        "s5": "verified",
    }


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
    ctx, records = job(with_verify=True, client=d6b3.FakeRewriteClient())
    verify = next(r for r in records if r.name == "verify")
    assert (verify.status, verify.error_code) == ("failed", "grounding_below_100")
    assert verify.error == "grounded 0/1; ungrounded s2"  # s3 改不好已移到 removed，不算分母
    assert job_state(records) == "failed"


def test_verify_station_skips_when_there_is_no_report(job, tmp_path):
    (tmp_path / "stations" / "50_coach.py").unlink()
    ctx, records = job(with_verify=True, client=d6b3.FakeRewriteClient())
    assert [(r.name, r.status) for r in records] == [("verify", "skipped")]
    assert job_state(records) == "done"


def test_removed_next_set_sentence_takes_its_tip_with_it():
    """下一組建議的句子被拿掉時，next_set_tip、focus_rule_id 不留被擋的建議。"""
    report = d6b3.draft()
    s5 = report["claims"][4]
    s5["text"] = "Next set: keep your wrists straight."  # C2：手腕在彎舉看不到
    out = _verify(d6b3.FakeRewriteClient(), report).report
    assert "s5" in {c["id"] for c in out["removed"]}
    nxt = out["sections"]["next_set"]
    assert (nxt["sentence_id"], nxt["focus_rule_id"]) == (None, None)
    assert out["next_set_tip"] == "I can't judge trunk swing from this video."


@pytest.mark.parametrize("raw", ["20s", "0", "-3", "", None])
def test_bad_rewrite_timeout_falls_back_to_default(raw):
    from groundedcoach.agents.verifier_agent import (
        DEFAULT_REWRITE_TIMEOUT_S,
        load_verifier_settings,
    )

    env = {} if raw is None else {"GC_VERIFIER_REWRITE_TIMEOUT": raw}
    assert load_verifier_settings(env).rewrite_timeout_s == DEFAULT_REWRITE_TIMEOUT_S
    assert load_verifier_settings({"GC_VERIFIER_REWRITE_TIMEOUT": "7.5"}).rewrite_timeout_s == 7.5


# ---- 合約 C1 步驟 2（ROY-618 #20）：查核後的報告照合約 ----

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


def _contract_errors(report: dict) -> list[str]:
    """JSON Schema（report.schema.json）＋合約 src/report.ts 裡 JSON Schema 驗不到的幾條跨欄位規則。"""
    import json

    import jsonschema

    schema = json.loads((CONTRACTS / "schema" / "report.schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.validators.validator_for(schema)(schema)
    errors = [f"{list(e.absolute_path)}: {e.message}" for e in validator.iter_errors(report)]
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
    return errors


def test_verified_report_follows_contract():
    import json

    draft = json.loads(
        (CONTRACTS / "fixtures" / "report" / "all_verified.json").read_text(encoding="utf-8")
    )
    session = json.loads(
        (CONTRACTS / "fixtures" / "session" / "bicep_curl.json").read_text(encoding="utf-8")
    )
    claims = {c["id"]: c for c in draft["claims"]}
    bad_count = claims["s1"]["text"].replace("6 counted", "8 counted")
    claims["s1"]["text"] = bad_count  # (c) 次數寫錯
    claims["s2"]["rule_id"] = "elbow_wobble"  # (a) 自編 rule_id
    claims["s4"]["text"] = d6b3.BAD_PRAISE  # (b) 第 4–6 下有旗標卻說 perfect
    assert _contract_errors(draft) == []  # 草稿本身照合約（verifier 欄是範例的值）
    client = d6b3.FakeRewriteClient(replies={bad_count: claims["s1"]["text"].replace("8", "6")})
    rw = Rewriter(Prompts(), client, session_id=draft["session_id"], lang="en", timeout_s=2.0)
    out = asyncio.run(verify_report(draft, session, d6b3.rules(), rewriter=rw)).report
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
