"""tests/agents 共用：假的 MCP server 與寫假站的工具。

假 server 是真的 FastMCP，測試用 fastmcp.Client 走 MCP 協定連它（in-memory transport，
JSON-RPC 訊息照樣經過 server 的 session），不是直接呼叫 Python 函式。
server 端記：每個工具收到幾次、同時有幾個呼叫在跑、每次呼叫的起訖時間、request meta 的 job_id。
"""

from __future__ import annotations

import asyncio
import json
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context
from fastmcp.tools import ToolResult

from groundedcoach.agents import JobContext, McpCaller, run_stations

SLEEP_S = 0.2


@dataclass
class ServerProbe:
    calls: dict[str, int] = field(default_factory=dict)
    inflight: int = 0
    max_inflight: int = 0
    spans: dict[str, tuple[float, float]] = field(default_factory=dict)  # tag → (起, 訖)
    job_ids: list[Any] = field(default_factory=list)
    received_args: list[dict[str, Any]] = field(default_factory=list)

    def hit(self, name: str, ctx: Context, args: dict[str, Any] | None = None) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1
        meta = ctx.request_context.meta or {}
        self.job_ids.append(meta.get("job_id"))
        self.received_args.append(args or {})


def make_server(probe: ServerProbe) -> FastMCP:
    srv = FastMCP("fake-groundedcoach")

    @srv.tool(annotations={"readOnlyHint": True})
    async def ping() -> str:
        """暖機用，不記數。"""
        return "pong"

    @srv.tool(annotations={"readOnlyHint": True})
    async def slow_read(ctx: Context, tag: str = "") -> dict:
        """每次睡 0.2 秒；記同時在跑的呼叫數。"""
        probe.hit("slow_read", ctx, {"tag": tag})
        probe.inflight += 1
        probe.max_inflight = max(probe.max_inflight, probe.inflight)
        t0 = time.perf_counter()
        try:
            await asyncio.sleep(SLEEP_S)
        finally:
            probe.inflight -= 1
            probe.spans[tag] = (t0, time.perf_counter())
        return {"tag": tag}

    @srv.tool(annotations={"readOnlyHint": False})
    async def write_session(ctx: Context, note: str = "") -> dict:
        probe.hit("write_session", ctx, {"note": note})
        return {"written": True}

    @srv.tool()
    async def unannotated(ctx: Context) -> str:
        probe.hit("unannotated", ctx)
        return "ran"

    @srv.tool(annotations={"readOnlyHint": True})
    async def fail_read(ctx: Context) -> str:
        probe.hit("fail_read", ctx)
        raise ToolError("fail_read always fails")

    @srv.tool(annotations={"readOnlyHint": True})
    async def echo_fail(ctx: Context, key: str) -> str:
        """錯誤訊息裡回顯參數值（期中 get_session 的 `session not found: <id>` 就是這樣）。"""
        probe.hit("echo_fail", ctx, {"key": key})
        raise ToolError(f"not found: {key}")

    @srv.tool(annotations={"readOnlyHint": True})
    async def long_job(ctx: Context) -> str:
        """中途發 MCP 進度通知 1/3、2/3、3/3。"""
        probe.hit("long_job", ctx)
        for i in range(1, 4):
            await ctx.report_progress(i, 3)
        return "done"

    @srv.tool(annotations={"readOnlyHint": True})
    async def frac_job(ctx: Context) -> str:
        """進度用小數回報（0.25／1.0），還有一則超過 total 的。"""
        probe.hit("frac_job", ctx)
        for p in (0.25, 0.5, 1.2):
            await ctx.report_progress(p, 1.0)
        return "done"

    @srv.tool(annotations={"readOnlyHint": True})
    async def stub_read(ctx: Context) -> ToolResult:
        """像 D1c 假站：回應的 meta 標 stub（ROY-727）。"""
        probe.hit("stub_read", ctx)
        return ToolResult(structured_content={"stub": "example"}, meta={"stub": True})

    @srv.resource("rules://{exercise}")
    def rules(exercise: str) -> str:
        return json.dumps({"exercise": exercise})

    @srv.resource("stubbed://{exercise}", meta={"stub": True})
    def stubbed_rules(exercise: str) -> str:
        return json.dumps({"exercise": exercise})

    @srv.prompt()
    def coach_prompt(lang: str = "en") -> str:
        return f"Coach in {lang}."

    @srv.prompt(meta={"stub": True})
    def stub_prompt() -> str:
        return "[stub] prompt"

    return srv


