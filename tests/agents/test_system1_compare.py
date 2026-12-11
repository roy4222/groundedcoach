"""D6a4（ROY-666）：80 System 1 對照站。

流程照真的跑：fastmcp.Client 連一個假的 MCP server（只有 session_save_report），
暫存的站資料夾放一個假的 70 存檔站（放 session、報告並存第一次）和真的 80 站（shim 載入同一個物件）。
語言模型一律用 FakeClient 或假的 HTTP 傳輸，不打網路。
"""

from __future__ import annotations

import importlib
import inspect
import json
import time
from pathlib import Path
from typing import Any

import httpx
import openai
import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context

from groundedcoach.agents import job_state, load_stations
from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.client import FakeClient, make_client
from groundedcoach.llm.prompts import system1_naive_messages

REPO = Path(__file__).resolve().parents[2]
SESSION_PATH = REPO / "contracts" / "fixtures" / "session" / "bicep_curl.json"
REPORT_SCHEMA = REPO / "contracts" / "schema" / "report.schema.json"
REPORT_FIXTURE = REPO / "contracts" / "fixtures" / "report" / "all_verified.json"

MOD = importlib.import_module("groundedcoach.agents.stations.80_system1_compare")
STATION = MOD.station

# 合約 C1 步驟 2（contracts/src/report.ts 的 System1）
CONTRACT_SYSTEM1_KEYS = ["text", "model", "prompt_ref", "call_id", "lang", "error"]
MIDTERM_MODEL = "deepseek/deepseek-v4.1-flash-1017"
FAKE_KEY = "test-only-not-a-real-key-7Qx2"

# emoji、Markdown、中文、行尾空白、連續空行：全都要原樣存下來
RAW_REPLY = (
    "## 💪 Great set!\n\n"
    "- **Elbows**: keep them tucked 👍  \n"
    "- _Tempo_: try 2 s down / 1 s up\n\n\n"
    "> 手肘再收一點 🔥\n\n"
    "| rep | note |\n|---|---|\n| 3 | `swing` |\n\n"
    "```\nreps: 6\n```\n"
)

MINIMAL_REPORT = {
    "session_id": "demo-bicep-0001",
    "lang": "en",
    "summary": "6 reps counted.",
    "claims": [{"id": "s1", "text": "You did 6 reps."}],
    "system1": None,
}


MAIN_REPORT = {k: v for k, v in MINIMAL_REPORT.items() if k != "system1"}


# ── 假的 MCP server 與上游站 ────────────────────────────────────────────────────


class SaveProbe:
    def __init__(self) -> None:
        self.saved: list[dict[str, Any]] = []
        self.fail_on: set[int] = set()  # 第幾次（從 1 數）存檔要失敗


@pytest.fixture
def save_probe() -> SaveProbe:
    return SaveProbe()


@pytest.fixture
def server(save_probe: SaveProbe) -> FastMCP:
    """覆寫 conftest 的 server：run_job 改連這個。"""
    srv = FastMCP("fake-session")

    @srv.tool(annotations={"readOnlyHint": True})
    async def ping() -> str:
        return "pong"

    @srv.tool(annotations={"readOnlyHint": False})
    async def session_save_report(
        ctx: Context, user_id: str, session_id: str, report: dict
    ) -> dict:
        n = len(save_probe.saved) + 1
        if n in save_probe.fail_on:
            raise ToolError(f"disk full while saving {session_id}")
        save_probe.saved.append({"user_id": user_id, "session_id": session_id, "report": report})
        return report

    return srv


