"""D1f 的站（ROY-633）：每站只經 MCP 拿資料、ctx.data 的鍵、骨架拆兩個顯示步驟、決策模型的進度與平行。

MCP 這邊是測試自己的小 FastMCP（名字照命名表，走真的 MCP 協定、記憶體內連線），
所以站的行為和 D1c 假站的範例資料分開驗。整條路（主 server＋假站＋API）在 tests/e2e。
"""

from __future__ import annotations

import asyncio
import copy
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from groundedcoach import contracts
from groundedcoach.agents import JobContext, McpCaller, StageRecord, job_state, run_stations
from groundedcoach.agents.runner import DATA_KEYS
from groundedcoach.api.settings import load_api_settings

STATIONS_DIR = Path(__file__).resolve().parents[2] / "src/groundedcoach/agents/stations"
ALL_STATIONS = sorted(p.name for p in STATIONS_DIR.glob("[0-9][0-9]_*.py"))
# 這張票（D1f）放的站；Coach（50）、Verifier（60）等別張票的站在 tests/e2e 跟整條路一起驗
D1F_STATIONS = [
    "10_profile.py",
    "10_standards.py",
    "30_vision.py",
    "40_judge.py",
    "65_report_fallback.py",
    "70_persist.py",
]
SESSION = contracts.load_example("contracts/fixtures/session/bicep_curl.json")
COUNTED = [r["rep"] for r in SESSION["reps"] if r["counted"]]
# 題庫（gc://standards/questions/{exercise}）：q_elbow 對到規則、q_visible 是只有模型的題
QUESTIONS = [
    {"question_id": "q_visible", "maps_to_rule": None},
    {"question_id": "q_elbow", "maps_to_rule": "elbow_drift"},
]
JOB = {
    "job_id": "job_test",
    "user_id": "demo_novice",
    "session_id": "s_test",
    "exercise": "bicep_curl",
    "video_ref": "uploads/job_test/source.mp4",
}


@dataclass
class Fake:
    """測試用 server 的狀態：誰被呼叫、同時幾個 judge 在跑、哪幾下要失敗。"""

    session: dict = field(default_factory=lambda: copy.deepcopy(SESSION))
    reads: list[str] = field(default_factory=list)
    judge_delay: float = 0.0
    judge_fail: set[int] = field(default_factory=set)
    inflight: int = 0
    max_inflight: int = 0


def make_server(fake: Fake) -> FastMCP:
    s = FastMCP("fake_main")

    @s.tool(annotations={"readOnlyHint": True})
    def profile_get(user_id: str) -> dict:
        return {"user_id": user_id, "level": "beginner", "is_default": True}

    @s.tool(annotations={"readOnlyHint": True})
    def profile_get_policy(user_id: str, exercise: str) -> dict:
        return {"user_id": user_id, "exercise": exercise, "max_fixes": 3}

    @s.resource("gc://standards/rules/{exercise}")
    def rules(exercise: str) -> str:
        fake.reads.append(f"rules:{exercise}")
        return json.dumps({"exercise": exercise, "rules": [{"id": "elbow_drift"}]})

    @s.resource("gc://standards/questions/{exercise}")
    def questions(exercise: str) -> str:
        fake.reads.append(f"questions:{exercise}")
        return json.dumps({"exercise": exercise, "questions": QUESTIONS})

    @s.tool(annotations={"readOnlyHint": False})
    def vision_analyze_set(
        user_id: str, exercise: str, video_ref: str, session_id: str | None = None
    ) -> dict:
        return fake.session

    @s.tool(annotations={"readOnlyHint": True})
    def session_get_session(session_id: str) -> dict:
        return fake.session

    @s.tool(annotations={"readOnlyHint": True})
    async def judge_ask_rep(
        session_id: str, exercise: str, rep: int, keyframe_ids: list[str]
    ) -> list[dict]:
        fake.inflight += 1
        fake.max_inflight = max(fake.max_inflight, fake.inflight)
        try:
            await asyncio.sleep(fake.judge_delay)
            if rep in fake.judge_fail:
                raise ToolError("model down")
            return [
                {"rep": rep, "question_id": "q_visible", "keyframe_ids": keyframe_ids},
                {"rep": rep, "question_id": "q_elbow", "keyframe_ids": keyframe_ids},
                {"rep": rep, "question_id": "q_new", "keyframe_ids": keyframe_ids},
            ]
        finally:
            fake.inflight -= 1

    @s.tool(annotations={"readOnlyHint": False})
    def session_save_report(user_id: str, session_id: str, report: dict) -> dict:
        return report

    return s


