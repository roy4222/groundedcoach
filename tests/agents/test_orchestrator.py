"""D1d 流程總管（ROY-669 驗收 1–9）。MCP 一律經 fastmcp.Client 連 conftest 的假 server。"""

from __future__ import annotations

import ast
import asyncio
import json
import shutil
from collections.abc import Iterable
from pathlib import Path

import pytest
from fastmcp import Client

from groundedcoach.agents import (
    EVENT_KEYS,
    JobContext,
    McpCaller,
    ReadOnlyMcpCaller,
    ReadOnlyToolError,
    StageRecord,
    StationError,
    StationLoadError,
    job_state,
    load_orch_settings,
    load_stations,
)
from groundedcoach.errors import GCError

AGENTS_DIR = Path(__file__).resolve().parents[2] / "src" / "groundedcoach" / "agents"
SRC_DIR = AGENTS_DIR.parents[1]

CALL_SLOW = 'await ctx.mcp.call_tool("slow_read", {{"tag": "{tag}"}})'


def _three_stations(write_station) -> None:
    write_station("10_alpha.py", CALL_SLOW.format(tag="alpha"))
    write_station("10_beta.py", CALL_SLOW.format(tag="beta"))
    write_station("30_gamma.py", CALL_SLOW.format(tag="gamma"))


def _by_step(events: list[dict], step_id: str, phase: str | None = None) -> list[dict]:
    return [e for e in events if e["step_id"] == step_id and (phase is None or e["phase"] == phase)]


# ── 驗收 1：sequential ≥ 0.6 秒；parallel < 0.5 秒；段號 30 一定在 10 之後 ──────────────


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_timing_sequential_vs_parallel(mode, write_station, run_job, probe):
    _three_stations(write_station)
    run = run_job(mode=mode)

    print(f"[timing] mode={mode} total_ms={run.elapsed_ms:.1f} max_inflight={probe.max_inflight}")
    assert [r.status for r in run.records] == ["done", "done", "done"]
    assert probe.calls["slow_read"] == 3
    if mode == "sequential":
        assert run.elapsed_ms >= 600
        assert probe.max_inflight == 1
    else:
        assert run.elapsed_ms < 500
        # server 端同時有 2 個呼叫在跑：兩個段號 10 的呼叫真的同時發出，不是事後算的
        assert probe.max_inflight == 2

    # 段號 30 在 server 端開始的時間，晚於兩個段號 10 都結束
    assert probe.spans["gamma"][0] >= max(probe.spans["alpha"][1], probe.spans["beta"][1])
    # 事件順序也一樣：gamma 的 start 在 alpha、beta 的 end 之後
    gamma_start = _by_step(run.events, "gamma", "start")[0]["seq"]
    for early in ("alpha", "beta"):
        assert _by_step(run.events, early, "end")[0]["seq"] < gamma_start


def test_mode_defaults_to_env(monkeypatch, write_station, run_job, probe):
    monkeypatch.delenv("GC_ORCH_MODE", raising=False)
    assert load_orch_settings().mode == "parallel"
    monkeypatch.setenv("GC_ORCH_MODE", "sequential")
    _three_stations(write_station)
    run = run_job(mode=None)
    assert probe.max_inflight == 1
    assert run.elapsed_ms >= 600


def test_explicit_mode_ignores_a_bad_env_mode(monkeypatch, write_station, run_job, probe):
    """審查 r1 P2：有傳 mode= 時不讀 GC_ORCH_MODE，環境變數是壞值也照跑。"""
    monkeypatch.setenv("GC_ORCH_MODE", "fastest")
    _three_stations(write_station)
    run = run_job(mode="sequential")
    assert [r.status for r in run.records] == ["done", "done", "done"]
    assert probe.max_inflight == 1


def test_orchestrator_errors_are_gc_errors(monkeypatch, stations_dir):
    monkeypatch.setenv("GC_ORCH_MODE", "fastest")
    with pytest.raises(GCError):
        load_orch_settings()
    (stations_dir / "10_broken.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(GCError):
        load_stations(stations_dir)
    assert issubclass(StationError, GCError)


def test_bad_mode_is_rejected(monkeypatch):
    monkeypatch.setenv("GC_ORCH_MODE", "fastest")
    with pytest.raises(ValueError, match="GC_ORCH_MODE"):
        load_orch_settings()
    monkeypatch.setenv("GC_ORCH_MODE", "parallel")
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "0")
    with pytest.raises(ValueError, match="GC_ORCH_STATION_TIMEOUT"):
        load_orch_settings()


# ── 驗收 2：StageRecord 有 name、stage、status、ms、tool_calls（kind、name、ms、ok） ──────