@pytest.fixture
def probe() -> ServerProbe:
    return ServerProbe()


@pytest.fixture
def server(probe: ServerProbe) -> FastMCP:
    return make_server(probe)


@pytest.fixture
def stations_dir(tmp_path: Path) -> Path:
    d = tmp_path / "stations"
    d.mkdir()
    return d


STATION_TEMPLATE = """
from groundedcoach.agents import Station, StationError, starts_from_session


class _S(Station):
    name = {name!r}
    display_name = {display!r}
    required = {required!r}
{extra}
    async def run(self, ctx):
{body}


station = _S()
"""


def station_source(
    name: str, body: str, *, required: bool = True, display: str | None = None, extra: str = ""
) -> str:
    return STATION_TEMPLATE.format(
        name=name,
        display=display or name.replace("_", " ").title(),
        required=required,
        extra=textwrap.indent(textwrap.dedent(extra).strip("\n"), "    ") + "\n" if extra else "",
        body=textwrap.indent(textwrap.dedent(body).strip("\n"), " " * 8),
    )


@pytest.fixture
def write_station(stations_dir: Path):
    """write_station("10_fetch.py", "await ctx.mcp.call_tool(...)", required=False)"""

    def _write(filename: str, body: str, **kw: Any) -> Path:
        name = Path(filename).stem.split("_", 1)[1]
        path = stations_dir / filename
        path.write_text(station_source(name, body, **kw), encoding="utf-8")
        return path

    return _write


@dataclass
class JobRun:
    records: list
    events: list[dict]
    elapsed_ms: float
    ctx: JobContext
    cancelled: bool = False  # run_stations 有把取消往外丟


@pytest.fixture
def run_job(server: FastMCP, stations_dir: Path):
    """開一個 fastmcp.Client 連假 server，暖機後計時跑 run_stations。"""

    def _run(
        *,
        mode: str | None,
        options: dict | None = None,
        job_id: str = "job-test-1",
        cancel_after_s: float | None = None,
        cancel_times: int = 1,
        anyio_deadline_s: float | None = None,
        linger_s: float = 0.0,
    ) -> JobRun:
        """cancel_after_s：過這麼久就取消整個 run_stations（模擬工作被中斷）；cancel_times＝2 時
        隔 0.05 秒再取消一次（收尾時又被取消）。anyio_deadline_s：改用 anyio 的 cancel scope 取消，
        它在每個 await 都會重新取消（Starlette／FastAPI 底下就是這樣）。
        linger_s：run_stations 回來後再多等一下才關連線（看逾時後還在跑的站會不會再發事件）。"""

        async def main() -> JobRun:
            async with Client(server) as client:
                # 第一個呼叫要載模組、建 session，不算進總管的計時
                await client.list_tools()
                await client.call_tool("ping", {})
                ctx = JobContext(
                    job_id=job_id,
                    user_id="u-test",
                    exercise="bicep_curl",
                    options=options or {},
                    mcp=McpCaller(client, job_id=job_id),
                )
                seen: list[dict] = []
                t0 = time.perf_counter()

                async def go() -> list:
                    return await run_stations(
                        ctx, stations_dir=stations_dir, mode=mode, on_event=seen.append
                    )

                cancelled = False
                records: list = []
                if anyio_deadline_s is not None:
                    with anyio.move_on_after(anyio_deadline_s) as scope:
                        records = await go()
                    cancelled = scope.cancelled_caught
                else:
                    task = asyncio.create_task(go())
                    if cancel_after_s is not None:
                        await asyncio.sleep(cancel_after_s)
                        for i in range(cancel_times):
                            if i:
                                await asyncio.sleep(0.05)
                            task.cancel()
                    try:
                        records = await task
                    except asyncio.CancelledError:
                        cancelled = True
                elapsed = (time.perf_counter() - t0) * 1000
                await asyncio.sleep(linger_s)
                return JobRun(
                    records=records, events=seen, elapsed_ms=elapsed, ctx=ctx, cancelled=cancelled
                )

        return asyncio.run(main())

    return _run
