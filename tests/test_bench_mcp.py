"""X7a 量測腳本（scripts/bench_mcp.py）與小 server（experiments/X7a_mcp_parallel/bench_server.py）。

只用本機：跨機器那兩組（proxy、direct）用本機另一個程序的小 server 當「別台」，驗的是程式路徑，
不是跨機器的數字。工作量都很小（幾毫秒），只驗結構與方向，不驗絕對時間。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from fastmcp import Client

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "bench_mcp.py"
SERVER = ROOT / "experiments" / "X7a_mcp_parallel" / "bench_server.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bench_mcp = _load("_x7a_bench_mcp", SCRIPT)
bench_server = _load("_x7a_bench_server", SERVER)

SMALL = ["--wait-ms", "5", "--cpu-iters", "20000", "--calls", "2", "--pipeline-jobs", "0"]


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("GC_BENCH_REMOTE", raising=False)
    monkeypatch.delenv("GC_BENCH_TOKEN", raising=False)
    monkeypatch.delenv("GC_JUDGE_PROVIDER", raising=False)
    for key in [k for k in os.environ if k.startswith("GC_MCP_REMOTE_")]:
        monkeypatch.delenv(key)


# ---- 統計與交錯 -----------------------------------------------------------------------


def test_percentile_matches_linear_interpolation():
    xs = [float(x) for x in range(1, 21)]  # 1..20
    assert bench_mcp.percentile(xs, 50) == pytest.approx(10.5)
    assert bench_mcp.percentile(xs, 95) == pytest.approx(19.05)
    assert bench_mcp.percentile([7.0], 95) == 7.0
    d = bench_mcp.describe([3.0, 1.0, 2.0])
    assert (d["n"], d["p50_ms"], d["min_ms"], d["max_ms"]) == (3, 2.0, 1.0, 3.0)


def test_modes_alternate_each_round():
    assert bench_mcp.mode_order(0) == ("sequential", "parallel")
    assert bench_mcp.mode_order(1) == ("parallel", "sequential")
    assert bench_mcp.mode_order(2) == ("sequential", "parallel")


# ---- 小 server ------------------------------------------------------------------------


def test_cpu_tool_does_fixed_work_not_fixed_time():
    """圈數由呼叫端給：同時呼叫時每次做的量一樣，平行才不會假的變快；工作量加倍、時間跟著變長。"""

    async def go(iters: int, n: int):
        async with Client(bench_server.server) as c:
            results = await asyncio.gather(
                *(c.call_tool("cpu", {"iters": iters}) for _ in range(n))
            )
            return [r.structured_content for r in results]

    out = asyncio.run(go(50_000, 3))
    assert {r["iters"] for r in out} == {50_000}
    assert all(r["ms"] > 0 for r in out)
    small = min(r["ms"] for r in asyncio.run(go(100_000, 3)))
    big = min(r["ms"] for r in asyncio.run(go(400_000, 3)))
    assert big > 2 * small


def test_wait_tool_sleeps_without_blocking():
    async def go():
        async with Client(bench_server.server) as c:
            t0 = time.perf_counter()
            await asyncio.gather(*(c.call_tool("wait", {"ms": 50}) for _ in range(4)))
            return (time.perf_counter() - t0) * 1000

    assert asyncio.run(go()) < 4 * 50  # 4 個 50 毫秒同時等，不會等滿 200


@pytest.mark.parametrize(
    ("argv", "env_token", "message"),
    [
        (["--host", "0.0.0.0"], "x" * 32, "只聽本機"),
        ([], "", "GC_BENCH_TOKEN"),
        ([], "short", "GC_BENCH_TOKEN"),
    ],
)
def test_standalone_server_refuses(argv, env_token, message, monkeypatch, capsys):
    monkeypatch.setenv("GC_BENCH_TOKEN", env_token)
    assert bench_server.main(argv) == 2
    assert message in capsys.readouterr().err


# ---- 表一：本機兩組 ---------------------------------------------------------------------


def test_cli_measures_local_targets_and_marks_remote_not_measured(tmp_path, capsys):
    out = tmp_path / "x7a.json"
    rc = bench_mcp.main(["--rounds", "2", *SMALL, "--out", str(out)])
    assert rc == 0
    result = json.loads(out.read_text())
    rows = result["table1"]
    measured = [r for r in rows if "not_measured" not in r]
    assert {(r["target"], r["tool"], r["mode"]) for r in measured} == {
        (t, tool, mode)
        for t in ("inproc", "http")
        for tool in ("wait", "cpu")
        for mode in ("sequential", "parallel")
    }
    assert all(r["n"] == 2 for r in measured)  # 暖機那一輪不算
    skipped = {r["target"]: r["not_measured"] for r in rows if "not_measured" in r}
    assert set(skipped) == {"proxy", "direct"} and "--remote" in skipped["proxy"]

    samples = result["raw"]["table1_samples"]
    assert {s["round"] for s in samples if s["warmup"]} == {0}
    # 每一輪依序與平行都有，先後交錯
    firsts = {}
    for s in samples:
        firsts.setdefault((s["round"], s["target"], s["tool"]), s["mode"])
    assert firsts[(0, "inproc", "wait")] == "sequential"
    assert firsts[(1, "inproc", "wait")] == "parallel"
    assert all(len(s["call_ms"]) == 2 for s in samples)

    env = result["env"]
    assert env["fastmcp"] and env["mcp"] and env["commit"] and env["remote_given"] is False
    assert result["table2"] == {"not_measured": "--pipeline-jobs 0"}

    printed = capsys.readouterr().out
    assert "| inproc | wait | parallel | 2 |" in printed
    assert "| proxy | — | — | 0 | not measured |" in printed
    seq = next(r for r in measured if r["mode"] == "sequential")
    assert "overhead_per_call_p50_ms" in seq and seq["tool_ms_p50"] > 0
    par = next(r for r in measured if r["mode"] == "parallel")
    assert par["concurrency_p50"] > 0 and "overhead_per_call_p50_ms" not in par


def test_overhead_per_call_subtracts_tool_time():
    batch = {"wall_ms": 230.0, "tool_ms": [50.0, 50.0, 50.0, 50.0]}
    assert bench_mcp.overhead_per_call(batch) == pytest.approx(7.5)


def test_concurrency_is_sum_of_tool_time_over_wall():
    together = {"wall_ms": 55.0, "tool_ms": [50.0, 50.0, 50.0, 50.0]}
    one_by_one = {"wall_ms": 205.0, "tool_ms": [50.0, 50.0, 50.0, 50.0]}
    assert bench_mcp.concurrency(together) == pytest.approx(200 / 55)
    assert bench_mcp.concurrency(one_by_one) == pytest.approx(200 / 205)


def test_missing_tool_ms_fails_loudly():
    class _Result:
        structured_content = None

    class _Client:
        async def call_tool(self, *_a, **_k):
            return _Result()

    with pytest.raises(RuntimeError, match="沒有 ms"):
        asyncio.run(bench_mcp._call(_Client(), "bench_wait", {"ms": 1}))


def test_deadline_is_reported_as_deadline(capsys):
    argv = ["--targets", "inproc", "--rounds", "100000", "--max-seconds", "1", *SMALL]
    assert bench_mcp.main(argv) == 1
    assert "超過 --max-seconds 1 秒" in capsys.readouterr().err


def test_internal_timeout_is_not_reported_as_deadline(monkeypatch, capsys):
    async def boom(*_a, **_k):
        raise TimeoutError("one call timed out")

    monkeypatch.setattr(bench_mcp, "bench_targets", boom)
    assert bench_mcp.main(["--targets", "inproc", "--rounds", "1", *SMALL]) == 1
    err = capsys.readouterr().err
    assert "FAIL TimeoutError: one call timed out" in err and "max-seconds" not in err


def test_summarize_reprints_the_same_table(tmp_path, capsys):
    out = tmp_path / "x7a.json"
    assert bench_mcp.main(["--rounds", "2", "--targets", "inproc", *SMALL, "--out", str(out)]) == 0
    measured = capsys.readouterr().out
    assert bench_mcp.main(["--summarize", str(out)]) == 0
    reprinted = capsys.readouterr().out

    def table(text: str) -> list[str]:
        return [line for line in text.splitlines() if line.startswith("| inproc")]

    assert table(reprinted) == table(measured) and len(table(measured)) == 4
    assert bench_mcp.main(["--summarize", str(tmp_path / "missing.json")]) == 2


def test_bad_targets_is_usage_error(capsys):
    assert bench_mcp.main(["--targets", "inproc,nope"]) == 2
    assert "--targets" in capsys.readouterr().err


def test_remote_without_token_is_usage_error(capsys):
    rc = bench_mcp.main(["--targets", "direct", "--remote", "http://127.0.0.1:9/mcp", *SMALL])
    assert rc == 2
    assert "GC_BENCH_TOKEN" in capsys.readouterr().err


# ---- 表一：proxy 與 direct（本機另一個程序當別台） -----------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def remote_server(tmp_path):
    """本機另一個程序跑小 server（要 token）；只停自己開的 PID。"""
    port = _free_port()
    token = secrets.token_urlsafe(24)
    log = tmp_path / "bench_server.log"
    with log.open("wb") as fh:
        proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--port", str(port), "--max-seconds", "120"],
            env={**os.environ, "GC_BENCH_TOKEN": token},
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
        )
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert proc.poll() is None, log.read_text()
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        yield url, token
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_remote_server_rejects_missing_token(remote_server):
    url, _ = remote_server

    async def go():
        async with Client(url) as c:
            await c.list_tools()

    with pytest.raises(Exception):  # noqa: B017 — 401 在 fastmcp 包成哪種例外不重要
        asyncio.run(go())


def test_proxy_and_direct_targets(remote_server, tmp_path, monkeypatch):
    url, token = remote_server
    monkeypatch.setenv("GC_BENCH_TOKEN", token)
    out = tmp_path / "x7a.json"
    argv = ["--rounds", "1", "--targets", "proxy,direct", "--remote", url, *SMALL]
    assert bench_mcp.main([*argv, "--out", str(out)]) == 0
    text = out.read_text()
    result = json.loads(text)
    measured = {(r["target"], r["tool"], r["mode"]) for r in result["table1"]}
    assert ("proxy", "wait", "parallel") in measured
    assert ("direct", "cpu", "sequential") in measured
    assert all(0 < r["tool_ms_p50"] < 10_000 for r in result["table1"])  # proxy 也帶回工具時間
    assert result["env"]["remote_given"] is True
    assert token not in text and url not in text  # token 與網址都不進 JSON
    assert "D1g remote mount" in result["params"]["target_paths"]["proxy"]


def test_proxy_target_mounts_through_d1g_and_restores_env(remote_server, tmp_path, monkeypatch):
    """proxy 組走 build_main() 的 D1g 安裝點（不是自己另接 proxy），環境變數建完就放回原樣。"""
    from groundedcoach.mcp.main import get_state

    url, token = remote_server
    monkeypatch.setenv("GC_MCP_REMOTE_BENCH_TOKEN", "left-as-it-was")  # 原本有的值要放回
    ws = bench_mcp.Workspace(tmp_path / "ws")
    ws.root.mkdir()
    main = bench_mcp.proxy_main(ws, url, token)
    sources = {m.namespace: m.source for m in get_state(main).mounts}
    assert sources["bench"].startswith("remote ")  # groundedcoach.mcp.remote.Remote.source
    assert "GC_MCP_REMOTE_BENCH" not in os.environ
    assert os.environ["GC_MCP_REMOTE_BENCH_TOKEN"] == "left-as-it-was"

    async def go():
        async with Client(main) as c:
            r = await c.call_tool("bench_wait", {"ms": 5})
            return r.structured_content

    assert asyncio.run(go())["ms"] >= 4


# ---- 表二：流程（假站） -----------------------------------------------------------------

STATION = """\
from groundedcoach.agents import Station