def test_stage_record_fields(write_station, run_job):
    _three_stations(write_station)
    run = run_job(mode="parallel")

    assert [(r.name, r.stage) for r in run.records] == [("alpha", 10), ("beta", 10), ("gamma", 30)]
    for r in run.records:
        d = r.to_dict()
        assert {"name", "stage", "status", "ms", "tool_calls"} <= d.keys()
        assert d["status"] == "done"
        assert isinstance(d["ms"], int) and d["ms"] >= 200
        assert d["error"] is None and d["error_code"] is None
        assert d["started_at"].endswith("Z")
        assert len(d["tool_calls"]) == 1
        call = d["tool_calls"][0]
        assert set(call) == {"kind", "name", "ms", "ok", "stub"}
        assert call["stub"] is False  # 回應沒標 stub＝真的
        assert call["kind"] == "tool" and call["name"] == "slow_read" and call["ok"] is True
        assert isinstance(call["ms"], int) and call["ms"] >= 200
    assert run.ctx.stages == run.records
    assert job_state(run.records) == "done"
    print("[stage_record]", json.dumps(run.records[0].to_dict(), ensure_ascii=False))


# ── 驗收 3：每站 start、end 各一則；每次 MCP 呼叫一則；seq 連續；progress ─────────────────


def test_events_cover_every_step_and_call(write_station, run_job, probe):
    secret = "ARG-VALUE-MUST-NOT-LEAK-7f3a"
    write_station(
        "10_fetch.py",
        f"""
        await ctx.mcp.call_tool("slow_read", {{"tag": "{secret}"}})
        ctx.progress(2, 6)
        await ctx.mcp.read_resource("rules://bicep_curl")
        """,
    )
    write_station(
        "30_coach.py",
        """
        await ctx.mcp_readonly.get_prompt("coach_prompt", {"lang": "zh"})
        await ctx.mcp_readonly.call_tool("slow_read", {"tag": "coach"})
        """,
    )
    run = run_job(mode="parallel", job_id="job-events-1")
    ev = run.events

    assert [e["seq"] for e in ev] == list(range(1, len(ev) + 1))
    assert ev == run.ctx.events.events  # listener 收到的和 ctx.events 存的一樣
    for e in ev:
        assert tuple(e) == EVENT_KEYS
        assert e["job_id"] == "job-events-1"

    for step, display in (("fetch", "Fetch"), ("coach", "Coach")):
        starts = _by_step(ev, step, "start")
        ends = _by_step(ev, step, "end")
        assert len(starts) == 1 and len(ends) == 1
        assert starts[0]["state"] == "running" and starts[0]["ms"] is None
        assert ends[0]["state"] == "done" and isinstance(ends[0]["ms"], int)
        assert starts[0]["step_name"] == ends[0]["step_name"] == display
        assert starts[0]["seq"] < ends[0]["seq"]

    calls = [e for e in ev if e["phase"] == "mcp_call"]
    n_calls = sum(len(r.tool_calls) for r in run.records)
    assert len(calls) == n_calls == 4
    assert [(c["step_id"], c["kind"], c["name"], c["ok"]) for c in calls] == [
        ("fetch", "tool", "slow_read", True),
        ("fetch", "resource", "rules://{exercise}", True),  # 掛載後的模板，不放 bicep_curl
        ("coach", "prompt", "coach_prompt", True),
        ("coach", "tool", "slow_read", True),
    ]
    assert all(isinstance(c["ms"], int) and c["state"] == "done" for c in calls)

    progress = [e for e in ev if e["phase"] == "progress"]
    assert len(progress) == 1
    assert progress[0]["step_id"] == "fetch"
    assert progress[0]["progress"] == {"current": 2, "total": 6}
    assert progress[0]["state"] == "running" and progress[0]["ms"] is None
    assert run.records[0].progress == {"current": 2, "total": 6}

    # 參數值有送到 server，但不進事件與紀錄
    assert {"tag": secret} in probe.received_args
    assert secret not in json.dumps(ev) and secret not in json.dumps(
        [r.to_dict() for r in run.records]
    )
    # 每次呼叫都把 job_id 帶到 server（request meta）
    assert probe.job_ids == ["job-events-1", "job-events-1"]
    print("[events]", json.dumps(ev[:4], ensure_ascii=False))


def test_mcp_progress_notifications_become_progress_events(write_station, run_job):
    write_station("30_skeleton.py", 'await ctx.mcp.call_tool("long_job", {})')
    run = run_job(mode="parallel")
    progress = [e["progress"] for e in run.events if e["phase"] == "progress"]
    assert progress == [
        {"current": 1, "total": 3},
        {"current": 2, "total": 3},
        {"current": 3, "total": 3},
    ]


def test_fractional_mcp_progress_becomes_percent(write_station, run_job):
    """合約的 progress 是非負整數、current ≤ total：小數進度換成百分比，超過的夾到 total。"""
    write_station("30_skeleton.py", 'await ctx.mcp.call_tool("frac_job", {})')
    run = run_job(mode="parallel")
    assert run.records[0].status == "done"
    progress = [e["progress"] for e in run.events if e["phase"] == "progress"]
    assert progress == [
        {"current": 25, "total": 100},
        {"current": 50, "total": 100},
        {"current": 100, "total": 100},
    ]


