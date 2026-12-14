"""D6a 步驟 2（ROY-654）：Coach 經 MCP 取數據、policy、規則、提示詞，語言模型只寫句子。

記憶體內的主 server：build_main() 掃暫存資料夾的子 server——假的 session、profile、standards
（回合約範例資料）加上真的 coach（src/groundedcoach/mcp/servers/coach.py 原文複製過去）。
流程用 D1d 的 run_stations，只放 50 站。語言模型用 X16 的 FakeClient，不打網路。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from groundedcoach import contracts
from groundedcoach.agents import JobContext, McpCaller, run_stations
from groundedcoach.agents.base import ReadOnlyToolError, StationError
from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.coach import LLM_SCHEMA, apply_llm_output, check_text, write_report
from groundedcoach.agents.orchestrator import load_stations
from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.llm.client import FakeClient
from groundedcoach.mcp.main import build_main
from groundedcoach.mcp.settings import McpSettings
from tests.agents.coach_data import ROOT, RULES, contract_session, judge_results, load, policy, rest

COACH_SERVER = ROOT / "src/groundedcoach/mcp/servers/coach.py"
COACH_STATION = ROOT / "src/groundedcoach/agents/stations/50_coach.py"
JOB = "job-d6a-0001"
USER = "demo_novice"
HEIGHT, WEIGHT = 173.4, 68.2  # 使用者背景裡的值，不能出現在送給語言模型的訊息裡

FAKE_SERVERS = {
    "session.py": """
import json
from fastmcp import FastMCP

NAMESPACE = "session"
server = FastMCP("session")
SESSION = json.loads(open(__SESSION__, encoding="utf-8").read())


@server.tool(annotations={"readOnlyHint": True})
def get_session(session_id: str) -> dict:
    return SESSION
""",
    "profile.py": """
import json
from fastmcp import FastMCP

NAMESPACE = "profile"
server = FastMCP("profile")
POLICY = json.loads(open(__POLICY__, encoding="utf-8").read())
PROFILE = {"user_id": "demo_novice", "level": "beginner", "height_cm": __HEIGHT__,
           "weight_kg": __WEIGHT__, "injuries": []}


@server.tool(annotations={"readOnlyHint": True})
def get(user_id: str) -> dict:
    return PROFILE


@server.tool(annotations={"readOnlyHint": True})
def get_policy(user_id: str, exercise: str, lang: str | None = None) -> dict:
    # 假站故意多帶身高體重：Coach 不能把它們送給語言模型
    return {**POLICY, "height_cm": __HEIGHT__, "weight_kg": __WEIGHT__}


@server.tool(annotations={"readOnlyHint": False})
def save(user_id: str, profile: dict) -> dict:
    PROFILE.update(profile)
    return PROFILE
""",
    "standards.py": """
from fastmcp import FastMCP

NAMESPACE = "standards"
server = FastMCP("standards")
RULES = open(__RULES__, encoding="utf-8").read()


@server.resource("gc://rules/{exercise}", mime_type="application/json")
def rules(exercise: str) -> str:
    return RULES