class RecordingCaller(McpCaller):
    """記下站送出的工具名稱與參數（McpCaller 的事件不放參數值，這裡另外記）。"""

    def __init__(self, client: Client, *, job_id: str) -> None:
        super().__init__(client, job_id=job_id)
        self.sent: list[tuple[str, dict]] = []

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None, **kw: Any):
        self.sent.append((name, dict(arguments or {})))
        return await super().call_tool(name, arguments, **kw)


@dataclass
class Run:
    ctx: JobContext
    records: list[StageRecord]
    sent: list[tuple[str, dict]]

    def record(self, name: str) -> StageRecord:
        return next(r for r in self.records if r.name == name)

    def events(self, step_id: str, phase: str) -> list[dict]:
        return [
            e for e in self.ctx.events.events if e["step_id"] == step_id and e["phase"] == phase
        ]

    def tools(self, name: str) -> list[dict]:
        return [args for tool, args in self.sent if tool == name]


@pytest.fixture
def fake() -> Fake:
    return Fake()


@pytest.fixture
def run(tmp_path, fake, monkeypatch):
    """跑指定的站檔（從 agents/stations 複製到暫存資料夾）；mode 同時設 GC_ORCH_MODE（judge 照它）。"""

    def _run(*names: str, mode: str = "sequential", ctx: dict | None = None) -> Run:
        monkeypatch.setenv("GC_ORCH_MODE", mode)
        d = tmp_path / f"stations_{len(list(tmp_path.glob('stations_*')))}"
        d.mkdir()
        for name in names:
            shutil.copy(STATIONS_DIR / name, d / name)

        async def main() -> Run:
            async with Client(make_server(fake)) as client:
                mcp = RecordingCaller(client, job_id=JOB["job_id"])
                job_ctx = JobContext(**{**JOB, **(ctx or {})}, mcp=mcp)
                records = await run_stations(job_ctx, stations_dir=d, mode=mode)
                return Run(job_ctx, records, mcp.sent)

        return asyncio.run(main())

    return _run


# ── 全部的站 ────────────────────────────────────────────────────────────────────────────


def test_d1f_stations_are_in_the_default_folder():
    assert set(D1F_STATIONS) <= set(ALL_STATIONS)


def test_d1f_stations_run_and_only_use_documented_data_keys(run):
    r = run(*D1F_STATIONS)
    assert job_state(r.records) == "done", [(x.name, x.status, x.error) for x in r.records]
    assert [x.name for x in r.records] == [
        "profile",
        "standards",
        "vision",
        "judge",
        "report_fallback",
        "persist",
    ]
    assert set(r.ctx.data) <= set(DATA_KEYS)
    assert {"profile", "policy", "rules", "questions", "session", "judge_results"} <= set(
        r.ctx.data
    )
    assert r.ctx.report["meta"]["source"] == "fixture"


def test_stations_only_call_names_on_the_naming_table(run):
    r = run(*D1F_STATIONS)
    called = {(c.kind, c.name) for rec in r.records for c in rec.tool_calls}
    table = {e.mounted for e in contracts.load_naming_table() if not e.deferred}
    assert called, "stations made no MCP calls"
    assert {name for _, name in called} <= table
    assert {kind for kind, _ in called} == {"tool", "resource"}


# ── 10 背景與標準 ───────────────────────────────────────────────────────────────────────