def test_substep_emits_its_own_start_and_end(write_station, run_job):
    write_station(
        "30_skeleton.py",
        """
        with ctx.substep("pose", "Pose"):
            await ctx.mcp.call_tool("slow_read", {"tag": "pose"})
        async with ctx.substep("count", "Count reps"):
            ctx.progress(3, 6)
        """,
    )
    run = run_job(mode="parallel")
    seq = [(e["step_id"], e["phase"]) for e in run.events]
    assert seq == [
        ("skeleton", "start"),
        ("pose", "start"),
        ("pose", "mcp_call"),
        ("pose", "end"),
        ("count", "start"),
        ("count", "progress"),
        ("count", "end"),
        ("skeleton", "end"),
    ]
    rec = run.records[0]
    assert [(s["step_id"], s["status"]) for s in rec.substeps] == [
        ("pose", "done"),
        ("count", "done"),
    ]
    assert len(rec.tool_calls) == 1


def test_parallel_stations_keep_their_own_attribution(write_station, run_job):
    write_station(
        "10_left.py", 'ctx.progress(1, 2)\nawait ctx.mcp.call_tool("slow_read", {"tag": "l"})'
    )
    write_station(
        "10_right.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "r"})\nctx.progress(2, 2)'
    )
    run = run_job(mode="parallel")
    for e in run.events:
        if e["phase"] in ("mcp_call", "progress"):
            assert e["step_id"] in ("left", "right")
    left, right = run.records
    assert left.progress == {"current": 1, "total": 2}
    assert right.progress == {"current": 2, "total": 2}
    assert len(left.tool_calls) == len(right.tool_calls) == 1


# ── 驗收 4：加一站只加檔 ──────────────────────────────────────────────────────────


def test_adding_a_station_is_just_adding_a_file(write_station, run_job, stations_dir):
    _three_stations(write_station)
    before = run_job(mode="parallel")
    assert [r.stage for r in before.records] == [10, 10, 30]

    (stations_dir / "99_dummy.py").write_text(
        "from groundedcoach.agents import Station\n\n\n"
        "class Dummy(Station):\n"
        "    name = 'dummy'\n"
        "    display_name = 'Dummy'\n"
        "    required = False\n\n"
        "    async def run(self, ctx):\n"
        "        ctx.data['dummy'] = True\n\n\n"
        "station = Dummy()\n",
        encoding="utf-8",
    )
    after = run_job(mode="parallel")
    assert [r.stage for r in after.records] == [10, 10, 30, 99]
    assert after.records[-1].name == "dummy" and after.records[-1].status == "done"
    assert after.ctx.data["dummy"] is True


def test_non_station_files_are_ignored(stations_dir, write_station):
    write_station("10_alpha.py", "pass")
    (stations_dir / "_helpers.py").write_text("x = 1\n", encoding="utf-8")
    (stations_dir / "__init__.py").write_text("", encoding="utf-8")
    assert [s.name for s in load_stations(stations_dir)] == ["alpha"]


def test_default_stations_dir_loads():
    # D1d 不放真的站；各票加進預設資料夾的站（例：90_retention）都要載得起來、照段號排好
    loaded = load_stations()
    assert [(s.stage, s.path.name) for s in loaded] == sorted(
        (s.stage, s.path.name) for s in loaded
    )
    assert (60, "verify") in [(s.stage, s.name) for s in loaded]  # D6b3 的 Verifier 站


@pytest.mark.parametrize(
    ("source", "match"),
    [
        ("x = 1\n", "沒有 station"),
        (
            "class S:\n    name = 'bad'\n    display_name = 'Bad'\n    required = True\n"
            "    def run(self, ctx):\n        pass\n\nstation = S()\n",
            "async def run",
        ),
        (
            "class S:\n    name = 'Bad Name'\n    display_name = 'Bad'\n    required = True\n"
            "    async def run(self, ctx):\n        pass\n\nstation = S()\n",
            "station.name",
        ),
    ],
)
def test_broken_station_file_fails_loudly(stations_dir, source, match):
    (stations_dir / "10_broken.py").write_text(source, encoding="utf-8")
    with pytest.raises(StationLoadError, match=match):
        load_stations(stations_dir)