class _S(Station):
    name = "{name}"
    display_name = "{name}"

    async def run(self, ctx):
        await ctx.mcp.call_tool("bench_wait", {{"ms": 60}}, timeout=10)


station = _S()
"""


def test_pipeline_runs_both_modes_and_reports_station_ms(tmp_path):
    stations = tmp_path / "stations"
    stations.mkdir()
    for name in ("alpha", "beta"):  # 同一段號：parallel 時一起跑
        (stations / f"10_{name}.py").write_text(textwrap.dedent(STATION.format(name=name)))
    skipped = STATION.format(name="gamma").replace(
        "    async def run", "    def skip_if(self, ctx):\n        return True\n\n    async def run"
    )
    (stations / "20_gamma.py").write_text(skipped)  # 每次都跳過：不能報成 0 毫秒
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "bench.py").write_text(SERVER.read_text())
    opts = bench_mcp.Options(
        rounds=1,
        targets=("inproc",),
        calls=2,
        wait_ms=5,
        cpu_iters=20_000,
        pipeline_jobs=2,
        stations_dir=stations,
        pipeline_servers_dir=servers,
        pipeline_required=(),  # 假站不叫 vision、judge
    )
    result = asyncio.run(bench_mcp.bench(opts))
    t2 = result["table2"]
    assert t2["judge"].startswith("FAKE")
    rows = {r["mode"]: r for r in t2["rows"]}
    assert rows["sequential"]["jobs_ok"] == rows["sequential"]["jobs"] == 2
    assert rows["parallel"]["jobs_ok"] == rows["parallel"]["jobs"] == 2
    assert set(rows["parallel"]["stations"]) == {"alpha", "beta", "gamma"}
    assert rows["parallel"]["stations"]["gamma"] == {"n": 0}
    assert rows["parallel"]["stations"]["alpha"]["n"] == 2
    assert rows["parallel"]["wall"]["p50_ms"] < rows["sequential"]["wall"]["p50_ms"]
    jobs = result["raw"]["table2_jobs"]
    assert len(jobs) == 2 * 3 and sum(j["warmup"] for j in jobs) == 2
    printed = bench_mcp.format_table2(t2)
    assert "| parallel | 2/2 |" in printed and "gamma not run" in printed


def test_pipeline_without_stations_is_not_measured(tmp_path):
    empty = tmp_path / "none"
    empty.mkdir()
    opts = bench_mcp.Options(
        rounds=1, targets=("inproc",), calls=2, wait_ms=5, cpu_iters=20_000, stations_dir=empty
    )
    result = asyncio.run(bench_mcp.bench(opts))
    assert "ROY-633" in result["table2"]["not_measured"]


def _station_dir(tmp_path: Path, names: list[str]) -> Path:
    d = tmp_path / "stations"
    d.mkdir()
    for i, name in enumerate(names):
        (d / f"{10 * (i + 1)}_{name}.py").write_text(STATION.format(name=name))
    return d


def test_pipeline_with_only_late_stations_is_not_measured(tmp_path):
    """main 先有後段的站（rest、coach…）、還沒有 D1f 的 vision／judge：不量，不印 0 毫秒的流程。"""
    opts = bench_mcp.Options(
        rounds=1,
        targets=("inproc",),
        calls=2,
        wait_ms=5,
        cpu_iters=20_000,
        stations_dir=_station_dir(tmp_path, ["coach", "retention"]),
    )
    reason = asyncio.run(bench_mcp.bench(opts))["table2"]["not_measured"]
    assert "no vision / judge station" in reason and "coach, retention" in reason


def test_pipeline_without_video_is_not_measured(tmp_path):
    opts = bench_mcp.Options(
        rounds=1,
        targets=("inproc",),
        calls=2,
        wait_ms=5,
        cpu_iters=20_000,
        stations_dir=_station_dir(tmp_path, ["vision", "judge"]),
    )
    reason = asyncio.run(bench_mcp.bench(opts))["table2"]["not_measured"]
    assert "--pipeline-video" in reason


def test_default_command_on_this_tree_does_not_fake_table2(tmp_path, capsys):
    """驗收的預設指令（不給影片）：表二要嘛 not measured，不會印出只剩一站的流程時間。"""
    out = tmp_path / "x7a.json"
    argv = ["--rounds", "1", "--targets", "inproc", *SMALL[:-2], "--pipeline-jobs", "1"]
    assert bench_mcp.main([*argv, "--out", str(out)]) == 0
    assert "not_measured" in json.loads(out.read_text())["table2"]
    assert "Table 2 (pipeline): not measured" in capsys.readouterr().out


OPTIONAL_FAILING = """from groundedcoach.agents import Station, StationError