def test_profile_reads_profile_and_policy(run):
    r = run("10_profile.py")
    assert r.sent == [
        ("profile_get", {"user_id": "demo_novice"}),
        ("profile_get_policy", {"user_id": "demo_novice", "exercise": "bicep_curl"}),
    ]
    assert r.ctx.data["profile"]["level"] == "beginner"
    assert r.ctx.data["policy"]["max_fixes"] == 3
    assert r.record("profile").required is False


def test_profile_skipped_without_user(run):
    r = run("10_profile.py", ctx={"user_id": None})
    assert r.record("profile").status == "skipped"
    assert r.sent == []


def test_standards_reads_rules_and_questions_resources(run, fake):
    r = run("10_standards.py")
    assert fake.reads == ["rules:bicep_curl", "questions:bicep_curl"]
    assert r.ctx.data["rules"]["rules"] == [{"id": "elbow_drift"}]
    assert r.ctx.data["questions"]["questions"] == QUESTIONS
    calls = [(c.kind, c.name) for c in r.record("standards").tool_calls]
    # 紀錄與事件裡是模板名，不帶動作 id 的值
    assert calls == [
        ("resource", "gc://standards/rules/{exercise}"),
        ("resource", "gc://standards/questions/{exercise}"),
    ]


@pytest.mark.parametrize("exercise", ["../etc", "Bicep", "", None])
def test_standards_rejects_exercise_that_cannot_go_in_a_uri(run, fake, exercise):
    r = run("10_standards.py", ctx={"exercise": exercise})
    assert r.record("standards").status == "failed"
    assert r.record("standards").error_code == "bad_exercise"
    assert fake.reads == []


# ── 30 骨架與計次 ───────────────────────────────────────────────────────────────────────


def test_vision_sends_video_exercise_user_session_id_and_no_level(run):
    r = run("30_vision.py")
    assert r.sent == [
        (
            "vision_analyze_set",
            {
                "video_ref": JOB["video_ref"],
                "exercise": "bicep_curl",
                "user_id": "demo_novice",
                "session_id": JOB["session_id"],  # 這個工作的代號（ROY-650 合約的選填參數）
            },
        )
    ]
    assert r.ctx.data["session"]["session_id"] == SESSION["session_id"]


def test_vision_omits_session_id_when_the_job_has_none(run):
    r = run("30_vision.py", ctx={"session_id": None})
    assert "session_id" not in r.tools("vision_analyze_set")[0]


def test_vision_shows_pose_and_count_with_ms_from_session_perf(run):
    r = run("30_vision.py")
    perf = SESSION["perf"]
    pose = r.events("pose", "end")
    count = r.events("count", "end")
    assert len(pose) == 1 and len(count) == 1
    assert round(perf["pose_ms_total"]) <= pose[0]["ms"] <= perf["pose_ms_total"] + 50
    assert round(perf["count_ms_total"]) <= count[0]["ms"] <= perf["count_ms_total"] + 50
    # MCP 呼叫歸在「骨架」這個顯示步驟
    assert [e["name"] for e in r.events("pose", "mcp_call")] == ["vision_analyze_set"]
    assert [s["step_id"] for s in r.record("vision").substeps] == ["pose", "count"]


def test_vision_without_perf_uses_elapsed_time(run, fake):
    del fake.session["perf"]
    r = run("30_vision.py")
    assert r.events("pose", "end")[0]["ms"] < 5000


def test_vision_fails_when_session_has_no_reps(run, fake):
    del fake.session["reps"]
    r = run("30_vision.py")
    assert r.record("vision").status == "failed"
    assert r.record("vision").error_code == "bad_session"
    assert "session" not in r.ctx.data


def test_start_from_session_skips_vision_and_judge_fetches_the_session(run):
    r = run("30_vision.py", "40_judge.py", ctx={"options": {"start_from_session": "s_live"}})
    assert r.record("vision").status == "skipped"
    assert r.tools("vision_analyze_set") == []
    assert r.tools("session_get_session") == [{"session_id": "s_live"}]
    assert sorted(r.ctx.data["judge_results"]) == COUNTED


# ── 40 決策模型 ─────────────────────────────────────────────────────────────────────────