def test_duplicate_station_name_is_rejected(stations_dir, write_station):
    write_station("10_alpha.py", "pass")
    (stations_dir / "20_alpha.py").write_text(
        (stations_dir / "10_alpha.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    with pytest.raises(StationLoadError, match="重複"):
        load_stations(stations_dir)


# ── 驗收 5：已知會壞的輸入 ───────────────────────────────────────────────────────


def test_optional_station_failure_does_not_stop_the_job(write_station, run_job):
    write_station(
        "10_standards.py",
        'raise StationError("standards_missing", "no standard for\\nthis exercise")',
        required=False,
    )
    write_station("10_profile.py", CALL_SLOW.format(tag="profile"))
    write_station("30_skeleton.py", CALL_SLOW.format(tag="skeleton"))
    run = run_job(mode="parallel")

    rec = {r.name: r for r in run.records}
    assert rec["standards"].status == "failed"
    assert rec["standards"].error_code == "standards_missing"
    assert rec["standards"].error == "no standard for this exercise"
    assert "\n" not in rec["standards"].error
    assert rec["profile"].status == "done" and rec["skeleton"].status == "done"
    end = _by_step(run.events, "standards", "end")[0]
    assert end["state"] == "failed"
    assert end["error"] == {"code": "standards_missing", "message": "no standard for this exercise"}
    assert job_state(run.records) == "done"
    print("[failed]", json.dumps(end, ensure_ascii=False))


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
def test_required_station_failure_fails_the_job(mode, write_station, run_job, probe):
    write_station("10_profile.py", CALL_SLOW.format(tag="profile"))
    write_station("10_standards.py", 'raise ValueError("rules file is broken")', required=True)
    write_station("30_skeleton.py", CALL_SLOW.format(tag="skeleton"))
    write_station("50_coach.py", CALL_SLOW.format(tag="coach"))
    run = run_job(mode=mode)

    rec = {r.name: r for r in run.records}
    assert rec["profile"].status == "done"  # 同一段的站照樣跑完
    assert rec["standards"].status == "failed"
    assert rec["standards"].error_code == "unexpected_error"
    assert rec["standards"].error == "ValueError: rules file is broken"
    for later in ("skeleton", "coach"):
        assert rec[later].status == "skipped"
        assert rec[later].error_code == "upstream_failed"  # 原因留在紀錄（給 log）
        end = _by_step(run.events, later, "end")[0]
        # 合約 C1：state 是 failed／timeout 才有 error，skipped 填 null（PR #17 審查必修 3）
        assert end["state"] == "skipped" and end["error"] is None
        assert _by_step(run.events, later, "start") == []
    assert probe.calls["slow_read"] == 1  # 後面的站沒有呼叫 MCP
    assert job_state(run.records) == "failed"


def test_station_timeout(monkeypatch, write_station, run_job):
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "0.3")
    write_station(
        "30_skeleton.py",
        """
        await ctx.mcp.call_tool("slow_read", {"tag": "before-hang"})
        import asyncio
        await asyncio.sleep(30)
        """,
    )
    write_station("40_judge.py", "pass", required=False)
    run = run_job(mode="parallel")

    sk = run.records[0]
    assert sk.status == "timeout"
    assert sk.error_code == "timeout"
    assert 300 <= sk.ms < 1500
    assert len(sk.tool_calls) == 1 and sk.tool_calls[0].ok is True
    end = _by_step(run.events, "skeleton", "end")[0]
    assert end["state"] == "timeout" and end["error"]["code"] == "timeout"
    assert run.elapsed_ms < 3000  # 沒有等滿 30 秒
    assert job_state(run.records) == "failed"  # required 的站逾時＝工作失敗
    assert run.records[1].status == "skipped"
    print("[timeout]", json.dumps(end, ensure_ascii=False))


def test_station_timeout_override(monkeypatch, write_station, run_job):
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "600")
    write_station(
        "30_skeleton.py",
        "import asyncio\nawait asyncio.sleep(30)",
        extra="timeout_s = 0.2",
        required=False,
    )
    run = run_job(mode="sequential")
    assert run.records[0].status == "timeout"
    assert run.elapsed_ms < 3000


def test_failed_tool_call_is_recorded(write_station, run_job):
    write_station("60_verify.py", 'await ctx.mcp_readonly.call_tool("fail_read", {})')
    run = run_job(mode="parallel")
    rec = run.records[0]
    assert rec.status == "failed"
    assert [(c.name, c.ok) for c in rec.tool_calls] == [("fail_read", False)]
    call = [e for e in run.events if e["phase"] == "mcp_call"][0]
    assert call["ok"] is False and call["state"] == "failed"
    assert call["error"]["code"] == "tool_error"