@pytest.fixture(autouse=True)
def _hermetic_env(monkeypatch, tmp_path):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    for name in ("GC_LLM_MODEL", "GC_LLM_SYSTEM1_MODEL", "GC_LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def flow(stations_dir: Path, write_station):
    """暫存站資料夾：70 假存檔站（放 session 與報告、存第一次）＋真的 80 站。"""

    def _setup(base_report: dict | None = None, *, lang: str = "en") -> None:
        report_path = stations_dir / "_base_report.json"
        report_path.write_text(json.dumps(base_report or MINIMAL_REPORT), encoding="utf-8")
        write_station(
            "70_save.py",
            f"""
            import json
            from pathlib import Path
            ctx.data["session"] = json.loads(Path({str(SESSION_PATH)!r}).read_text("utf-8"))
            ctx.session_id = ctx.data["session"]["session_id"]
            ctx.lang = {lang!r}
            ctx.report.update(json.loads(Path({str(report_path)!r}).read_text("utf-8")))
            await ctx.mcp.call_tool(
                "session_save_report",
                {{"user_id": ctx.user_id, "session_id": ctx.session_id, "report": ctx.report}},
            )
            """,
            display="Save report",
        )
        (stations_dir / "80_system1_compare.py").write_text(
            "import importlib\n\n"
            "station = importlib.import_module("
            "'groundedcoach.agents.stations.80_system1_compare').station\n",
            encoding="utf-8",
        )

    return _setup


def fake_llm(monkeypatch, reply) -> FakeClient:
    client = FakeClient(reply, settings=load_settings())
    monkeypatch.setattr(STATION, "client_factory", lambda: client)
    return client


def call_rows() -> list[dict[str, Any]]:
    return CallLogger(load_settings().runs_dir / "llm_calls.jsonl").read_all()


def record(run, name: str):
    return next(r for r in run.records if r.name == name)


def without_system1(report: dict) -> dict:
    return {k: v for k, v in report.items() if k != "system1"}


# ── 站介面 ─────────────────────────────────────────────────────────────────────


def test_station_is_loaded_at_stage_80_and_optional():
    loaded = {s.name: s for s in load_stations()}
    s = loaded["system1_compare"]
    assert (s.stage, s.station.required) == (80, False)
    assert s.station is STATION
    assert s.station.display_name.isascii()
    assert MOD.SYSTEM1_KEYS == tuple(CONTRACT_SYSTEM1_KEYS)


# ── 驗收 1：compare 開才多一個 system1 區塊；沒帶時照合約留 null ─────────────────


def test_compare_adds_system1_block_and_resaves(flow, run_job, save_probe, monkeypatch):
    flow()
    fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="sequential", options={"compare": True})

    assert job_state(run.records) == "done"
    assert record(run, "system1_compare").status == "done"
    s1 = run.ctx.report["system1"]
    assert list(s1) == CONTRACT_SYSTEM1_KEYS  # 合約物件不收多餘的鍵
    assert s1["text"] == RAW_REPLY
    assert (s1["model"], s1["prompt_ref"], s1["lang"], s1["error"]) == (
        "fake",
        "system1_naive_v1",
        "en",
        None,
    )
    # 存兩次：70 存主報告，80 補上 system1 再存一次
    assert len(save_probe.saved) == 2
    first, second = (s["report"] for s in save_probe.saved)
    assert first["system1"] is None
    assert second["system1"] == s1
    assert without_system1(second) == without_system1(first) == MAIN_REPORT
    assert save_probe.saved[1]["session_id"] == "demo-bicep-0001"
    print("[keys compare=on ]", list(second), "system1:", list(second["system1"]))


def test_without_compare_system1_stays_null_and_nothing_runs(
    flow, run_job, save_probe, monkeypatch
):
    flow()
    client = fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="sequential", options={})

    assert record(run, "system1_compare").status == "skipped"
    assert "system1" in run.ctx.report and run.ctx.report["system1"] is None
    assert client.calls == [] and call_rows() == []
    assert len(save_probe.saved) == 1  # 只有 70 存的那一次
    print("[keys compare=off]", list(save_probe.saved[0]["report"]), "system1: None")


def test_compare_false_is_the_same_as_not_sent(flow, run_job, save_probe, monkeypatch):
    flow()
    client = fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="parallel", options={"compare": False})
    assert record(run, "system1_compare").status == "skipped"
    assert client.calls == [] and run.ctx.report["system1"] is None