class _S(Station):
    name = "flaky"
    display_name = "flaky"
    required = False

    async def run(self, ctx):
        raise StationError("boom", "optional station fails")


station = _S()
"""


def test_failed_optional_station_does_not_count_as_a_clean_job(tmp_path, monkeypatch, capsys):
    """非必要的站 failed 時 job_state 仍是 done；那樣的時間不能算進表二，結束碼 1。"""
    stations = _station_dir(tmp_path, ["alpha"])
    (stations / "20_flaky.py").write_text(OPTIONAL_FAILING)
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "bench.py").write_text(SERVER.read_text())
    opts = bench_mcp.Options(
        rounds=1,
        targets=("inproc",),
        calls=2,
        wait_ms=5,
        cpu_iters=20_000,
        pipeline_jobs=1,
        stations_dir=stations,
        pipeline_servers_dir=servers,
        pipeline_required=(),
    )
    result = asyncio.run(bench_mcp.bench(opts))
    jobs = result["raw"]["table2_jobs"]
    assert {j["state"] for j in jobs} == {"done"}
    assert all(j["failed_stations"] == ["flaky"] for j in jobs)
    assert all(r["jobs_ok"] == 0 for r in result["table2"]["rows"])

    async def fake_run(_opts):
        return result

    monkeypatch.setattr(bench_mcp, "run_with_deadline", fake_run)
    assert bench_mcp.main(["--rounds", "1", "--targets", "inproc", *SMALL]) == 1
    assert "failed / timed-out stations: flaky" in capsys.readouterr().err


# ---- 被停掉時不留下子程序 ----------------------------------------------------------------


def _children(pid: int) -> list[int]:
    r = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_sigterm_stops_the_local_http_child(tmp_path):
    """量測被 SIGTERM（例 timeout 指令）停掉時，本機 HTTP 主 server 的子程序也要跟著停。"""
    err = tmp_path / "err.txt"
    with err.open("wb") as fh:
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--targets", "http", "--rounds", "100000", *SMALL],
            cwd=ROOT,
            env={**os.environ, "GC_RUNS_DIR": str(tmp_path / "runs")},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=fh,
        )
    children: list[int] = []
    try:
        deadline = time.monotonic() + 60
        while "round 0/" not in err.read_text() and time.monotonic() < deadline:
            assert proc.poll() is None, err.read_text()
            time.sleep(0.2)
        children = _children(proc.pid)
        assert children, "本機 HTTP 主 server 應該是這個程序的子程序"
        proc.terminate()
        proc.wait(timeout=20)
        time.sleep(0.5)
        assert [c for c in children if _alive(c)] == []
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        for c in children:  # 父程序結束後子程序會轉給 init，只能用先記下的 PID 收
            if _alive(c):
                os.kill(c, 15)


def test_failed_warmup_job_is_noted_but_not_a_failure(tmp_path, monkeypatch, capsys):
    """暖機的工作不進表：它沒收乾淨只提一聲，結束碼照表上的工作算。"""
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "bench.py").write_text(SERVER.read_text())
    opts = bench_mcp.Options(
        rounds=1,
        targets=("inproc",),
        calls=2,
        wait_ms=5,
        cpu_iters=20_000,
        pipeline_jobs=1,
        stations_dir=_station_dir(tmp_path, ["alpha"]),
        pipeline_servers_dir=servers,
        pipeline_required=(),
    )
    result = asyncio.run(bench_mcp.bench(opts))
    for job in result["raw"]["table2_jobs"]:
        if job["warmup"]:
            job["failed_stations"] = ["alpha"]

    async def fake_run(_opts):
        return result

    monkeypatch.setattr(bench_mcp, "run_with_deadline", fake_run)
    assert bench_mcp.main(["--rounds", "1", "--targets", "inproc", *SMALL]) == 0
    assert (
        "2 warm-up pipeline job(s) did not finish cleanly (not counted)" in capsys.readouterr().err
    )