LEAK = "SECRET-ARG-VALUE-9c1d"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        # 參數型別錯：fastmcp 的驗證錯誤會帶 input_value
        (f'await ctx.mcp.call_tool("slow_read", {{"tag": {{"x": "{LEAK}"}}}})', "tool_error"),
        # server 的錯誤訊息回顯參數值
        (f'await ctx.mcp.call_tool("echo_fail", {{"key": "{LEAK}"}})', "tool_error"),
        # 找不到 resource：MCPError 的訊息帶整個 URI
        (f'await ctx.mcp.read_resource("nope://{LEAK}")', "mcp_error"),
        # substep 的 end 也走同一條路
        (
            f'with ctx.substep("lookup", "Lookup"):\n'
            f'    await ctx.mcp.call_tool("echo_fail", {{"key": "{LEAK}"}})',
            "tool_error",
        ),
    ],
)
def test_unhandled_mcp_error_does_not_leak_argument_values(body, code, write_station, run_job):
    """審查 r1 必修 1：站沒接住 MCP 錯誤時，end 事件與 StageRecord 不能帶出參數值。"""
    write_station("10_fetch.py", body)
    run = run_job(mode="parallel")

    ends = [e for e in run.events if e["phase"] == "end"]
    leaked = [e["error"]["message"] for e in ends if LEAK in json.dumps(e)]
    assert leaked == []
    assert LEAK not in json.dumps(run.events)
    assert LEAK not in json.dumps([r.to_dict() for r in run.records])
    rec = run.records[0]
    assert rec.status == "failed"
    assert rec.error_code == code
    assert ends and all(e["error"]["code"] == code for e in ends)


# ── 驗收 6：唯讀守門 ──────────────────────────────────────────────────────────────


def test_readonly_caller_blocks_write_tools_before_they_reach_the_server(server, probe):
    async def main():
        async with Client(server) as client:
            general = McpCaller(client, job_id="job-ro")
            ro = general.readonly()
            assert isinstance(ro, ReadOnlyMcpCaller)

            for tool in ("write_session", "unannotated"):
                with pytest.raises(ReadOnlyToolError) as info:
                    await ro.call_tool(tool, {})
                assert info.value.code == "readonly_denied"
            # 被拒的呼叫沒有送到 server
            assert probe.calls.get("write_session", 0) == 0
            assert probe.calls.get("unannotated", 0) == 0

            # 唯讀工具照常
            result = await ro.call_tool("slow_read", {"tag": "ok"})
            assert result.data == {"tag": "ok"}
            assert probe.calls["slow_read"] == 1

            # 對照：一般呼叫器叫同一個寫入工具，server 計數器會加一（證明計數器有在數）
            await general.call_tool("write_session", {"note": "x"})
            assert probe.calls["write_session"] == 1

    asyncio.run(main())


def test_stub_mark_in_the_response_meta_goes_into_record_and_event(write_station, run_job):
    """ROY-727：MCP 回應的 meta 標了 stub（D1c 假站），紀錄和 mcp_call 事件的 stub 都是 true。"""
    write_station(
        "10_fetch.py",
        """
await ctx.mcp.call_tool("stub_read", {})
await ctx.mcp.call_tool("slow_read", {"tag": "x"})
await ctx.mcp.read_resource("stubbed://bicep_curl")
await ctx.mcp.read_resource("rules://bicep_curl")
await ctx.mcp.get_prompt("stub_prompt")
await ctx.mcp.get_prompt("coach_prompt", {"lang": "en"})
""",
    )
    run = run_job(mode="sequential")
    (rec,) = run.records
    assert rec.status == "done", rec.error
    want = [True, False, True, False, True, False]
    assert [c.stub for c in rec.tool_calls] == want
    calls = [e for e in run.events if e["phase"] == "mcp_call"]
    assert [e["stub"] for e in calls] == want
    assert all(e["stub"] is None for e in run.events if e["phase"] != "mcp_call")


def test_readonly_denial_fails_the_station_and_is_logged(write_station, run_job, probe):
    write_station("50_coach.py", 'await ctx.mcp_readonly.call_tool("write_session", {"note": "x"})')
    run = run_job(mode="parallel")
    rec = run.records[0]
    assert rec.status == "failed" and rec.error_code == "readonly_denied"
    assert [(c.name, c.ok) for c in rec.tool_calls] == [("write_session", False)]
    assert probe.calls.get("write_session", 0) == 0
    call = [e for e in run.events if e["phase"] == "mcp_call"][0]
    assert call["ok"] is False and call["error"]["code"] == "readonly_denied"


# ── 驗收 7、8：import 檢查（同一個檢查函式） ─────────────────────────────────────


