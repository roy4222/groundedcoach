"""ROY-647 D5a3：站 45_rest（休息建議）接進流程。

流程用真的主 MCP server（build_main，in-memory 連線）跑：profile、session 兩個子 server 用替身
（ROY-675 合併前），替身和 ROY-675 一樣在建 server 時呼叫加掛點 register(server)。
10_policy、50_report 是替身站：分別代表 D1f 的「取背景」站與 D6a 的 Coach（報告第四段的
rest_sec／rest_basis 怎麼從 rest_advice 帶過去）。45_rest 是正式的站檔，原樣複製進暫存資料夾。

驗收對照：11 job 多一步 rest（45 段，在 Coach 之前）、ctx.data 有 rest_advice；
12 這一站失敗不影響報告（job 仍是 done，第四段秒數 null 並有原因）。
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from fastmcp import Client

from groundedcoach.agents import JobContext, McpCaller, run_stations
from groundedcoach.agents.orchestrator import DEFAULT_STATIONS_DIR, job_state, load_stations
from groundedcoach.mcp.main import build_main
from groundedcoach.mcp.settings import McpSettings
from groundedcoach.store import rest

PERSONA = Path(__file__).resolve().parents[1] / "fixtures" / "persona"
REST_STATION = DEFAULT_STATIONS_DIR / "45_rest.py"

STAND_IN_SERVER = """\
from fastmcp import FastMCP

from groundedcoach.store.{module} import register

NAMESPACE = "{namespace}"
server = FastMCP(NAMESPACE)
register(server)
"""

POLICY_STATION = """\
res = await ctx.mcp_readonly.call_tool(
    "profile_get_policy", {"user_id": ctx.user_id, "exercise": ctx.exercise}
)
ctx.data["policy"] = res.structured_content
"""

REPORT_STATION = """\
advice = ctx.data.get("rest_advice")
if advice is not None:
    rest_sec, rest_basis = advice["seconds"], advice["reason"][ctx.lang]
else:
    rec = next((r for r in ctx.stages if r.name == "rest"), None)
    why = f"{rec.error_code}: {rec.error}" if rec is not None and rec.error_code else "not run"
    rest_sec, rest_basis = None, "no rest advice (" + why + ")"