def test_judge_asks_each_counted_rep_with_its_keyframes(run):
    r = run("30_vision.py", "40_judge.py")
    asked = r.tools("judge_ask_rep")
    assert [a["rep"] for a in asked] == COUNTED
    for a in asked:
        expected = [k["id"] for k in SESSION["keyframes"] if k["rep"] == a["rep"]]
        assert a["keyframe_ids"] == expected
        assert a["session_id"] == SESSION["session_id"]
        assert a["exercise"] == "bicep_curl"
    assert list(r.ctx.data["judge_results"]) == COUNTED
    # 沒跑 10_standards（沒有題庫）：不補 maps_to_rule，原樣放
    assert [j["question_id"] for j in r.ctx.data["judge_results"][2]] == [
        "q_visible",
        "q_elbow",
        "q_new",
    ]
    assert r.ctx.data["judge_results"][2][1] == {
        "rep": 2,
        "question_id": "q_elbow",
        "keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top"],
    }


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_judge_progress_counts_up_after_each_rep(run, fake, mode):
    fake.judge_delay = 0.01
    r = run("30_vision.py", "40_judge.py", mode=mode)
    progress = [e["progress"] for e in r.events("judge", "progress")]
    n = len(COUNTED)
    assert progress == [{"current": i, "total": n} for i in range(1, n + 1)]


def test_judge_parallel_asks_reps_at_the_same_time(run, fake):
    fake.judge_delay = 0.05
    run("30_vision.py", "40_judge.py", mode="parallel")
    assert fake.max_inflight == len(COUNTED)


def test_judge_sequential_asks_one_rep_at_a_time(run, fake):
    fake.judge_delay = 0.01
    run("30_vision.py", "40_judge.py", mode="sequential")
    assert fake.max_inflight == 1


def test_judge_copies_maps_to_rule_from_the_question_bank(run):
    r = run("10_standards.py", "30_vision.py", "40_judge.py")
    for rep in COUNTED:
        by_q = {j["question_id"]: j for j in r.ctx.data["judge_results"][rep]}
        assert by_q["q_elbow"]["maps_to_rule"] == "elbow_drift"
        assert by_q["q_visible"]["maps_to_rule"] is None  # 只有模型的題：照抄 null
        assert "maps_to_rule" not in by_q["q_new"]  # 題庫沒有的題不補（Coach 記 judge_unmapped）


def test_judge_keeps_maps_to_rule_the_tool_already_returned():
    from importlib import import_module

    judge = import_module("groundedcoach.agents.stations.40_judge")
    links = judge.rule_links({"questions": QUESTIONS})
    out = judge.with_rule_links([{"question_id": "q_elbow", "maps_to_rule": "x"}], links)
    assert out == [{"question_id": "q_elbow", "maps_to_rule": "x"}]
    assert judge.with_rule_links(None, links) is None


def test_judge_stops_at_max_reps(run, monkeypatch):
    monkeypatch.setenv("GC_JUDGE_MAX_REPS", "2")
    r = run("30_vision.py", "40_judge.py")
    assert [a["rep"] for a in r.tools("judge_ask_rep")] == COUNTED[:2]
    assert r.events("judge", "progress")[-1]["progress"] == {"current": 2, "total": 2}


@pytest.mark.parametrize("raw", ["0", "-3", "lots"])
def test_judge_rejects_bad_max_reps(run, monkeypatch, raw):
    monkeypatch.setenv("GC_JUDGE_MAX_REPS", raw)
    r = run("30_vision.py", "40_judge.py")
    assert r.record("judge").error_code == "bad_setting"
    assert r.tools("judge_ask_rep") == []


def test_judge_one_failed_rep_is_none_and_the_rest_go_on(run, fake):
    fake.judge_fail = {3}
    r = run("30_vision.py", "40_judge.py", mode="parallel")
    assert r.record("judge").status == "done"
    assert r.ctx.data["judge_results"][3] is None
    assert all(r.ctx.data["judge_results"][rep] for rep in COUNTED if rep != 3)
    failed = [e for e in r.events("judge", "mcp_call") if not e["ok"]]
    assert len(failed) == 1