def forbidden_imports(path: Path, forbidden: Iterable[str], package: str) -> list[str]:
    """回傳 path 裡 import 了 forbidden（或其子模組）的地方，格式「檔名:行號: 模組」。

    看 import、from … import（含相對 import，用 package 解析）、importlib.import_module 與
    __import__ 的字串參數。package 是這個檔所在的套件，例：groundedcoach.agents。
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    hits: list[str] = []
    forbidden = tuple(forbidden)
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                parent = parts[: len(parts) - (node.level - 1)]
                base = ".".join(parent + ([node.module] if node.module else []))
            names = [base] + [f"{base}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Call):
            fn = node.func
            dynamic = (isinstance(fn, ast.Name) and fn.id == "__import__") or (
                isinstance(fn, ast.Attribute) and fn.attr == "import_module"
            )
            if dynamic and node.args and isinstance(node.args[0], ast.Constant):
                names = [str(node.args[0].value)]
        for n in names:
            if any(n == f or n.startswith(f + ".") for f in forbidden):
                hits.append(f"{path.name}:{node.lineno}: {n}")
    return hits


def _package_of(path: Path) -> str:
    return ".".join(path.parent.relative_to(SRC_DIR).parts)


BACKDOORS = (
    "groundedcoach.mcp.servers",
    "groundedcoach.store",
    "groundedcoach.vision",
    "groundedcoach.mcp_server",  # 期中的 server，同樣只能經 fastmcp.Client
)
LLM_MODULES = ("groundedcoach.llm", "openai")
CORE_FILES = ("orchestrator.py", "base.py", "events.py", "settings.py", "__init__.py")


def test_agents_do_not_import_servers_store_or_vision():
    files = sorted(AGENTS_DIR.rglob("*.py"))
    assert AGENTS_DIR / "orchestrator.py" in files
    hits = [h for f in files for h in forbidden_imports(f, BACKDOORS, _package_of(f))]
    assert hits == []


@pytest.mark.parametrize(
    "line",
    [
        "from groundedcoach.vision.pose import PoseEstimator",
        "from groundedcoach import store",
        "from ... import vision",
        "import groundedcoach.mcp.servers.vision as v",
        "importlib.import_module('groundedcoach.mcp_server.server')",
    ],
)
def test_backdoor_check_catches_a_planted_import(tmp_path, line):
    planted = tmp_path / "station_copy.py"
    planted.write_text(
        (AGENTS_DIR / "base.py").read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8"
    )
    assert forbidden_imports(planted, BACKDOORS, "groundedcoach.agents.stations") != []


def test_core_files_do_not_import_llm():
    hits = [
        h
        for name in CORE_FILES
        for h in forbidden_imports(AGENTS_DIR / name, LLM_MODULES, "groundedcoach.agents")
    ]
    assert hits == []


@pytest.mark.parametrize(
    "line",
    [
        "import openai",
        "from openai import OpenAI",
        "from groundedcoach.llm.client import chat",
        "from ..llm import client",
        "from groundedcoach import llm",
    ],
)
def test_llm_check_catches_a_planted_import(tmp_path, line):
    planted = tmp_path / "orchestrator.py"
    shutil.copy(AGENTS_DIR / "orchestrator.py", planted)
    planted.write_text(planted.read_text(encoding="utf-8") + f"\n{line}\n", encoding="utf-8")
    hits = forbidden_imports(planted, LLM_MODULES, "groundedcoach.agents")
    assert hits, f"沒抓到：{line}"
    print("[llm-check]", hits)


# ── 驗收 9：從既有的 session 開始 ─────────────────────────────────────────────────


def _session_stations(write_station) -> None:
    write_station(
        "05_upload_check.py",
        "ctx.data['upload_checked'] = True",
        extra="skip_if = starts_from_session",
    )
    write_station(
        "30_skeleton.py",
        CALL_SLOW.format(tag="skeleton"),
        extra="skip_if = starts_from_session",
    )
    write_station("40_judge.py", "ctx.data['judged_session'] = ctx.session_id")


def test_start_from_session_skips_upload_and_skeleton(write_station, run_job, probe):
    _session_stations(write_station)
    run = run_job(mode="parallel", options={"start_from_session": "sess-0042"})

    rec = {r.name: r for r in run.records}
    assert rec["upload_check"].status == "skipped"
    assert rec["skeleton"].status == "skipped"
    assert rec["judge"].status == "done"
    for skipped in ("upload_check", "skeleton"):
        assert _by_step(run.events, skipped, "start") == []
        end = _by_step(run.events, skipped, "end")
        assert len(end) == 1 and end[0]["state"] == "skipped" and end[0]["error"] is None
    assert run.ctx.session_id == "sess-0042"
    assert run.ctx.data == {"judged_session": "sess-0042"}
    assert probe.calls.get("slow_read", 0) == 0
    assert job_state(run.records) == "done"


def test_without_start_from_session_everything_runs(write_station, run_job):
    _session_stations(write_station)
    run = run_job(mode="parallel")
    assert [r.status for r in run.records] == ["done", "done", "done"]
    assert run.ctx.data["upload_checked"] is True


def test_async_skip_if_and_broken_skip_if(write_station, run_job):
    write_station(
        "05_async_skip.py",
        "raise AssertionError('should be skipped')",
        extra="async def skip_if(self, ctx):\n    return True",
        required=False,
    )
    write_station(
        "06_broken_skip.py",
        "pass",
        extra="def skip_if(self, ctx):\n    raise KeyError('no such option')",
        required=False,
    )
    run = run_job(mode="parallel")
    assert run.records[0].status == "skipped"
    assert run.records[1].status == "failed" and run.records[1].error_code == "skip_if_error"


def test_job_context_options_accept_mapping():
    ctx = JobContext(job_id="j", options={"start_from_session": "s1", "compare": True, "x": 1})
    assert ctx.options.start_from_session == "s1"
    assert ctx.options["compare"] is True and ctx.options.get("x") == 1
    assert ctx.session_id == "s1"
    with pytest.raises(KeyError):
        ctx.options["missing"]


# ── 審查 r1 P1：resource 事件的 name 用掛載後的名字（C1、C1g） ─────────────────────


def test_resource_events_use_the_mounted_template_name():
    """命名表（contracts/mcp）的 resource 全是 gc://<namespace>/…，只取 scheme 會全部變成 gc。"""
    from fastmcp import FastMCP
    from mcp import MCPError

    from groundedcoach.agents.base import StepScope, bind_scope
    from groundedcoach.agents.events import EventLog

    standards, profile, main = FastMCP("std"), FastMCP("prof"), FastMCP("main")

    @standards.resource("gc://rules/{exercise}")
    def std_rules(exercise: str) -> str:
        return "{}"

    @profile.resource("gc://rules/{exercise}")  # 本地 URI 一樣，namespace 不同
    def prof_rules(exercise: str) -> str:
        return "{}"

    @profile.resource("gc://catalog")
    def catalog() -> str:
        return "[]"

    main.mount(standards, namespace="standards")
    main.mount(profile, namespace="profile")

    async def go():
        async with Client(main) as client:
            caller = McpCaller(client, job_id="job-res")
            log = EventLog("job-res")
            rec = StageRecord(name="standards", display_name="Standards", stage=10, required=True)
            bind_scope(StepScope(log, rec, "standards", "Standards"))
            await caller.read_resource(f"gc://standards/rules/{LEAK}")
            await caller.read_resource("gc://profile/rules/squat")
            await caller.read_resource("gc://profile/catalog")
            await caller.read_resource("gc://profile/catalog", label="catalog")
            with pytest.raises(MCPError):
                await caller.read_resource("gc://nowhere/x")
            return log.events, rec

    events, rec = asyncio.run(go())
    assert [e["name"] for e in events] == [
        "gc://standards/rules/{exercise}",
        "gc://profile/rules/{exercise}",
        "gc://profile/catalog",
        "catalog",
        "gc",  # 對不到就退回 scheme，不放 URI
    ]
    assert [c.name for c in rec.tool_calls] == [e["name"] for e in events]
    assert LEAK not in json.dumps(events)


