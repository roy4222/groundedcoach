"""ROY-785：動作沒有題庫（沒有 questions.json）時，40 決策模型站標「跳過」，不呼叫模型、不算失敗。

改前：judge_ask_rep 遇到空題庫丟錯（judge/service.py 的 _select_questions），40 站每一下都失敗、標 failed。
這裡跑完整的工作：主 server 是真的 build_main()（記憶體內連線）、站是 agents/stations 底下全部的站，
從既有 session 開始（options.start_from_session，和即時模式結束一組時一樣，上傳檢查、骨架兩站跳過）。
session 是合約範例改成這個動作；決策模型用預設的假模型，Coach、Verifier 都用內建句，不連網。
即時模式的 session 平常由 40 站取進 ctx.data；40 跳過時改由 62 逐下檢查自己取，工作才不會失敗。
"""

from __future__ import annotations

import asyncio
import json
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest

from groundedcoach import contracts
from groundedcoach.agents import JobContext, StationError, job_state, run_stations
from groundedcoach.agents import runner as d1f_runner
from groundedcoach.config import EXERCISES_DIR, load_settings
from groundedcoach.llm.client import FakeClient
from groundedcoach.mcp.main import build_main

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼
SESSION = contracts.load_example("contracts/fixtures/session/bicep_curl.json")
COUNTED = [r["rep"] for r in SESSION["reps"] if r["counted"]]
USER = "demo-user"


class _Job:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GC_MCP_STUBS", raising=False)  # 沒設＝on：命名表上缺的由假站補
    monkeypatch.delenv("GC_MCP_SERVERS_DIR", raising=False)  # 套件自己的子 server
    monkeypatch.setenv("GC_MCP_STUB_DELAY_MS", "0")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    for name in ("GC_JUDGE_PROVIDER", "GC_JUDGE_FAKE_SCRIPT", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(name, raising=False)  # 決策模型用預設的假模型、動作資料夾用 repo 的
    monkeypatch.setenv("GC_COACH_LLM", "off")
    monkeypatch.setenv("GC_VERIFIER_REWRITE", "off")


def _write_session(runs: Path, exercise: str) -> str:
    """合約的 session 範例改成這個動作，放進 runs/sessions；每張關鍵幀放一個假 JPEG。"""
    session = json.loads(json.dumps(SESSION))
    session["exercise"] = exercise
    session["session_id"] = sid = f"s_{exercise}"
    session["user_id"] = USER
    for row in session["reps"]:  # 範例的旗標是彎舉的規則；換動作時只留和規則無關的
        row["flags"] = [f for f in row.get("flags") or [] if f == "outside_set"]
    for k in session["keyframes"]:
        k["ref"] = k["ref"].replace(SESSION["session_id"], sid)
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(JPEG)
    (runs / "sessions").mkdir(parents=True, exist_ok=True)
    (runs / "sessions" / f"{sid}.json").write_text(json.dumps(session), "utf-8")
    return sid


def run_job(tmp_path: Path, exercise: str, **options):
    """完整的工作（預設站資料夾全部的站），從剛寫好的 session 開始。回 (ctx, 每站紀錄)。"""
    sid = _write_session(tmp_path / "runs", exercise)
    main = build_main()  # 照這個測試的環境變數建（runs 資料夾、假模型）
    job_id = f"job_{exercise}"

    async def go():
        async with d1f_runner.open_mcp(_Job(job_id), main=main) as mcp:
            ctx = JobContext(
                job_id=job_id,
                user_id=USER,
                session_id=sid,
                exercise=exercise,
                options={"start_from_session": sid, **options},
                mcp=mcp,
            )
            return ctx, await run_stations(ctx, mode="sequential")

    return asyncio.run(go())


def _record(records, name: str):
    return next(r for r in records if r.name == name)


@pytest.mark.parametrize(
    ("questions", "skip"),
    [
        ({"exercise": "squat", "questions_version": None, "questions": []}, True),
        ({"questions": [{"question_id": "q", "maps_to_rule": None}]}, False),
        (None, False),  # 10 站沒讀到題庫：照舊問
        ({}, False),
        ({"questions": None}, False),
        ("not json", False),
    ],
)
def test_skip_only_when_the_bank_was_read_and_is_empty(questions, skip):
    judge = import_module("groundedcoach.agents.stations.40_judge")
    assert judge.station.skip_if(SimpleNamespace(data={"questions": questions})) is skip
    assert judge.station.skip_if(SimpleNamespace(data={})) is False


def test_squat_has_no_question_bank():
    """前提：徒手深蹲（期中的 squat 外掛）沒有 questions.json。"""
    assert (EXERCISES_DIR / "squat" / "rules.json").is_file()
    assert not (EXERCISES_DIR / "squat" / "questions.json").exists()


def test_no_question_bank_skips_the_judge_station(tmp_path):
    ctx, records = run_job(tmp_path, "squat")
    judge = _record(records, "judge")
    assert ctx.data["questions"]["questions"] == []  # 10 站照樣讀到（空的）題庫
    assert (judge.status, judge.error_code, judge.error) == ("skipped", None, None)
    assert judge.tool_calls == []  # 沒有呼叫 judge_ask_rep
    assert "judge_results" not in ctx.data
    # 跳過只發一則 end（skipped），沒有 start、progress
    ends = [e for e in ctx.events.events if e["step_id"] == "judge"]
    assert [(e["phase"], e["state"]) for e in ends] == [("end", "skipped")]
    # 即時模式的 session 平常由 40 取進 ctx.data；40 跳過時 62 逐下檢查自己經 MCP 取（不然工作會失敗）
    checks = _record(records, "rep_checks")
    assert checks.status == "done", (checks.error_code, checks.error)
    assert [(c.name, c.ok) for c in checks.tool_calls] == [("session_get_session", True)]
    assert ctx.data["session"]["session_id"] == "s_squat"
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]
    assert ctx.report["reps"]  # Coach 照「沒有決策模型結果」寫報告，62 填了逐下檢查