""",
}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("GC_LLM_", "GC_COACH_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))  # 主 server 的稽核檔寫到暫存資料夾


@pytest.fixture
def servers_dir(tmp_path) -> Path:
    d = tmp_path / "servers"
    d.mkdir()
    session = tmp_path / "session.json"
    session.write_text(json.dumps(contract_session()), encoding="utf-8")
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps(policy("beginner")), encoding="utf-8")
    subs = {
        "__SESSION__": repr(str(session)),
        "__POLICY__": repr(str(pol)),
        "__RULES__": repr(str(RULES)),
        "__HEIGHT__": repr(HEIGHT),
        "__WEIGHT__": repr(WEIGHT),
    }
    for name, src in FAKE_SERVERS.items():
        for k, v in subs.items():
            src = src.replace(k, v)
        (d / name).write_text(src, encoding="utf-8")
    shutil.copy(COACH_SERVER, d / "coach.py")  # 真的 coach server
    return d


@pytest.fixture
def stations_dir(tmp_path) -> Path:
    d = tmp_path / "stations"
    d.mkdir()
    shutil.copy(COACH_STATION, d / "50_coach.py")
    return d


def rewrite_all(prefix: str = "Try this:"):
    """照內建訊息改寫一遍（數字、id、rule_id、下都照抄）：一定過檢查。"""

    def reply(messages: list[dict], model: str) -> dict:
        p = json.loads(messages[-1]["content"])
        return {
            "overview": "Set summary: " + p["overview"]["default_text"],
            "sentences": [
                {
                    "id": s["id"],
                    "rule_id": s["rule_id"],
                    "reps": s["reps"],
                    "text": f"{prefix} {s['default_text']}",
                }
                for s in p["sentences"]
            ],  # fmt: skip
            "next_set": {
                "rule_id": p["next_set"]["rule_id"],
                "text": p["next_set"]["default_text"],
            },
        }

    return reply


def fake_client(tmp_path: Path, reply: Any) -> FakeClient:
    return FakeClient(json_reply=reply, settings=Settings(runs_dir=tmp_path / "runs"))


async def _run_job(
    servers_dir: Path | None, stations_dir: Path, client: Any, data: dict | None = None
):
    """servers_dir 是 None：用套件自己的子 server 資料夾（和正式啟動一樣）。只跑 stations_dir 裡的站。"""
    if servers_dir is None:
        main = build_main()
    else:
        main = build_main(servers_dir=servers_dir, settings=McpSettings(servers_dir=servers_dir))
    station = load_stations(stations_dir)[0].station
    station.client = client
    async with Client(main) as c:
        ctx = JobContext(
            job_id=JOB,
            user_id=USER,
            session_id="demo-bicep-0001",
            exercise="bicep_curl",
            lang="en",
            mcp=McpCaller(c, job_id=JOB),
            data={"judge_results": judge_results(), "rest_advice": rest()}
            if data is None
            else data,
        )
        records = await run_stations(ctx, stations_dir=stations_dir, mode="sequential")
        denied = None
        try:
            await ctx.mcp_readonly.call_tool("profile_save", {"user_id": USER, "profile": {}})
        except ReadOnlyToolError as e:
            denied = e
    return ctx, records, denied


def run_job(servers_dir, stations_dir, client, data=None):
    return asyncio.run(_run_job(servers_dir, stations_dir, client, data))


def assert_contract(report: dict) -> None:
    assert contracts.validate("report", report) == []


# ---- 10、11：走一次流程，三種元件都有呼叫 ------------------------------------------------------


def test_job_with_coach_station_gives_a_contract_report(servers_dir, stations_dir, tmp_path):
    client = fake_client(tmp_path, rewrite_all())
    ctx, records, _ = run_job(servers_dir, stations_dir, client)
    (rec,) = records
    assert rec.name == "coach" and rec.status == "done", rec.error
    report = ctx.report
    assert_contract(report)
    (answered_by,) = {m for m, _ in client.json_calls}  # FakeClient 記下實際叫的那顆
    assert report["meta"] == {
        "source": "coach", "verified_by": None, "prompt_ref": "coach_report_v1", "llm_fallback": False,
        "model": answered_by,
    }  # fmt: skip
    assert isinstance(answered_by, str) and answered_by
    assert report["policy"] == {"level": "beginner", "max_to_fix": 2}
    assert report["sections"]["next_set"]["rest_sec"] == 90
    # 句子是語言模型寫的（照內建訊息改寫）
    fix = [c for c in report["claims"] if c["section"] == "to_fix"]
    assert fix and all(c["text"].startswith("Try this:") for c in fix)
    assert [e for e in report["errors"] if e["code"] == "text_rejected"] == []
    kinds = {(t.kind, t.name) for t in rec.tool_calls}
    assert kinds == {
        ("tool", "session_get_session"),
        ("tool", "profile_get_policy"),
        ("resource", "gc://standards/rules/{exercise}"),
        ("prompt", "coach_report"),
    }
    assert all(t.ok for t in rec.tool_calls)
    assert ctx.data["coach_draft"].session_id == "demo-bicep-0001"


# ---- 12：提示詞真的來自 MCP ----------------------------------------------------------------


def test_system_message_follows_the_coach_server_prompt(servers_dir, stations_dir, tmp_path):
    client = fake_client(tmp_path, rewrite_all())
    run_job(servers_dir, stations_dir, client)
    before = client.json_calls[0][1][0]
    assert before["role"] == "system"
    assert before["content"].startswith("Write the sentences of one workout-set report")

    src = (servers_dir / "coach.py").read_text(encoding="utf-8")
    changed = src.replace(
        "Write the sentences of one workout-set report", "PROMPT CHANGED ON THE SERVER: write the"
    )
    assert changed != src
    (servers_dir / "coach.py").write_text(changed, encoding="utf-8")
    client2 = fake_client(tmp_path, rewrite_all())
    run_job(servers_dir, stations_dir, client2)
    after = client2.json_calls[0][1][0]
    assert after["content"].startswith("PROMPT CHANGED ON THE SERVER")


def test_coach_module_has_no_prompt_text():
    src = (ROOT / "src/groundedcoach/agents/coach.py").read_text(encoding="utf-8")
    assert "You are" not in src


# ---- 13：模型不能改事實（五種已知會被擋的回覆）-----------------------------------------------


def _tamper(case: str):
    base = rewrite_all()

    def reply(messages, model):
        out = base(messages, model)
        first = out["sentences"][0]
        if case == "a_extra_sentence":
            out["sentences"].append(
                {"id": "s99", "rule_id": None, "reps": [], "text": "Drop the weight to 5 kg."}
            )
        elif case == "b_changed_rule_id":
            first["rule_id"] = "elbow_flare"
        elif case == "b_changed_reps":
            first["reps"] = [1, 2]
        elif case == "c_invented_number":
            first["text"] = "Keep your elbow angle between 170 and 180 degrees at the bottom."
        elif case == "d_code_word":
            first["text"] = "Rep 5 was flagged as low_confidence, so slow down."
        elif case == "e_rest_seconds":
            out["next_set"]["text"] = "Next set: keep your body still. Rest 60 seconds first."
        return out

    return reply


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("a_extra_sentence", None),
        ("b_changed_rule_id", "changed_rule_id"),
        ("b_changed_reps", "changed_reps"),
        ("c_invented_number", "number_not_in_facts:170"),
        ("d_code_word", "code_word:low_confidence"),
        ("e_rest_seconds", "rest_sec_mismatch:60"),
    ],
)
def test_model_cannot_change_facts(servers_dir, stations_dir, tmp_path, case, reason):
    ctx, records, _ = run_job(servers_dir, stations_dir, fake_client(tmp_path, _tamper(case)))
    assert records[0].status == "done", records[0].error
    report = ctx.report
    assert_contract(report)
    draft = ctx.data["coach_draft"]
    by_id = {c["id"]: c for c in report["claims"]}
    if reason is None:  # (a) 多出來的句子被丟掉，放在 removed
        assert [r["text"] for r in report["removed"]] == ["Drop the weight to 5 kg."]
        assert report["removed"][0]["verifier"]["reason_code"] == "not_in_candidates"
        assert "s99" not in by_id
        assert [e for e in report["errors"] if e["code"] == "text_rejected"] == []
        return
    rejected = [e for e in report["errors"] if e["code"] == "text_rejected"]
    assert len(rejected) == 1 and rejected[0]["message"].endswith(reason)
    sid = rejected[0]["message"].split(":")[0]
    s = draft.by_id()[sid]
    assert by_id[sid]["text"] == s.default_text  # 退回內建訊息
    # 事實以程式的為準
    assert by_id[sid]["rule_id"] == s.rule_id and by_id[sid]["evidence"] == s.evidence
    if case == "e_rest_seconds":
        assert by_id[sid]["section"] == "next_set"
        assert report["sections"]["next_set"]["rest_sec"] == 90
    # 其他句子照樣用語言模型寫的
    others = [c for c in report["claims"] if c["section"] == "to_fix" and c["id"] != sid]
    assert others and all(c["text"].startswith("Try this:") for c in others)
    assert report["meta"]["llm_fallback"] is False


# ---- 14：只拿得到唯讀工具 ------------------------------------------------------------------


def test_coach_caller_cannot_call_profile_save(servers_dir, stations_dir, tmp_path):
    _, _, denied = run_job(servers_dir, stations_dir, fake_client(tmp_path, rewrite_all()))
    assert isinstance(denied, ReadOnlyToolError) and denied.tool == "profile_save"


def test_write_report_refuses_a_writable_caller(servers_dir):
    async def main():
        srv = build_main(servers_dir=servers_dir, settings=McpSettings(servers_dir=servers_dir))
        async with Client(srv) as c:
            await write_report(McpCaller(c, job_id=JOB), None, session_id="x", user_id=USER)

    with pytest.raises(StationError) as e:
        asyncio.run(main())
    assert e.value.code == "coach_needs_readonly"


# ---- 15：語言模型壞掉也有報告 ---------------------------------------------------------------


@pytest.mark.parametrize("broken", ["timeout", "bad_json", "off"])
def test_llm_failure_still_gives_a_report(servers_dir, stations_dir, tmp_path, broken):
    if broken == "timeout":
        client = fake_client(tmp_path, GCError("llm call timed out after 20s (fake)"))
    elif broken == "bad_json":
        client = fake_client(tmp_path, "not json at all")
    else:
        client = None  # GC_COACH_LLM=off
    ctx, records, _ = run_job(servers_dir, stations_dir, client)
    assert records[0].status == "done", records[0].error
    report = ctx.report
    assert_contract(report)
    assert report["meta"]["llm_fallback"] is True
    assert report["meta"]["model"] is None  # 沒用語言模型寫：model 是 null（合約 C1 1.1）
    assert any(e["code"] == "llm_failed" for e in report["errors"])
    draft = ctx.data["coach_draft"]
    assert [c["text"] for c in report["claims"]] == [s.default_text for s in draft.sentences()]
    # X16：逾時＝主用 1 次就換備援；格式不對＝主用再叫 1 次才換備援
    expected_calls = {"timeout": 2, "bad_json": 3, "off": None}[broken]
    if client is not None:
        assert len(client.json_calls) == expected_calls


def test_gc_coach_llm_off_means_no_client(monkeypatch):
    from groundedcoach.agents.coach import load_client

    monkeypatch.setenv("GC_COACH_LLM", "off")
    assert load_client() is None
    monkeypatch.setenv("GC_COACH_LLM", "maybe")
    with pytest.raises(GCError):
        load_client()


# ---- 16：個資不外送 ------------------------------------------------------------------------


def test_messages_to_the_model_have_no_personal_data(servers_dir, stations_dir, tmp_path):
    client = fake_client(tmp_path, rewrite_all())
    run_job(servers_dir, stations_dir, client)
    ((_model, messages),) = client.json_calls
    sent = json.dumps(messages, ensure_ascii=False)
    # 「weight」這個字本來就會出現（規則訊息 Lower the weight…），所以查欄位名與值
    for secret in (str(HEIGHT), str(WEIGHT), "height_cm", "weight_kg", USER, "demo-bicep-0001"):
        assert secret not in sent, secret


def test_llm_schema_is_strict():
    def walk(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert sorted(node["required"]) == sorted(node["properties"])
            for child in node["properties"].values():
                walk(child)
        if node.get("type") == "array":
            walk(node["items"])

    walk(LLM_SCHEMA)


def test_without_rest_advice_or_judge_results(servers_dir, stations_dir, tmp_path):
    ctx, records, _ = run_job(servers_dir, stations_dir, fake_client(tmp_path, rewrite_all()), {})
    assert records[0].status == "done", records[0].error
    assert_contract(ctx.report)
    assert ctx.report["sections"]["next_set"]["rest_sec"] is None


# ---- 自查補的 -------------------------------------------------------------------------


class _Reply:
    def __init__(self, data, model="stub-model"):
        self.data = data
        self.model = model  # X16 的 LLMJsonResult 一定有 model（實際回答的那顆）


class _StubClient:
    """不經 X16 的 schema 驗證，直接回任意形狀（模擬別的 client 或壞掉的輸出）。"""

    def __init__(self, data):
        self.data = data

    async def achat_json(self, messages, **kw):
        return _Reply(self.data)


@pytest.mark.parametrize("data", [[], "just text", {"overview": "x", "sentences": "nope"}])
def test_badly_shaped_model_output_falls_back(servers_dir, stations_dir, data):
    ctx, records, _ = run_job(servers_dir, stations_dir, _StubClient(data))
    assert records[0].status == "done", records[0].error
    assert_contract(ctx.report)
    assert ctx.report["meta"]["llm_fallback"] is True
    draft = ctx.data["coach_draft"]
    assert [c["text"] for c in ctx.report["claims"]] == [s.default_text for s in draft.sentences()]


def test_reps_that_are_not_integers_count_as_changed(servers_dir, stations_dir, tmp_path):
    def reply(messages, model):
        out = rewrite_all()(messages, model)
        out["sentences"][0]["reps"] = ["4", 5, 6]
        return out

    # 用 _StubClient 繞過 X16 的 schema（X16 會先把字串的 reps 擋成格式錯）
    class Client2(_StubClient):
        async def achat_json(self, messages, **kw):
            return _Reply(reply(messages, "stub"))

    ctx, records, _ = run_job(servers_dir, stations_dir, Client2(None))
    rejected = [e for e in ctx.report["errors"] if e["code"] == "text_rejected"]
    assert [e["message"].split(": ")[1] for e in rejected] == ["changed_reps"]
    assert ctx.report["meta"]["llm_fallback"] is False
    assert ctx.report["meta"]["model"] == "stub-model"  # 只退一句，其他句仍是模型寫的


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("Keep your body still on reps 4-6.", True),  # 4-6 是 4 和 6，不是 -6
        ("Keep your body still: 0 swings next time.", False),  # 0 不在事實裡（機率 0.14 不放行 0）
        ("Your torso tilted -5 degrees.", False),
        ("Your torso swung 14 degrees on rep 5.", True),  # 14.2 四捨五入
    ],
)
def test_number_check_edges(text, ok):
    d = build_candidates(
        contract_session(), load(RULES), judge_results(), policy("beginner"), rest()
    )
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert (check_text(trunk, text, d) is None) is ok


def _draft(lang: str = "en", rules: dict | None = None, rest_advice: dict | None = None):
    return build_candidates(
        contract_session(),
        rules or load(RULES),
        judge_results(),
        policy("beginner"),
        rest() if rest_advice is None else rest_advice,
        lang=lang,
    )


@pytest.mark.parametrize(
    ("lang", "section", "text", "reason"),
    [
        # 審查第 1 輪建議 1：數字寫成文字也要擋（程式給的休息秒數是 90）
        ("en", "next_set", "Next set: keep your body still. Rest sixty seconds first.",
         "rest_sec_mismatch:sixty"),
        ("zh", "next_set", "下一組：身體保持穩定。先休息六十秒。", "rest_sec_mismatch:六十"),
        ("en", "to_fix", "Keep your torso between one hundred seventy and one hundred eighty degrees.",
         "number_not_in_facts:one hundred seventy"),
        ("zh", "to_fix", "第四、五下軀幹晃了一百七十度。", "number_not_in_facts:一百七十"),
        # 寫成文字但數字對的照樣過；分鐘換算成秒
        ("en", "next_set", "Next set: keep your body still. Rest ninety seconds first.", None),
        ("en", "next_set", "Next set: keep your body still. Rest 1.5 minutes first.", None),
        ("zh", "next_set", "下一組：身體保持穩定。先休息九十秒。", None),
        ("zh", "next_set", "下一組：身體保持穩定。先休息一分半。", None),
        ("en", "to_fix", "Your torso swung about fourteen degrees on reps four and five.", None),
        # 審查第 1 輪建議 3：只容許四捨五入到整數（事實是 14.2、機率 0.86）
        ("en", "to_fix", "Your torso swung 14.24 degrees.", "number_not_in_facts:14.24"),
        ("en", "to_fix", "The model was 0.9 sure.", "number_not_in_facts:0.9"),
        ("en", "to_fix", "The model was 86% sure; your torso swung 14.2 degrees.", None),
        # 自查：沒寫數字的時間也不能繞過休息秒數；分＋秒合起來算
        ("en", "next_set", "Next set: keep your body still. Rest a minute first.",
         "rest_sec_mismatch:minute"),
        ("zh", "next_set", "下一組：身體保持穩定。先休息幾秒。", "rest_sec_mismatch:秒"),
        ("zh", "next_set", "下一組：身體保持穩定。先休息半分鐘。", "rest_sec_mismatch:分鐘"),
        ("zh", "next_set", "下一組：身體保持穩定。先休息 1分30秒。", None),
        ("zh", "next_set", "下一組：身體保持穩定。先休息一分三十秒。", None),
        ("en", "next_set", "Next set: keep your body still. Rest 1 minute and 30 seconds.", None),
        ("en", "next_set", "Next set: keep your body still. Rest 1 minute 20 seconds.",
         "rest_sec_mismatch:1"),
        # 自查：慣用語、代名詞的 one 不是數字
        ("zh", "to_fix", "第 4、5、6 下身體晃動，這組做得十分吃力，千萬穩住。", None),
        ("en", "to_fix", "Focus on one cue: keep your body still on reps 4, 5 and 6.", None),
    ],
)  # fmt: skip
def test_number_words_and_rounding(lang, section, text, reason):
    d = _draft(lang)
    s = d.next_set_sentence if section == "next_set" else d.to_fix[0]
    assert s.rule_id == "trunk_swing" or section == "next_set"
    assert check_text(s, text, d) == reason


def test_rest_seconds_must_equal_rest_sec_even_if_the_cue_has_that_number():
    """審查第 1 輪建議 4：規則訊息帶的數字（例 10）不能拿來當休息秒數。"""
    rules = load(RULES)
    for fc in rules["form_checks"]:
        if fc["id"] == "trunk_swing":
            fc["message"] = {"en": "Keep your torso within 10 degrees", "zh": "軀幹保持在 10 度內"}
    d = _draft(rules=rules)
    ns = d.next_set_sentence
    ok = "Next set: keep your torso within 10 degrees. Rest 90 seconds first."
    assert check_text(ns, ok, d) is None
    bad = "Next set: keep your torso within 10 degrees. Rest 10 seconds first."
    assert check_text(ns, bad, d) == "rest_sec_mismatch:10"


def test_rest_seconds_without_rest_advice_are_rejected():
    d = _draft(rest_advice={})
    assert d.next_set["rest_sec"] is None
    ns = d.next_set_sentence
    assert check_text(ns, "Next set: keep your body still. Rest 60 seconds.", d) == (
        "rest_sec_mismatch:60"
    )


def test_default_servers_dir_with_real_standards_and_stubs(stations_dir, tmp_path, monkeypatch):
    """套件自己的子 server 資料夾（真的 standards、coach；其他由 D1c 假站回合約範例）跑一次 50 站。

    站只放 50_coach：預設站資料夾還有別票的站（例 90_retention 會清檔），這裡不跑。
    """
    monkeypatch.setenv("GC_MCP_STUBS", "on")
    # session_get_session 是真的（ROY-675）：讀 runs/sessions/<id>.json，正式流程由分析那一站寫；
    # 這裡先放合約的範例 session（和假站回的同一份）
    from groundedcoach.contracts import contracts_dir

    sessions = tmp_path / "runs" / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    shutil.copy(
        contracts_dir() / "fixtures/session/bicep_curl.json", sessions / "demo-bicep-0001.json"
    )
    ctx, records, _ = run_job(None, stations_dir, fake_client(tmp_path, rewrite_all()))
    (rec,) = records
    assert rec.name == "coach" and rec.status == "done", rec.error
    assert_contract(ctx.report)
    assert ctx.report["meta"]["llm_fallback"] is False
    assert {t.kind for t in rec.tool_calls} == {"tool", "resource", "prompt"}
    assert any(
        c["section"] == "to_fix" and c["rule_id"] == "trunk_swing" for c in ctx.report["claims"]
    )


def test_caution_is_added_by_the_program_if_the_model_drops_it():
    """審查第 1 輪建議 2：有傷病時的提醒句由程式保證，模型漏掉就補在句尾。"""
    d = build_candidates(
        contract_session(), load(RULES), judge_results(), policy("injured"), rest()
    )
    caution = "Stop the set if your shoulder hurts."
    with_caution = [s for s in d.to_fix if s.facts["caution"]]
    assert with_caution and all(s.facts["caution"] == caution for s in with_caution)
    # 做得好那句用內建句：「Keep your body still.」是要改的提醒，寫進做得好會被當成更正句退回（ROY-802）
    data = {
        "overview": d.overview_sentence.default_text,
        "sentences": [
            {
                "id": s.id,
                "rule_id": s.rule_id,
                "reps": s.reps,
                "text": "Keep your body still." if s.section == "to_fix" else s.default_text,
            }
            for s in [*d.to_fix, *([d.did_well] if d.did_well else [])]
        ],
        "next_set": {"rule_id": d.next_set_sentence.rule_id, "text": "Next set: stay still."},
    }
    applied = apply_llm_output(d, data)
    assert applied.errors == []
    for s in d.to_fix:
        if s.facts["caution"]:
            assert s.text == f"Keep your body still. {caution}"
        else:
            assert s.text == "Keep your body still."
    # 模型自己寫了提醒句：不重複補
    data["sentences"][0]["text"] = f"Keep your body still. {caution}"
    apply_llm_output(d, data)
    assert d.to_fix[0].text.count(caution) == 1


@pytest.mark.parametrize("bad", ["abc", "0", "-5"])
def test_bad_llm_budget_setting_is_an_error_not_a_silent_fallback(
    servers_dir, stations_dir, tmp_path, monkeypatch, bad
):
    """審查第 1 輪建議 7：GC_COACH_LLM_BUDGET_SEC 設錯要報設定錯誤，不能默默退成 llm_failed。"""
    monkeypatch.setenv("GC_COACH_LLM_BUDGET_SEC", bad)
    client = fake_client(tmp_path, rewrite_all())
    ctx, records, _ = run_job(servers_dir, stations_dir, client)
    (rec,) = records
    assert rec.status == "failed"
    assert "GC_COACH_LLM_BUDGET_SEC" in json.dumps(rec.error, ensure_ascii=False)
    assert client.json_calls == []  # 設定錯就不叫語言模型
    assert "meta" not in ctx.report


def test_load_client_only_swallows_a_missing_key(monkeypatch):
    """審查第 1 輪建議 7：沒金鑰才退回內建訊息；其他設定錯要報出來（agents/settings.py：不默默用預設）。"""
    import groundedcoach.config as config
    from groundedcoach.agents.coach import load_client
    from groundedcoach.errors import MissingAPIKey

    def missing_key():
        raise MissingAPIKey("OPENROUTER_API_KEY not set")

    def bad_setting():
        raise GCError("GC_LLM_TIMEOUT_SEC 要是秒數，收到 'x'")

    monkeypatch.setattr(config, "load_settings", missing_key)
    assert load_client() is None
    monkeypatch.setattr(config, "load_settings", bad_setting)
    with pytest.raises(GCError, match="GC_LLM_TIMEOUT_SEC"):
        load_client()


def test_rest_seconds_allow_rounding_to_an_integer():
    d = _draft(rest_advice=rest() | {"seconds": 67.5})
    ns = d.next_set_sentence
    assert check_text(ns, "Next set: keep your body still. Rest 68 seconds first.", d) is None
    assert check_text(ns, "Next set: keep your body still. Rest 67.5 seconds first.", d) is None
    bad = "Next set: keep your body still. Rest 67 seconds first."
    assert check_text(ns, bad, d) == "rest_sec_mismatch:67"


def test_caution_written_with_other_case_or_punctuation_is_not_added_again():
    d = build_candidates(
        contract_session(), load(RULES), judge_results(), policy("injured"), rest()
    )
    s = next(s for s in d.to_fix if s.facts["caution"])
    data = {
        "overview": d.overview_sentence.default_text,
        "sentences": [
            {
                "id": s.id,
                "rule_id": s.rule_id,
                "reps": s.reps,
                "text": "Keep your body still, and stop the set if your shoulder hurts!",
            }
        ],  # fmt: skip
        "next_set": {"rule_id": d.next_set_sentence.rule_id, "text": "Next set: stay still."},
    }
    apply_llm_output(d, data)
    assert s.text == "Keep your body still, and stop the set if your shoulder hurts!"