# ── 合約 C1 審查 Q3：(c) mcp_call 逾時、(d) 工作結束時不能還有 running 的站 ──────


def _unfinished(events: list[dict]) -> list[str]:
    """有 start、沒有 end 的步驟（站或 substep）。"""
    started = {e["step_id"] for e in events if e["phase"] == "start"}
    ended = {e["step_id"] for e in events if e["phase"] == "end"}
    return sorted(started - ended)


def test_mcp_call_timeout_is_failed_with_timeout_code(write_station, run_job):
    """(c) MCP 呼叫自己逾時：mcp_call 記 failed＋error.code=timeout（fastmcp 丟 MCPError -32001）。"""
    write_station("40_judge.py", 'await ctx.mcp.call_tool("slow_read", {"tag": "j"}, timeout=0.05)')
    run = run_job(mode="parallel")
    call = [e for e in run.events if e["phase"] == "mcp_call"][0]
    assert (call["state"], call["ok"], call["error"]["code"]) == ("failed", False, "timeout")
    end = _by_step(run.events, "judge", "end")[0]
    assert end["state"] == "failed" and end["error"]["code"] == "timeout"
    assert run.records[0].error_code == "timeout"


def test_call_cut_by_station_timeout_is_recorded_as_timeout(monkeypatch, write_station, run_job):
    """(c) 站逾時時正在跑的 MCP 呼叫被取消：那則 mcp_call 也記 failed＋timeout。"""
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "0.08")
    write_station(
        "30_skeleton.py",
        """
        with ctx.substep("pose", "Pose"):
            await ctx.mcp.call_tool("slow_read", {"tag": "cut"})
        """,
    )
    run = run_job(mode="parallel")
    call = [e for e in run.events if e["phase"] == "mcp_call"][0]
    assert (call["state"], call["ok"], call["error"]["code"]) == ("failed", False, "timeout")
    sub_end = _by_step(run.events, "pose", "end")[0]
    assert sub_end["state"] == "failed" and sub_end["error"]["code"] == "timeout"
    assert _by_step(run.events, "skeleton", "end")[0]["state"] == "timeout"
    assert _unfinished(run.events) == []