ctx.report = {"sections": {"next_set": {"rest_sec": rest_sec, "rest_basis": rest_basis}}}
"""


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write_station, stations_dir: Path):
    data, runs = tmp_path / "data", tmp_path / "runs"
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_MCP_STUBS", "off")
    for user_id in ("demo_novice", "demo_advanced"):
        profile = (PERSONA / "user_profile" / f"{user_id}.json").read_text(encoding="utf-8")
        (data / "users" / user_id).mkdir(parents=True)
        (data / "users" / user_id / "profile.json").write_text(profile, encoding="utf-8")
    session = {
        "session_id": "s-curl",
        "exercise": "bicep_curl",
        "user_id": "demo_novice",
        "set_metrics": {"velocity_loss_pct": 24.0},
    }
    (runs / "sessions").mkdir(parents=True)
    (runs / "sessions" / "s-curl.json").write_text(json.dumps(session), encoding="utf-8")

    servers = tmp_path / "servers"
    servers.mkdir()
    for namespace, module in (("profile", "policy"), ("session", "rest")):
        (servers / f"{namespace}.py").write_text(
            STAND_IN_SERVER.format(module=module, namespace=namespace), encoding="utf-8"
        )
    shutil.copy(REST_STATION, stations_dir / REST_STATION.name)
    write_station("10_policy.py", POLICY_STATION)
    write_station("50_report.py", REPORT_STATION)
    return {"servers": servers, "stations": stations_dir}


def run_job(env, *, user_id: str, session_id: str | None = "s-curl", mode: str = "parallel"):
    main = build_main(servers_dir=env["servers"], settings=McpSettings(servers_dir=env["servers"]))

    async def go():
        async with Client(main) as client:
            ctx = JobContext(
                job_id="job-rest-1",
                user_id=user_id,
                session_id=session_id,
                exercise="bicep_curl",
                mcp=McpCaller(client, job_id="job-rest-1"),
            )
            events: list[dict] = []
            records = await run_stations(
                ctx, stations_dir=env["stations"], mode=mode, on_event=events.append
            )
            return ctx, records, events

    return asyncio.run(go())


def test_rest_station_is_in_the_default_stations_dir() -> None:
    found = {s.name: s for s in load_stations()}
    assert found["rest"].stage == 45
    assert found["rest"].path == REST_STATION
    assert found["rest"].station.required is False
    assert found["rest"].station.display_name == "Rest advice"


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_rest_advice_is_ready_before_the_coach(env, mode: str) -> None:
    ctx, records, events = run_job(env, user_id="demo_novice", mode=mode)
    assert [(r.stage, r.name, r.status) for r in records] == [
        (10, "policy", "done"),
        (45, "rest", "done"),
        (50, "report", "done"),
    ]
    assert job_state(records) == "done"
    advice = ctx.data["rest_advice"]
    assert tuple(advice) == rest.REST_ADVICE_FIELDS
    assert advice["session_id"] == "s-curl"
    assert advice["basis"]["velocity_loss_pct"] == 24.0
    # (75 + 15) × 新手 1.2 = 108 → 110
    assert advice["seconds"] == 110
    assert ctx.report["sections"]["next_set"]["rest_sec"] == 110
    rest_rec = records[1]
    assert [(c.kind, c.name, c.ok) for c in rest_rec.tool_calls] == [
        ("tool", "session_rest_advice", True)
    ]
    rest_events = [e for e in events if e["step_id"] == "rest"]
    assert [e["phase"] for e in rest_events] == ["start", "mcp_call", "end"]


def test_novice_and_advanced_runs_differ_in_policy_and_rest(env) -> None:
    novice, _, _ = run_job(env, user_id="demo_novice")
    advanced, _, _ = run_job(env, user_id="demo_advanced")
    assert novice.data["policy"]["max_to_fix"] == 2 and advanced.data["policy"]["max_to_fix"] == 3
    assert novice.data["policy"] != advanced.data["policy"]
    assert novice.data["rest_advice"]["seconds"] > advanced.data["rest_advice"]["seconds"]


def test_rest_failure_does_not_stop_the_report(env, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("rest table exploded")

    monkeypatch.setattr(rest, "rest_advice_for_session", boom)
    ctx, records, _ = run_job(env, user_id="demo_novice")
    status = {r.name: r.status for r in records}
    assert status == {"policy": "done", "rest": "failed", "report": "done"}
    assert job_state(records) == "done"
    assert "rest_advice" not in ctx.data
    next_set = ctx.report["sections"]["next_set"]
    assert next_set["rest_sec"] is None
    assert next_set["rest_basis"].startswith("no rest advice (tool_error")


def test_missing_session_fails_only_this_station(env) -> None:
    ctx, records, _ = run_job(env, user_id="demo_novice", session_id=None)
    rest_rec = next(r for r in records if r.name == "rest")
    assert (rest_rec.status, rest_rec.error_code) == ("failed", "missing_input")
    assert job_state(records) == "done"
    assert ctx.report["sections"]["next_set"]["rest_sec"] is None
    assert "missing_input" in ctx.report["sections"]["next_set"]["rest_basis"]


def test_session_id_can_come_from_the_session_data_key(env, write_station) -> None:
    # 骨架站（D1f）只把 session 放進 ctx.data["session"]、沒設 ctx.session_id 的情況
    write_station("30_vision.py", 'ctx.data["session"] = {"session_id": "s-curl"}')
    ctx, records, _ = run_job(env, user_id="demo_novice", session_id=None)
    assert next(r for r in records if r.name == "rest").status == "done"
    assert ctx.data["rest_advice"]["session_id"] == "s-curl"
