"""X7a（ROY-659）：同時呼叫好幾個 MCP 工具比一個一個呼叫快多少；同程序掛載、本機 HTTP、
經 proxy 連別台、直連別台各差多少。另量真的流程（GC_ORCH_MODE 的 sequential 對 parallel）。

    uv run python scripts/bench_mcp.py --rounds 30 --out $T/x7a.json
    uv run python scripts/bench_mcp.py --rounds 30 --targets proxy,direct --remote $GC_BENCH_REMOTE

表一（量測用的小 server，experiments/X7a_mcp_parallel/bench_server.py）：
  每一輪對每個 target、每個工具（wait、cpu）各跑一批「依序」和一批「平行」（同一個 Client 用
  asyncio.gather 同時發 --calls 個呼叫），依序與平行的先後每輪交換；第 0 輪是暖機，不算。
  inproc  主 server（build_main，含稽核）掛上小 server，Client 在同一個程序用記憶體內連線
  http    同一個主 server 在子程序用 `python -m groundedcoach.mcp --transport http` 開在本機
  proxy   同程序的主 server 用 fastmcp proxy 掛上別台的小 server（--remote）
  direct  Client 直接連別台的小 server（--remote）
表二（真的流程，--pipeline-jobs 個工作 × 兩種模式，第 0 個暖機）：Client(build_main()) 跑
  agents/stations/ 的站；記每個工作的總時間與每站毫秒，標明決策模型用哪一家（假模型標 FAKE）。

量不到的格子（沒給 --remote、還沒有站…）照樣列出，寫 not measured 加原因，結束碼仍是 0。
--remote 的 bearer token 從環境變數 GC_BENCH_TOKEN 讀（--token-env 可換名字），不印、不寫進 JSON；
JSON 也不記 --remote 的網址（主機名不進 repo）。

結束碼：0 量完；1 量測時有呼叫或工作失敗、或超過 --max-seconds；2 參數錯誤；
130 被中斷（Ctrl-C、SIGTERM、SIGHUP；自己開的子程序會先收掉）。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import importlib.metadata
import json
import os
import platform
import secrets
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
BENCH_SERVER = REPO / "experiments" / "X7a_mcp_parallel" / "bench_server.py"

TARGETS = ("inproc", "http", "proxy", "direct")
REMOTE_TARGETS = ("proxy", "direct")
TOOLS = ("wait", "cpu")
MODES = ("sequential", "parallel")
PIPELINE_MODES = ("sequential", "parallel")
TARGET_PATHS = {
    "inproc": "client → main server (in-memory transport, same process) → mounted bench server",
    "http": "client → HTTP on 127.0.0.1 → main server (child process) → mounted bench server",
    "proxy": (
        "client → main server (same process) → D1g remote mount (GC_MCP_REMOTE_BENCH: fastmcp "
        "proxy, new backend connection per request) → HTTP → remote bench server"
    ),
    "direct": "client → HTTP → remote bench server",
}
CALL_TIMEOUT_S = 60.0
# cpu 工具每次的圈數：Mac mini M4 的效能核單獨跑約 100 毫秒（12/11 量）。各 target、各次重跑用同一個數。
DEFAULT_CPU_ITERS = 1_200_000
READY_TIMEOUT_S = 30.0
# 表二要量的是真的流程：D1f 的分析站（骨架與計次、Form Judge）不在就不是，寫 not measured。
# main 先有了 45_rest、50_coach 這些後段的站，但沒有前段時它們一跑就 failed，整個工作只剩
# 90_retention 0 毫秒，數字沒有意義。
PIPELINE_REQUIRED_STATIONS = ("vision", "judge")
STATION_FAILED = ("failed", "timeout")


class UsageError(Exception):
    """參數有問題，還沒開始量（結束碼 2）。"""


class DeadlineExceeded(Exception):
    """整次量測超過 --max-seconds（和量測裡面某個呼叫自己逾時分開）。"""


@dataclass
class Options:
    rounds: int = 30
    targets: tuple[str, ...] = TARGETS
    remote: str | None = None
    token_env: str = "GC_BENCH_TOKEN"
    calls: int = 4
    wait_ms: float = 100.0
    cpu_iters: int = DEFAULT_CPU_ITERS
    pipeline_jobs: int = 10
    pipeline_video: str | None = None
    pipeline_exercise: str = "bicep_curl"
    pipeline_user: str = "x7a-bench"
    machine: str | None = None
    remote_machine: str | None = None
    network: str | None = None
    max_seconds: float = 1800.0
    summarize: Path | None = None  # --summarize：只重印原始 JSON 的表
    pipeline_required: tuple[str, ...] = PIPELINE_REQUIRED_STATIONS  # 測試的假站換成 ()
    # 測試用：換掉站與子 server 的資料夾（None＝產品預設）
    stations_dir: Path | None = None
    pipeline_servers_dir: Path | None = None


@dataclass
class Target:
    name: str
    client: Any  # fastmcp.Client（已連線）
    prefix: str  # 工具名前綴：主 server 掛載後是 "bench_"，直連小 server 是 ""


@dataclass
class Workspace:
    """這次量測自己建的暫存資料夾與子程序；結束時只清自己的。"""

    root: Path
    procs: list[subprocess.Popen] = field(default_factory=list)

    @property
    def servers_dir(self) -> Path:
        d = self.root / "servers"
        if not d.exists():
            d.mkdir()
            shutil.copy(BENCH_SERVER, d / "bench.py")
        return d

    @property
    def empty_servers_dir(self) -> Path:
        d = self.root / "servers-empty"
        d.mkdir(exist_ok=True)
        return d

    @property
    def runs_dir(self) -> Path:
        d = self.root / "runs"
        d.mkdir(exist_ok=True)
        return d


# ---- 環境資訊 -------------------------------------------------------------------------


def _git(*args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def commit_label() -> str:
    """短 SHA；已追蹤的檔有沒提交的改動時加 +dirty（新產生、還沒追蹤的結果檔不算）。"""
    sha = _git("rev-parse", "--short", "HEAD") or "unknown"
    return sha + ("+dirty" if _git("status", "--porcelain", "--untracked-files=no") else "")


def machine_label() -> str:
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=10
            )
            model = r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            model = ""
        return f"{model} macOS {platform.mac_ver()[0]} {platform.machine()}".strip()
    return f"{platform.system()} {platform.release()} {platform.machine()}"


def _version(pkg: str) -> str:
    try:
        return importlib.metadata.version(pkg)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


def environment(opts: Options) -> dict[str, Any]:
    return {
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "commit": commit_label(),
        "machine": opts.machine or machine_label(),
        "remote_machine": opts.remote_machine if opts.remote else None,
        "network": opts.network,
        "python": platform.python_version(),
        "fastmcp": _version("fastmcp"),
        "mcp": _version("mcp"),
        "remote_given": opts.remote is not None,
        "cpu_count": os.cpu_count(),
        "load_avg_1_5_15": [round(x, 2) for x in os.getloadavg()],
    }


# ---- 統計 -----------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float:
    """線性內插的分位數（q 在 0–100）；和 numpy.percentile 預設相同。"""
    if not values:
        raise ValueError("沒有樣本")
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q / 100
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def describe(values: list[float]) -> dict[str, float | int]:
    return {
        "n": len(values),
        "p50_ms": round(statistics.median(values), 2),
        "p95_ms": round(percentile(values, 95), 2),
        "min_ms": round(min(values), 2),
        "max_ms": round(max(values), 2),
    }


# ---- 表一：連線方式 ---------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _client(transport: Any, token: str | None = None) -> Any:
    from fastmcp import Client

    return Client(transport, auth=token, cache=False, timeout=CALL_TIMEOUT_S)


def _bench_main(ws: Workspace, servers_dir: Path) -> Any:
    from groundedcoach.mcp.main import build_main
    from groundedcoach.mcp.settings import McpSettings

    return build_main(settings=McpSettings(servers_dir=servers_dir, runs_dir=ws.runs_dir))


@contextlib.contextmanager
def _environ(values: dict[str, str]):
    """暫時設環境變數，離開時照原樣放回（原本沒有的就拿掉）。"""
    before = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def proxy_main(ws: Workspace, remote: str, token: str) -> Any:
    """同程序的主 server，用 D1g 的遠端掛載把別台的小 server 掛在 namespace bench。

    走產品的路：設 GC_MCP_REMOTE_BENCH（網址）與 GC_MCP_REMOTE_BENCH_TOKEN，build_main() 的
    groundedcoach.mcp.remote 安裝點照順序掛上（在稽核與唯讀守門之前），不自己另接 proxy。
    D1g 的 proxy 每個請求都開一條新的後端連線（fastmcp 4.0.3 預設），所以要和 direct 分開列。
    環境變數只在建 server 的這一下設，建完放回原樣（JSON 與畫面都不記網址與 token）。
    """
    with _environ({"GC_MCP_REMOTE_BENCH": remote, "GC_MCP_REMOTE_BENCH_TOKEN": token}):
        return _bench_main(ws, ws.empty_servers_dir)


async def _probe(url: str, token: str) -> None:
    async with _client(url, token) as c:
        await c.list_tools()


async def _wait_ready(proc: subprocess.Popen, url: str, token: str, log: Path) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    last: Exception | None = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = log.read_text(errors="replace")[-2000:]
            raise RuntimeError(f"本機 HTTP 主 server 提早結束（rc={proc.returncode}）：\n{tail}")
        try:
            remaining = max(0.1, deadline - time.monotonic())
            await asyncio.wait_for(_probe(url, token), timeout=remaining)
            return
        except Exception as e:  # noqa: BLE001 — 還沒起來，繼續等
            last = e
            await asyncio.sleep(0.2)
    raise RuntimeError(f"本機 HTTP 主 server {READY_TIMEOUT_S:g} 秒內沒起來：{last!r}")


async def start_http_main(ws: Workspace) -> tuple[str, str]:
    """子程序跑 `python -m groundedcoach.mcp --transport http`，只聽 127.0.0.1。回 (url, token)。

    token 是這次量測產生的隨機值，經環境變數 GC_MCP_TOKEN 給子程序（D1g 合併後 HTTP 一定要）。
    """
    port = _free_port()
    token = secrets.token_urlsafe(32)
    env = {
        **os.environ,
        "GC_MCP_SERVERS_DIR": str(ws.servers_dir),
        "GC_RUNS_DIR": str(ws.runs_dir),
        "GC_MCP_TOKEN": token,
    }
    log = ws.root / "http_main.log"
    with log.open("wb") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-m", "groundedcoach.mcp", "--transport", "http"]
            + ["--host", "127.0.0.1", "--port", str(port)],
            cwd=REPO,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
        )
    ws.procs.append(proc)
    url = f"http://127.0.0.1:{port}/mcp"
    await _wait_ready(proc, url, token, log)
    return url, token


async def open_targets(
    stack: contextlib.AsyncExitStack, ws: Workspace, opts: Options, token: str | None
) -> tuple[dict[str, Target], dict[str, str]]:
    """連上每個要量的 target；量不到的回原因。"""
    targets: dict[str, Target] = {}
    skipped: dict[str, str] = {}
    for name in opts.targets:
        if name in REMOTE_TARGETS and not opts.remote:
            skipped[name] = (
                "no --remote given: needs the bench server running on a second machine "
                "(see experiments/X7a_mcp_parallel/README.md)"
            )
            continue
        if name == "inproc":
            client = _client(_bench_main(ws, ws.servers_dir))
            prefix = "bench_"
        elif name == "http":
            url, http_token = await start_http_main(ws)
            client = _client(url, http_token)
            prefix = "bench_"
        elif name == "proxy":
            if opts.remote is None or token is None:  # bench() 已經擋過；讓型別檢查看得懂
                raise UsageError("proxy 需要 --remote 與 token")
            client = _client(proxy_main(ws, opts.remote, token))
            prefix = "bench_"
        else:  # direct
            client = _client(opts.remote, token)
            prefix = ""
        await stack.enter_async_context(client)
        tools = {t.name for t in await client.list_tools()}
        missing = [prefix + t for t in TOOLS if prefix + t not in tools]
        if missing:
            raise RuntimeError(f"{name}: 找不到工具 {missing}（看到 {sorted(tools)}）")
        targets[name] = Target(name, client, prefix)
    return targets, skipped


async def _call(client: Any, tool: str, args: dict[str, Any]) -> dict[str, float]:
    t0 = time.perf_counter()
    result = await client.call_tool(tool, args, timeout=CALL_TIMEOUT_S)
    call_ms = (time.perf_counter() - t0) * 1000
    data = result.structured_content or {}
    if not isinstance(data.get("ms"), (int, float)):
        raise RuntimeError(f"{tool} 的回傳沒有 ms（structured_content={data!r}）")
    return {"call_ms": round(call_ms, 3), "tool_ms": float(data["ms"])}


async def run_batch(target: Target, tool: str, mode: str, calls: int, args: dict) -> dict:
    """一批：同一個工具呼叫 calls 次，依序或同時；回整批牆上時間與每個呼叫的毫秒。"""
    name = target.prefix + tool
    t0 = time.perf_counter()
    if mode == "sequential":
        results = [await _call(target.client, name, args) for _ in range(calls)]
    else:
        results = await asyncio.gather(*(_call(target.client, name, args) for _ in range(calls)))
    wall_ms = (time.perf_counter() - t0) * 1000
    return {
        "wall_ms": round(wall_ms, 3),
        "call_ms": [r["call_ms"] for r in results],
        "tool_ms": [r["tool_ms"] for r in results],
    }


def mode_order(round_no: int) -> tuple[str, str]:
    """依序與平行交錯：偶數輪先依序，奇數輪先平行。"""
    return MODES if round_no % 2 == 0 else MODES[::-1]


async def bench_targets(targets: dict[str, Target], opts: Options) -> list[dict]:
    work: dict[str, dict[str, Any]] = {
        "wait": {"ms": opts.wait_ms},
        "cpu": {"iters": opts.cpu_iters},
    }
    samples: list[dict] = []
    for r in range(opts.rounds + 1):  # 第 0 輪暖機
        for target in targets.values():
            for tool in TOOLS:
                for mode in mode_order(r):
                    batch = await run_batch(target, tool, mode, opts.calls, work[tool])
                    samples.append(
                        {
                            "round": r,
                            "warmup": r == 0,
                            "target": target.name,
                            "tool": tool,
                            "mode": mode,
                            **batch,
                        }
                    )
        if r == 0 or r % 10 == 0:
            print(f"x7a: round {r}/{opts.rounds} done", file=sys.stderr, flush=True)
    return samples


def summarize_table1(samples: list[dict], opts: Options, skipped: dict[str, str]) -> list[dict]:
    rows: list[dict] = []
    for target in opts.targets:
        if target in skipped:
            rows.append({"target": target, "not_measured": skipped[target]})
            continue
        for tool in TOOLS:
            p50: dict[str, float] = {}
            for mode in MODES:
                batches = [
                    s
                    for s in samples
                    if not s["warmup"]
                    and s["target"] == target
                    and s["tool"] == tool
                    and s["mode"] == mode
                ]
                stats = describe([b["wall_ms"] for b in batches])
                p50[mode] = stats["p50_ms"]
                row = {
                    "target": target,
                    "tool": tool,
                    "mode": mode,
                    **stats,
                    "tool_ms_p50": round(
                        statistics.median(x for b in batches for x in b["tool_ms"]), 2
                    ),
                }
                if mode == "sequential":
                    row["overhead_per_call_p50_ms"] = round(
                        statistics.median(overhead_per_call(b) for b in batches), 2
                    )
                else:
                    row["concurrency_p50"] = round(
                        statistics.median(concurrency(b) for b in batches), 2
                    )
                rows.append(row)
            rows[-1]["speedup"] = round(p50["sequential"] / p50["parallel"], 2)
    return rows


def concurrency(batch: dict) -> float:
    """平行的一批：工具時間總和 ÷ 整批時間。接近呼叫數＝真的同時在跑；接近 1＝其實一個接一個。"""
    return sum(batch["tool_ms"]) / batch["wall_ms"]


def overhead_per_call(batch: dict) -> float:
    """依序的一批：整批時間減掉工具自己量到的時間，平均到每個呼叫（連線、協定、稽核的成本）。"""
    return (batch["wall_ms"] - sum(batch["tool_ms"])) / len(batch["tool_ms"])


# ---- 表二：真的流程 ---------------------------------------------------------------------


def judge_label() -> str:
    """決策模型用哪一家；假模型標 FAKE。"""
    try:
        from groundedcoach.judge.settings import load_judge_settings

        provider = load_judge_settings().provider
    except Exception as e:  # noqa: BLE001 — 讀不到設定就照實寫
        return f"unknown ({type(e).__name__})"
    return "FAKE (fake provider)" if provider == "fake" else provider


async def bench_pipeline(ws: Workspace, opts: Options) -> dict:
    from fastmcp import Client

    from groundedcoach.agents import JobContext, McpCaller, job_state, load_stations, run_stations
    from groundedcoach.mcp.main import build_main
    from groundedcoach.mcp.settings import McpSettings

    if opts.pipeline_jobs <= 0:
        return {"not_measured": "--pipeline-jobs 0"}
    stations = load_stations(opts.stations_dir)
    names = [ls.name for ls in stations]
    missing = [n for n in opts.pipeline_required if n not in names]
    if not stations or missing:
        return {
            "not_measured": (
                "the real pipeline is not in src/groundedcoach/agents/stations/ yet: "
                f"no {' / '.join(missing) or 'stations'} station (D1f / ROY-633 adds them); "
                f"stations found: {', '.join(names) or 'none'}"
            )
        }
    if "vision" in opts.pipeline_required and not opts.pipeline_video:
        return {"not_measured": "no --pipeline-video given (the vision station needs a video)"}
    settings_kwargs: dict[str, Any] = {"runs_dir": ws.runs_dir}
    if opts.pipeline_servers_dir is not None:
        settings_kwargs["servers_dir"] = opts.pipeline_servers_dir
    main = build_main(settings=McpSettings(**settings_kwargs))
    jobs: list[dict] = []
    async with Client(main, cache=False, timeout=CALL_TIMEOUT_S) as client:
        for i in range(opts.pipeline_jobs + 1):  # 第 0 個工作暖機
            for mode in PIPELINE_MODES if i % 2 == 0 else PIPELINE_MODES[::-1]:
                job_id = f"x7a-{mode}-{i}-{uuid.uuid4().hex[:6]}"
                ctx = JobContext(
                    job_id=job_id,
                    user_id=opts.pipeline_user,
                    exercise=opts.pipeline_exercise,
                    video_ref=opts.pipeline_video,
                    mcp=McpCaller(client, job_id=job_id),
                )
                t0 = time.perf_counter()
                records = await run_stations(ctx, stations_dir=opts.stations_dir, mode=mode)
                wall_ms = (time.perf_counter() - t0) * 1000
                jobs.append(
                    {
                        "index": i,
                        "warmup": i == 0,
                        "mode": mode,
                        "state": job_state(records),
                        # 非必要的站 failed 時工作照樣 done，但那樣的時間不是整條流程：另記、不算進表
                        "failed_stations": [r.name for r in records if r.status in STATION_FAILED],
                        "wall_ms": round(wall_ms, 3),
                        "stations": [
                            {"name": r.name, "stage": r.stage, "status": r.status, "ms": r.ms}
                            for r in records
                        ],
                    }
                )
    return {"judge": judge_label(), "jobs": jobs, "rows": summarize_table2(jobs)}


def job_ok(job: dict) -> bool:
    """工作 done，而且沒有任何一站 failed 或 timeout（舊的原始檔沒有 failed_stations 欄）。"""
    return job["state"] == "done" and not job.get("failed_stations")


def summarize_table2(jobs: list[dict]) -> list[dict]:
    rows = []
    for mode in PIPELINE_MODES:
        measured = [j for j in jobs if not j["warmup"] and j["mode"] == mode]
        ok = [j for j in measured if job_ok(j)]
        row: dict[str, Any] = {"mode": mode, "jobs_ok": len(ok), "jobs": len(measured)}
        if ok:
            row["wall"] = describe([j["wall_ms"] for j in ok])
            names = list(dict.fromkeys(s["name"] for j in ok for s in j["stations"]))
            row["stations"] = {}
            for name in names:
                values = [
                    s["ms"]
                    for j in ok
                    for s in j["stations"]
                    if s["name"] == name and s["ms"] is not None and s["status"] == "done"
                ]
                row["stations"][name] = describe(values) if values else {"n": 0}
        rows.append(row)
    return rows


# ---- 輸出 -----------------------------------------------------------------------------


def format_table1(rows: list[dict], opts: Options) -> str:
    lines = [
        f"Table 1: {opts.calls} calls per batch; wait={opts.wait_ms:g} ms, "
        f"cpu={opts.cpu_iters:,} iterations per call; batch wall time",
        "",
        "| Target | Tool | Mode | n | p50 (ms) | p95 (ms) | Tool time per call, p50 (ms) "
        "| Overhead per call, p50 (ms) | Concurrency (sum of tool times / batch), p50 "
        "| Speed-up (seq p50 / par p50) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        if "not_measured" in row:
            lines.append(
                f"| {row['target']} | — | — | 0 | not measured | not measured | not measured | "
                f"not measured | not measured | {row['not_measured']} |"
            )
            continue
        overhead = (
            f"{row['overhead_per_call_p50_ms']:.1f}" if "overhead_per_call_p50_ms" in row else ""
        )
        conc = f"{row['concurrency_p50']:.2f}" if "concurrency_p50" in row else ""
        speedup = f"{row['speedup']:.2f}×" if "speedup" in row else ""
        lines.append(
            f"| {row['target']} | {row['tool']} | {row['mode']} | {row['n']} | "
            f"{row['p50_ms']:.1f} | {row['p95_ms']:.1f} | {row['tool_ms_p50']:.1f} | {overhead} | "
            f"{conc} | {speedup} |"
        )
    return "\n".join(lines)


def format_table2(result: dict) -> str:
    if "not_measured" in result:
        return f"Table 2 (pipeline): not measured: {result['not_measured']}"
    lines = [
        f"Table 2 (pipeline): decision model = {result['judge']}",
        "",
        "| Mode | Jobs ok / n | Job p50 (ms) | Job p95 (ms) | Per-station p50 (ms) |",
        "|---|---|---|---|---|",
    ]
    for row in result["rows"]:
        if "wall" not in row:
            lines.append(f"| {row['mode']} | {row['jobs_ok']}/{row['jobs']} | — | — | — |")
            continue
        per_station = ", ".join(
            f"{name} {s['p50_ms']:.0f} (n={s['n']})" if s["n"] else f"{name} not run"
            for name, s in row["stations"].items()
        )
        lines.append(
            f"| {row['mode']} | {row['jobs_ok']}/{row['jobs']} | {row['wall']['p50_ms']:.1f} | "
            f"{row['wall']['p95_ms']:.1f} | {per_station} |"
        )
    return "\n".join(lines)


# ---- 主流程 ---------------------------------------------------------------------------


def stop_children(procs: list[subprocess.Popen]) -> None:
    """只停自己開的子程序；一個停不掉也繼續收下一個，不蓋掉原本的錯誤。"""
    for proc in procs:
        if proc.poll() is not None:
            continue
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                print(f"bench_mcp: 子程序 pid={proc.pid} 停不下來", file=sys.stderr)


async def run_with_deadline(opts: Options) -> dict:
    """整次量測的時間上限：到了就取消（bench 的 finally 照樣收子程序），丟 DeadlineExceeded。

    不用 asyncio.wait_for：Python 3.11 起它的逾時就是內建 TimeoutError，量測裡某個呼叫自己
    逾時也是 TimeoutError，兩種會被當成同一件事。
    """
    task = asyncio.ensure_future(bench(opts))
    done, _ = await asyncio.wait({task}, timeout=opts.max_seconds)
    if task in done:
        return task.result()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    raise DeadlineExceeded(f"超過 --max-seconds {opts.max_seconds:g} 秒，停止")


def _interrupt(signum: int, _frame: Any) -> None:
    # SIGTERM 的預設處理不跑 finally：改成丟 KeyboardInterrupt，asyncio.run 會取消工作、收子程序
    raise KeyboardInterrupt(f"signal {signum}")


async def bench(opts: Options) -> dict:
    token = os.environ.get(opts.token_env) if opts.remote else None
    if opts.remote and any(t in REMOTE_TARGETS for t in opts.targets) and not token:
        raise UsageError(f"--remote 需要環境變數 {opts.token_env}（遠端小 server 的 bearer token）")
    env = environment(opts)  # 開始量之前的負載
    ws = Workspace(Path(tempfile.mkdtemp(prefix="x7a-bench-")))
    try:
        async with contextlib.AsyncExitStack() as stack:
            targets, skipped = await open_targets(stack, ws, opts, token)
            samples = await bench_targets(targets, opts)
        pipeline = await bench_pipeline(ws, opts)
    finally:
        stop_children(ws.procs)
        shutil.rmtree(ws.root, ignore_errors=True)
    env["load_avg_end"] = [round(x, 2) for x in os.getloadavg()]
    return {
        "env": env,
        "params": {
            "rounds": opts.rounds,
            "warmup_rounds": 1,
            "calls_per_batch": opts.calls,
            "wait_ms": opts.wait_ms,
            "cpu_iters": opts.cpu_iters,
            "targets": list(opts.targets),
            "target_paths": {t: TARGET_PATHS[t] for t in opts.targets},
            "pipeline_jobs": opts.pipeline_jobs,
            "pipeline_exercise": opts.pipeline_exercise,
        },
        "table1": summarize_table1(samples, opts, skipped),
        "table2": {k: v for k, v in pipeline.items() if k != "jobs"},
        "raw": {"table1_samples": samples, "table2_jobs": pipeline.get("jobs", [])},
    }


def _parse_targets(raw: str) -> tuple[str, ...]:
    names = tuple(dict.fromkeys(t.strip() for t in raw.split(",") if t.strip()))
    bad = [t for t in names if t not in TARGETS]
    if not names or bad:
        raise UsageError(f"--targets 只能是 {','.join(TARGETS)} 的組合，拿到 {raw!r}")
    return names


def parse_args(argv: list[str] | None) -> tuple[Options, Path | None]:
    ap = argparse.ArgumentParser(
        prog="scripts/bench_mcp.py", description=(__doc__ or "").splitlines()[0]
    )
    ap.add_argument("--rounds", type=int, default=30, help="量幾輪（不含 1 輪暖機；預設 30）")
    ap.add_argument("--targets", default=",".join(TARGETS), help="逗號分隔；預設四種都量")
    ap.add_argument(
        "--remote",
        default=os.environ.get("GC_BENCH_REMOTE"),
        help="別台小 server 的 MCP 網址（預設 GC_BENCH_REMOTE）",
    )
    ap.add_argument(
        "--token-env",
        default="GC_BENCH_TOKEN",
        help="放遠端 bearer token 的環境變數名（預設 GC_BENCH_TOKEN）",
    )
    ap.add_argument("--calls", type=int, default=4, help="每批幾個呼叫（預設 4）")
    ap.add_argument("--wait-ms", type=float, default=100.0, help="wait 工具每次等幾毫秒")
    ap.add_argument(
        "--cpu-iters",
        type=int,
        default=DEFAULT_CPU_ITERS,
        help=f"cpu 工具每次跑幾圈（預設 {DEFAULT_CPU_ITERS:,}，M4 效能核約 100 毫秒）",
    )
    ap.add_argument(
        "--pipeline-jobs",
        type=int,
        default=10,
        help="表二每種模式跑幾個工作（不含 1 個暖機；0＝不跑；預設 10）",
    )
    ap.add_argument("--pipeline-video", help="表二的影片（工作的 video_ref）")
    ap.add_argument("--pipeline-exercise", default="bicep_curl", help="表二的動作 id")
    ap.add_argument("--machine", help="本機的機器欄（預設自動）")
    ap.add_argument("--remote-machine", help="別台的機器欄，例 'Raspberry Pi 5 8GB'")
    ap.add_argument("--network", help="網路路徑，例 'tailnet direct via tailscale serve (TLS)'")
    ap.add_argument("--max-seconds", type=float, default=1800.0, help="整次量測的上限（秒）")
    ap.add_argument("--out", type=Path, help="結果 JSON 寫到這裡")
    ap.add_argument(
        "--summarize",
        type=Path,
        metavar="RAW_JSON",
        help="不量測：用現在的程式重印一份原始 JSON 的表（核對結果頁用）",
    )
    a = ap.parse_args(argv)
    if a.rounds < 1 or a.calls < 2 or a.pipeline_jobs < 0:
        raise UsageError("--rounds 要 ≥ 1、--calls 要 ≥ 2、--pipeline-jobs 要 ≥ 0")
    if a.wait_ms <= 0 or a.cpu_iters <= 0 or a.max_seconds <= 0:
        raise UsageError("--wait-ms、--cpu-iters、--max-seconds 要大於 0")
    opts = Options(
        rounds=a.rounds,
        targets=_parse_targets(a.targets),
        remote=a.remote or None,
        token_env=a.token_env,
        calls=a.calls,
        wait_ms=a.wait_ms,
        cpu_iters=a.cpu_iters,
        pipeline_jobs=a.pipeline_jobs,
        pipeline_video=a.pipeline_video,
        pipeline_exercise=a.pipeline_exercise,
        machine=a.machine,
        remote_machine=a.remote_machine,
        network=a.network,
        max_seconds=a.max_seconds,
    )
    opts.summarize = a.summarize
    return opts, a.out


def resummarize(path: Path) -> dict:
    """從原始 JSON 的每批數字重算表一、表二（不量測）。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    params = data["params"]
    opts = Options(
        rounds=params["rounds"],
        targets=tuple(params["targets"]),
        calls=params["calls_per_batch"],
        wait_ms=params["wait_ms"],
        cpu_iters=params["cpu_iters"],
    )
    skipped = {r["target"]: r["not_measured"] for r in data["table1"] if "not_measured" in r}
    table2 = dict(data["table2"])
    if data["raw"]["table2_jobs"]:
        table2["rows"] = summarize_table2(data["raw"]["table2_jobs"])
    return {
        **data,
        "opts": opts,
        "table1": summarize_table1(data["raw"]["table1_samples"], opts, skipped),
        "table2": table2,
    }