def test_judge_fails_when_every_rep_fails_but_the_job_goes_on(run, fake):
    fake.judge_fail = set(COUNTED)
    r = run("30_vision.py", "40_judge.py", "65_report_fallback.py", "70_persist.py")
    assert r.record("judge").status == "failed"
    assert r.record("judge").error_code == "judge_failed"
    assert r.record("judge").required is False
    # 不是必要站：報告照樣產生、存檔，工作是 done（Coach 只用規則那一欄）
    assert [(x.name, x.status) for x in r.records][2:] == [
        ("report_fallback", "done"),
        ("persist", "done"),
    ]
    assert job_state(r.records) == "done"


def test_judge_with_no_counted_reps_asks_nothing(run, fake):
    for rep in fake.session["reps"]:
        rep["counted"] = False
    r = run("30_vision.py", "40_judge.py")
    assert r.record("judge").status == "done"
    assert r.tools("judge_ask_rep") == []
    assert r.ctx.data["judge_results"] == {}


# ── 65 報告保底、70 存檔 ────────────────────────────────────────────────────────────────


def test_report_fallback_fills_the_contract_example_marked_fixture(run):
    r = run("65_report_fallback.py")
    report = r.ctx.report
    assert contracts.validate("report", report) == []
    assert report["meta"]["source"] == "fixture"
    assert report["meta"]["verified_by"] is None
    assert report["meta"]["model"] is None  # 沒有語言模型寫，不能留範例檔的模型 id
    assert (report["session_id"], report["user_id"], report["exercise"]) == (
        "s_test",
        "demo_novice",
        "bicep_curl",
    )
    assert r.record("report_fallback").tool_calls == []


def test_report_fallback_skipped_when_report_already_written(run, tmp_path):
    d = tmp_path / "pre"
    d.mkdir()
    (d / "50_coach.py").write_text(
        "class S:\n"
        "    name = 'coach'\n    display_name = 'Coach'\n    required = True\n"
        "    async def run(self, ctx):\n        ctx.report['summary'] = 'from coach'\n"
        "station = S()\n",
        encoding="utf-8",
    )
    shutil.copy(STATIONS_DIR / "65_report_fallback.py", d / "65_report_fallback.py")

    async def main():
        ctx = JobContext(**JOB)
        return ctx, await run_stations(ctx, stations_dir=d, mode="sequential")

    ctx, records = asyncio.run(main())
    assert [(x.name, x.status) for x in records] == [
        ("coach", "done"),
        ("report_fallback", "skipped"),
    ]
    assert ctx.report == {"summary": "from coach"}


def test_persist_saves_the_report_through_mcp(run):
    r = run("65_report_fallback.py", "70_persist.py")
    saved = r.tools("session_save_report")
    assert len(saved) == 1
    assert saved[0]["user_id"] == "demo_novice"
    assert saved[0]["session_id"] == "s_test"
    assert saved[0]["report"] == r.ctx.report


def test_persist_without_a_report_fails(run):
    r = run("70_persist.py")
    assert r.record("persist").error_code == "no_report"
    assert r.tools("session_save_report") == []


def test_station_without_mcp_fails_clearly(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    shutil.copy(STATIONS_DIR / "70_persist.py", d / "70_persist.py")

    async def main():
        ctx = JobContext(**JOB)
        ctx.report["summary"] = "x"
        return await run_stations(ctx, stations_dir=d, mode="sequential")

    (record,) = asyncio.run(main())
    assert (record.status, record.error_code) == ("failed", "mcp_unavailable")


# ── API 的預設 runner ──────────────────────────────────────────────────────────────────


def test_api_runner_defaults_to_orchestrator(monkeypatch):
    monkeypatch.delenv("GC_API_RUNNER", raising=False)
    assert load_api_settings().runner == "orchestrator"
    monkeypatch.setenv("GC_API_RUNNER", "fixture")
    assert load_api_settings().runner == "fixture"