@pytest.mark.skipif(not REPORT_SCHEMA.is_file(), reason="合約 C1 步驟 2（PR #20）還沒合併")
@pytest.mark.parametrize("compare", [True, False])
def test_both_reports_pass_the_report_contract(compare, flow, run_job, save_probe, monkeypatch):
    jsonschema = pytest.importorskip("jsonschema")
    base = json.loads(REPORT_FIXTURE.read_text("utf-8"))
    base["system1"] = None
    flow(base)
    fake_llm(monkeypatch, RAW_REPLY)
    run_job(mode="sequential", options={"compare": compare})

    saved = save_probe.saved[-1]["report"]
    schema = json.loads(REPORT_SCHEMA.read_text("utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    problems = [f"{list(e.absolute_path)}: {e.message}" for e in validator.iter_errors(saved)]
    assert problems == []
    s1_schema = schema["$defs"]["Report"]["properties"]["system1"]["anyOf"][0]
    assert s1_schema["required"] == CONTRACT_SYSTEM1_KEYS
    # 站和合約的 system1.text 上限要一致（12/11 PM 定 8000，由 ROY-618 改合約）
    text_max = next(
        a["maxLength"] for a in s1_schema["properties"]["text"]["anyOf"] if "maxLength" in a
    )
    assert text_max == MOD.SYSTEM1_TEXT_MAX
    assert (saved["system1"] is None) is (not compare)


# ── 驗收 2：和期中同一個基準（請求只有 model 與 messages、提示詞逐字相同） ──────────


@pytest.mark.skipif(
    "role" not in inspect.signature(make_client).parameters,
    reason="X16 的 make_client(role=)（PR #14）還沒合併",
)
def test_request_is_the_midterm_request(flow, run_job, save_probe, monkeypatch):
    """不換 client_factory：走正式的 make_client(role="system1")，只把 HTTP 傳輸換成假的。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "gen-test",
                "object": "chat.completion",
                "created": 0,
                "model": MIDTERM_MODEL,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": RAW_REPLY},
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    real_openai = openai.OpenAI

    def openai_with_fake_wire(*args, **kwargs):
        kwargs["http_client"] = httpx.Client(transport=httpx.MockTransport(handler))
        return real_openai(*args, **kwargs)

    monkeypatch.setattr(openai, "OpenAI", openai_with_fake_wire)
    flow()
    run = run_job(mode="sequential", options={"compare": True})

    assert len(bodies) == 1
    body = bodies[0]
    session = json.loads(SESSION_PATH.read_text("utf-8"))
    expected = system1_naive_messages(session, "en")
    print("[system1-request] keys:", sorted(body), "model:", body["model"])
    print(
        "[system1-request] messages == system1_naive_messages(session, 'en'):",
        body["messages"] == expected,
    )
    assert set(body) == {"model", "messages"}
    assert body["model"] == MIDTERM_MODEL
    assert body["messages"] == expected  # 逐字相同（含 system 句與 user 的 JSON 縮排）
    s1 = run.ctx.report["system1"]
    assert (s1["model"], s1["text"], s1["error"]) == (MIDTERM_MODEL, RAW_REPLY, None)
    assert FAKE_KEY not in json.dumps(run.ctx.report)


def test_messages_come_from_the_midterm_prompt(flow, run_job, monkeypatch):
    flow()
    client = fake_llm(monkeypatch, RAW_REPLY)
    run_job(mode="sequential", options={"compare": True})
    session = json.loads(SESSION_PATH.read_text("utf-8"))
    assert client.calls == [system1_naive_messages(session, "en")]


# ── 驗收 3：原文不動 ───────────────────────────────────────────────────────────


def test_raw_text_is_stored_byte_for_byte(flow, run_job, save_probe, monkeypatch):
    flow()
    fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="sequential", options={"compare": True})

    s1 = run.ctx.report["system1"]
    stored = save_probe.saved[-1]["report"]["system1"]["text"]  # 經過 MCP 的 JSON 來回
    assert s1["text"] == stored == RAW_REPLY
    assert stored.encode("utf-8") == RAW_REPLY.encode("utf-8")
    rows = call_rows()
    assert len(rows) == 1
    row = rows[0]
    assert (row["call_id"], row["prompt_ref"], row["mode"], row["text"]) == (
        s1["call_id"],
        s1["prompt_ref"],
        "system1",
        RAW_REPLY,
    )


def test_zh_job_uses_ctx_lang(flow, run_job, monkeypatch):
    flow(lang="zh")
    client = fake_llm(monkeypatch, "做得好 👍")
    run = run_job(mode="sequential", options={"compare": True})
    s1 = run.ctx.report["system1"]
    assert (s1["lang"], s1["text"]) == ("zh", "做得好 👍")
    assert client.calls[0][-1]["content"].endswith("Reply in 繁體中文.")


# ── 驗收 4：System 1 失敗或逾時不影響主報告 ──────────────────────────────────────


def test_llm_failure_keeps_main_report(flow, run_job, save_probe, monkeypatch):
    def boom(messages):
        raise GCError("llm call failed: 503 Service Unavailable\nupstream overloaded")

    flow()
    fake_llm(monkeypatch, boom)
    run = run_job(mode="sequential", options={"compare": True})

    assert job_state(run.records) == "done"
    assert record(run, "system1_compare").status == "done"
    s1 = run.ctx.report["system1"]
    assert s1["text"] is None and s1["call_id"] is None
    assert s1["error"] == "llm call failed: 503 Service Unavailable upstream overloaded"
    assert "\n" not in s1["error"]
    assert list(s1) == CONTRACT_SYSTEM1_KEYS
    assert without_system1(save_probe.saved[-1]["report"]) == MAIN_REPORT
    print("[system1.error]", s1["error"])


def test_llm_timeout_keeps_main_report(flow, run_job, save_probe, monkeypatch):
    monkeypatch.setattr(MOD, "LLM_TIMEOUT_S", 0.1)

    def slow(messages):
        time.sleep(0.6)
        return "too late"

    flow()
    fake_llm(monkeypatch, slow)
    t0 = time.perf_counter()
    run = run_job(mode="sequential", options={"compare": True})

    assert job_state(run.records) == "done"
    rec = record(run, "system1_compare")
    assert rec.status == "done" and rec.ms < 500  # 沒等到模型回來
    s1 = run.ctx.report["system1"]
    assert s1["text"] is None
    assert s1["error"] == "system1 call timed out after 0.1s"
    assert save_probe.saved[-1]["report"]["system1"] == s1
    assert without_system1(save_probe.saved[-1]["report"]) == MAIN_REPORT
    assert time.perf_counter() - t0 < 5


def test_missing_api_key_is_an_error_line_not_a_crash(flow, run_job, monkeypatch):
    """沒換 client_factory、也沒有金鑰：建 client 就失敗，原因照樣寫進 system1.error。"""
    flow()
    run = run_job(mode="sequential", options={"compare": True})
    s1 = run.ctx.report["system1"]
    assert s1["text"] is None and s1["error"]
    assert s1["model"] == MIDTERM_MODEL  # 還沒有 client 時記設定的那顆
    assert job_state(run.records) == "done"


def test_resave_failure_fails_only_this_station(flow, run_job, save_probe, monkeypatch):
    save_probe.fail_on = {2}
    flow()
    fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="sequential", options={"compare": True})

    rec = record(run, "system1_compare")
    assert (rec.status, rec.error_code) == ("failed", "save_failed")
    assert "demo-bicep-0001" not in (rec.error or "")  # 不回顯參數值
    assert job_state(run.records) == "done"  # 選配的站失敗，工作照樣完成
    assert len(save_probe.saved) == 1 and save_probe.saved[0]["report"] == MINIMAL_REPORT


def test_system1_text_never_reaches_the_main_flow(flow, run_job, monkeypatch):
    """排在 Verifier（60）與存檔（70）之後，只寫 report.system1，不寫 ctx.data。"""
    flow()
    fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="parallel", options={"compare": True})

    order = [(r.stage, r.name) for r in run.records]
    assert order == sorted(order) and order[-1] == (80, "system1_compare")
    starts = [e["step_id"] for e in run.events if e["phase"] == "start"]
    assert starts.index("system1_compare") > starts.index("save")
    session = json.loads(SESSION_PATH.read_text("utf-8"))
    assert run.ctx.data == {"session": session}
    assert RAW_REPLY not in json.dumps(run.ctx.data, ensure_ascii=False)
    assert without_system1(run.ctx.report) == MAIN_REPORT


def test_no_session_fails_this_station_only(stations_dir, run_job, monkeypatch):
    (stations_dir / "80_system1_compare.py").write_text(
        "import importlib\n\nstation = importlib.import_module("
        "'groundedcoach.agents.stations.80_system1_compare').station\n",
        encoding="utf-8",
    )
    client = fake_llm(monkeypatch, RAW_REPLY)
    run = run_job(mode="sequential", options={"compare": True})
    rec = record(run, "system1_compare")
    assert (rec.status, rec.error_code) == ("failed", "no_session")
    assert client.calls == [] and "system1" not in run.ctx.report


# ── 驗收 5：回覆含金鑰或 data:image → 呼叫紀錄拒寫，system1.error 註明 ─────────────


def test_reply_with_api_key_is_refused_by_the_call_log(flow, run_job, save_probe, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    flow()
    fake_llm(monkeypatch, f"Your config: OPENROUTER_API_KEY={FAKE_KEY} 💪")
    run = run_job(mode="sequential", options={"compare": True})

    s1 = run.ctx.report["system1"]
    assert s1["text"] is None and s1["call_id"] is None
    assert "refusing to write a row that contains the API key" in s1["error"]
    assert call_rows() == []  # 守門：整列不寫
    everything = json.dumps(
        [run.ctx.report, save_probe.saved, run.events, [r.to_dict() for r in run.records]],
        ensure_ascii=False,
    )
    assert FAKE_KEY not in everything
    assert job_state(run.records) == "done"
    print("[system1.error]", s1["error"])


def test_reply_with_data_image_is_refused_by_the_call_log(flow, run_job, save_probe, monkeypatch):
    flow()
    fake_llm(monkeypatch, "Look: ![x](data:image/png;base64,iVBORw0KGgo=)")
    run = run_job(mode="sequential", options={"compare": True})

    s1 = run.ctx.report["system1"]
    assert s1["text"] is None
    assert "data:image" in s1["error"]
    assert call_rows() == []
    assert "base64" not in json.dumps(save_probe.saved[-1]["report"])
    print("[system1.error]", s1["error"])


# ── system1.text 上限 8000（12/11 PM 定）：不截斷、不修，存 null＋原因，call_id 留著可查原文 ──


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        ("a" * 8001, "over the contract limit 8000"),
        ("💪" * 4001, "over the contract limit 8000"),  # 4001 字但 UTF-16 是 8002 單位（Zod 算法）
        ("encoded as base64,QUJD", "image or base64"),
    ],
)
def test_reply_the_contract_cannot_hold_is_not_trimmed(reply, why, flow, run_job, monkeypatch):
    flow()
    fake_llm(monkeypatch, reply)
    run = run_job(mode="sequential", options={"compare": True})

    s1 = run.ctx.report["system1"]
    assert s1["text"] is None and why in s1["error"]
    rows = call_rows()
    assert s1["call_id"] == rows[0]["call_id"] and rows[0]["text"] == reply


@pytest.mark.parametrize(
    "reply",
    [
        "c" * 2001,  # 超過一般字串的 2000，但在 system1.text 的 8000 以內
        "b" * 7998 + "👍",  # UTF-16 剛好 8000
    ],
)
def test_reply_within_the_limit_is_kept_whole(reply, flow, run_job, monkeypatch):
    flow()
    fake_llm(monkeypatch, reply)
    run = run_job(mode="sequential", options={"compare": True})
    assert run.ctx.report["system1"]["text"] == reply


def test_error_line_that_looks_like_image_data_is_withheld(flow, run_job, monkeypatch):
    def echo(messages):
        raise GCError("llm call failed: 400 bad payload data,base64,QUJD")

    flow()
    fake_llm(monkeypatch, echo)
    run = run_job(mode="sequential", options={"compare": True})
    s1 = run.ctx.report["system1"]
    assert s1["text"] is None
    assert s1["error"] == "GCError: message withheld"


def test_key_crossing_the_one_line_cut_is_still_masked(flow, run_job, monkeypatch):
    """先遮金鑰再壓一行：金鑰剛好跨過第 300 字時，截斷後的前半段也不能留下。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    pad = 300 - len("RuntimeError: ") - len(" key=") - len(FAKE_KEY) // 2  # 金鑰跨過截斷點

    def leak(messages):
        raise RuntimeError("x" * pad + " key=" + FAKE_KEY)

    flow()
    fake_llm(monkeypatch, leak)
    run = run_job(mode="sequential", options={"compare": True})
    error = run.ctx.report["system1"]["error"]
    assert FAKE_KEY[:8] not in error
    assert "***" in error and "\n" not in error and len(error) <= 300


def test_failed_client_reports_the_configured_system1_model(flow, run_job, monkeypatch):
    """建 client 就失敗時，model 記 X16 設定的 system1 那顆（GC_LLM_SYSTEM1_MODEL），不是預設值。"""
    monkeypatch.setenv("GC_LLM_SYSTEM1_MODEL", "deepseek/some-other-model")
    flow()
    run = run_job(mode="sequential", options={"compare": True})
    s1 = run.ctx.report["system1"]
    assert s1["text"] is None and "OPENROUTER_API_KEY" in s1["error"]
    assert s1["model"] == "deepseek/some-other-model"