def print_result(result: dict, opts: Options) -> None:
    env = result["env"]
    print(
        f"x7a: {env['date']} commit={env['commit']} machine={env['machine']} "
        f"fastmcp={env['fastmcp']} mcp={env['mcp']} python={env['python']} "
        f"load_avg_start={env.get('load_avg_1_5_15')} load_avg_end={env.get('load_avg_end')}"
    )
    print(format_table1(result["table1"], opts))
    print()
    print(format_table2(result["table2"]))


def main(argv: list[str] | None = None) -> int:
    try:
        opts, out = parse_args(argv)
    except UsageError as e:
        print(f"bench_mcp: {e}", file=sys.stderr)
        return 2
    if opts.summarize is not None:
        try:
            result = resummarize(opts.summarize)
        except (OSError, ValueError, KeyError) as e:
            print(f"bench_mcp: 讀不了 {opts.summarize}：{type(e).__name__}: {e}", file=sys.stderr)
            return 2
        print_result(result, result["opts"])
        return 0
    sigs = [x for x in (signal.SIGTERM, getattr(signal, "SIGHUP", None)) if x is not None]
    previous = {sig: signal.signal(sig, _interrupt) for sig in sigs}
    try:
        result = asyncio.run(run_with_deadline(opts))
    except UsageError as e:
        print(f"bench_mcp: {e}", file=sys.stderr)
        return 2
    except DeadlineExceeded as e:
        print(f"bench_mcp: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt as e:
        print(f"bench_mcp: 中斷（{e}），已收掉自己開的子程序", file=sys.stderr)
        return 130
    except Exception as e:  # noqa: BLE001 — CLI 邊界：一行訊息
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"bench_mcp: FAIL {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print_result(result, opts)
    jobs = result["raw"]["table2_jobs"]
    warmup_failed = [j for j in jobs if j["warmup"] and not job_ok(j)]
    if warmup_failed:  # 暖機不進表，也不算失敗；照樣說一聲
        print(
            f"bench_mcp: note: {len(warmup_failed)} warm-up pipeline job(s) did not finish cleanly "
            "(not counted)",
            file=sys.stderr,
        )
    failed = [j for j in jobs if not j["warmup"] and not job_ok(j)]
    if failed:
        stations = sorted({n for j in failed for n in j.get("failed_stations", [])})
        print(
            f"bench_mcp: {len(failed)} pipeline job(s) did not finish cleanly "
            f"(state not done, or failed / timed-out stations: {', '.join(stations) or 'none'})",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