def test_system1_compare_fetches_the_session_when_no_station_did(tmp_path, monkeypatch):
    """即時模式＋沒有題庫（40 跳過）＋Coach 沒寫出報告（62 跳過、65 補範例）：一路上沒有站把 session 放進 ctx.data。
    compare 開時 80 System 1 對照改前 no_session 失敗（ROY-785 PR5a 的重現）；改後照 62 的做法自己經唯讀 MCP 取那一組。
    """
    coach = import_module("groundedcoach.agents.stations.50_coach").station

    async def no_report(ctx):
        raise StationError("coach_failed", "coach could not write the report")

    monkeypatch.setattr(coach, "run", no_report)
    system1 = import_module("groundedcoach.agents.stations.80_system1_compare").station
    client = FakeClient("Nice squats.", settings=load_settings())
    monkeypatch.setattr(system1, "client_factory", lambda: client)

    ctx, records = run_job(tmp_path, "squat", compare=True)
    status = {r.name: r.status for r in records}
    assert (status["judge"], status["coach"], status["rep_checks"]) == (
        "skipped",
        "failed",
        "skipped",
    )
    assert status["report_fallback"] == "done"
    s1 = _record(records, "system1_compare")
    assert s1.status == "done", (s1.error_code, s1.error)
    assert [c.name for c in s1.tool_calls] == ["session_get_session", "session_save_report"]
    assert ctx.data["session"]["session_id"] == "s_squat"
    assert ctx.report["system1"]["text"] == "Nice squats." and len(client.calls) == 1
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]


def test_exercise_with_a_question_bank_still_asks_the_judge(tmp_path):
    ctx, records = run_job(tmp_path, "bicep_curl")
    judge = _record(records, "judge")
    assert judge.status == "done", (judge.error_code, judge.error)
    asked = [c for c in judge.tool_calls if c.name == "judge_ask_rep"]
    assert len(asked) == len(COUNTED) and all(c.ok for c in asked)
    assert sorted(ctx.data["judge_results"]) == COUNTED
    assert all(ctx.data["judge_results"][rep] for rep in COUNTED)
    # session 已由 40 放進 ctx.data，62 照舊不呼叫 MCP
    assert _record(records, "rep_checks").tool_calls == []
    assert job_state(records) == "done", [(r.name, r.status, r.error) for r in records]