def test_cancelled_job_leaves_no_running_station(write_station, run_job):
    """(d) 整個工作被取消：跑到一半的站（和 substep）都要補 end（failed＋cancelled）。"""
    write_station(
        "10_alpha.py",
        """
        with ctx.substep("fetch", "Fetch"):
            await ctx.mcp.call_tool("slow_read", {"tag": "alpha"})
        """,
    )
    write_station("10_beta.py", CALL_SLOW.format(tag="beta"))
    write_station("30_gamma.py", CALL_SLOW.format(tag="gamma"))
    run = run_job(mode="parallel", cancel_after_s=0.1)

    assert run.cancelled  # run_stations 有把取消往外丟
    assert _unfinished(run.events) == []
    for step in ("alpha", "fetch", "beta"):
        end = _by_step(run.events, step, "end")[0]
        assert end["state"] == "failed" and end["error"]["code"] == "cancelled"
    assert _by_step(run.events, "gamma") == []  # 還沒開始的站不發事件
    assert [e["seq"] for e in run.events] == list(range(1, len(run.events) + 1))


def test_station_ignoring_cancel_cannot_emit_after_its_end(monkeypatch, write_station, run_job):
    """(d) 站吞掉 CancelledError、拖過寬限時間：end 之後它再發的事件一律丟掉，不會像還在跑。"""
    from groundedcoach.agents import orchestrator

    monkeypatch.setattr(orchestrator, "CANCEL_GRACE_S", 0.05)
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "0.1")
    write_station(
        "30_zombie.py",
        """
        import asyncio
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            await asyncio.sleep(0.3)  # 吞掉取消，拖過寬限
            ctx.progress(1, 2)
            await ctx.mcp.call_tool("slow_read", {"tag": "late"})
        """,
        required=False,
    )
    run = run_job(mode="parallel", linger_s=0.8)

    all_events = run.ctx.events.events
    end_seq = _by_step(all_events, "zombie", "end")[0]["seq"]
    assert [e for e in all_events if e["seq"] > end_seq] == []
    assert run.records[0].status == "timeout"
    assert run.records[0].tool_calls == []


# ── PR #17 審查 r1 必修 1、2：取消不只一次、substep 裡吞掉取消 ─────────────────────────

SLOWPOKE = """
import asyncio
try:
    await asyncio.sleep(5)
except asyncio.CancelledError:
    await asyncio.sleep(0.2)  # 正常收尾，只是要一點時間（遠小於寬限）
    raise
"""


@pytest.mark.parametrize("mode", ["sequential", "parallel"])
@pytest.mark.parametrize("how", ["double_cancel", "anyio_scope"])
def test_cancel_during_cleanup_still_ends_every_step(how, mode, write_station, run_job):
    """收尾時又被取消（或 anyio 在每個 await 都重新取消），站還是要有 end。"""
    write_station("10_slowpoke.py", SLOWPOKE)
    write_station("30_after.py", CALL_SLOW.format(tag="after"))  # 取消時還沒開始
    if how == "double_cancel":
        run = run_job(mode=mode, cancel_after_s=0.1, cancel_times=2)
    else:
        run = run_job(mode=mode, anyio_deadline_s=0.1)

    assert run.cancelled
    all_events = run.ctx.events.events
    assert _unfinished(all_events) == []
    end = _by_step(all_events, "slowpoke", "end")[0]
    assert end["state"] == "failed" and end["error"]["code"] == "cancelled"
    assert _by_step(all_events, "after") == []
    # 審查 S5：被取消那一段的紀錄也接進 ctx.stages，D1e 才對得起來
    stages = {r.name: r for r in run.ctx.stages}
    assert stages["slowpoke"].status == "failed"
    assert stages["slowpoke"].error_code == "cancelled"


def test_substep_left_open_by_a_zombie_station_gets_an_end(monkeypatch, write_station, run_job):
    """站在 substep 裡吞掉取消、拖過寬限：substep 要補 end，紀錄不能在站結束後被改成 done。"""
    from groundedcoach.agents import orchestrator

    monkeypatch.setattr(orchestrator, "CANCEL_GRACE_S", 0.05)
    monkeypatch.setenv("GC_ORCH_STATION_TIMEOUT", "0.1")
    write_station(
        "30_zombie.py",
        """
        import asyncio
        with ctx.substep("pose", "Pose"):
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                await asyncio.sleep(0.3)  # 吞掉取消，拖過寬限
        """,
        required=False,
    )
    run = run_job(mode="parallel", linger_s=0.8)

    all_events = run.ctx.events.events
    assert _unfinished(all_events) == []
    pose_end = _by_step(all_events, "pose", "end")[0]
    assert pose_end["state"] == "failed" and pose_end["error"]["code"] == "timeout"
    station_end = _by_step(all_events, "zombie", "end")[0]
    assert pose_end["seq"] < station_end["seq"]
    assert [e for e in all_events if e["seq"] > station_end["seq"]] == []
    rec = run.records[0]
    assert rec.status == "timeout"
    assert [(s["step_id"], s["status"], s["error_code"]) for s in rec.substeps] == [
        ("pose", "failed", "timeout")
    ]
