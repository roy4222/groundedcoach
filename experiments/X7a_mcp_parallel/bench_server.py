"""X7a 量測用的小 MCP server（ROY-659）：一個等待型工具、一個吃 CPU 的工具。不掛進產品。

兩種用法：

1. 讓主 server 掛載：scripts/bench_mcp.py 把這個檔複製到暫存的子 server 資料夾，
   build_main() 用 namespace `bench` 掛上，工具變成 `bench_wait`、`bench_cpu`。
2. 單獨跑（跨機器那一組的另一台，例如 Pi）：

       GC_BENCH_TOKEN=<測試用隨機值> python bench_server.py --port 8790 --max-seconds 1800

   只聽本機（127.0.0.1），要 bearer token；超過 --max-seconds 自己結束。對 tailnet 開放用
   `tailscale serve`（見同資料夾的 README.md）。工具名是 `wait`、`cpu`。

只依賴 fastmcp，不 import groundedcoach：Pi 上有 fastmcp 的 venv 就能跑。

工具：
- wait(ms)：`asyncio.sleep`，不佔 CPU（不用 time.sleep：同步工具會被丟到 thread pool）。
- cpu(ms)：固定運算量的純 Python 迴圈，量在啟動時校正成單獨跑約 ms 毫秒。
  不用「忙到時間到為止」：fastmcp 4.0.3 把同步工具丟到 thread pool，幾條 thread 同時
  「忙到 100 毫秒」各自只做到一部分工作，平行看起來就會假的變快。
兩個工具都回 {"ms": 工具自己量到的毫秒}；cpu 另回 iters（做了幾圈）。
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import os
import signal
import sys
import threading
import time
from typing import Any

from fastmcp import FastMCP

NAMESPACE = "bench"
TOKEN_ENV = "GC_BENCH_TOKEN"
MIN_TOKEN_LEN = 16
DEFAULT_PORT = 8790
DEFAULT_MAX_SECONDS = 1800.0


def spin(n: int) -> int:
    """n 圈純 Python 運算；整段都拿著 GIL。"""
    x = 0
    for i in range(n):
        x = (x + i * i) % 1_000_003
    return x


def calibrate(trials: int = 5, chunk: int = 200_000) -> float:
    """每毫秒能跑幾圈（取最快的一次，避開剛啟動時的雜訊）。"""
    best = 0.0
    for _ in range(trials):
        t0 = time.perf_counter()
        spin(chunk)
        elapsed_ms = (time.perf_counter() - t0) * 1000
        best = max(best, chunk / elapsed_ms)
    return best


ITERS_PER_MS = calibrate()


def make_server(auth: Any = None) -> FastMCP:
    srv = FastMCP(NAMESPACE, auth=auth)

    @srv.tool(
        annotations={"readOnlyHint": True},
        description="Wait ms milliseconds with asyncio.sleep (no CPU). Returns the measured ms.",
    )
    async def wait(ms: float) -> dict:
        t0 = time.perf_counter()
        await asyncio.sleep(ms / 1000)
        return {"ms": round((time.perf_counter() - t0) * 1000, 3)}

    @srv.tool(
        annotations={"readOnlyHint": True},
        description=(
            "Burn a fixed amount of CPU in pure Python, calibrated at start-up to take about ms "
            "milliseconds when run alone. Sync tool: fastmcp runs it in a thread pool."
        ),
    )
    def cpu(ms: float) -> dict:
        n = int(ms * ITERS_PER_MS)
        t0 = time.perf_counter()
        spin(n)
        return {"ms": round((time.perf_counter() - t0) * 1000, 3), "iters": n}

    return srv


server = make_server()


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _stop_after(seconds: float) -> threading.Timer:
    """到時間就送 SIGTERM 給自己（uvicorn 收到會正常關閉）。"""
    timer = threading.Timer(seconds, lambda: os.kill(os.getpid(), signal.SIGTERM))
    timer.daemon = True
    timer.start()
    return timer


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="X7a bench MCP server (standalone, HTTP, loopback)")
    ap.add_argument("--host", default="127.0.0.1", help="只能是本機位址（預設 127.0.0.1）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"預設 {DEFAULT_PORT}")
    ap.add_argument(
        "--max-seconds",
        type=float,
        default=DEFAULT_MAX_SECONDS,
        help=f"跑超過這麼久就自己結束（預設 {DEFAULT_MAX_SECONDS:g}）",
    )
    args = ap.parse_args(argv)
    if not _is_loopback(args.host):
        print(f"bench_server: 只聽本機位址，拿到 {args.host}", file=sys.stderr)
        return 2
    if not args.max_seconds > 0:
        print("bench_server: --max-seconds 要大於 0", file=sys.stderr)
        return 2
    token = os.environ.get(TOKEN_ENV, "")
    if len(token) < MIN_TOKEN_LEN:
        print(f"bench_server: 要設 {TOKEN_ENV}（至少 {MIN_TOKEN_LEN} 字的隨機值）", file=sys.stderr)
        return 2

    from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

    auth = StaticTokenVerifier(tokens={token: {"client_id": "x7a-bench", "scopes": []}})
    _stop_after(args.max_seconds)
    print(
        f"bench_server: pid={os.getpid()} listen={args.host}:{args.port} "
        f"max_seconds={args.max_seconds:g} iters_per_ms={ITERS_PER_MS:.0f}",
        file=sys.stderr,
        flush=True,
    )
    make_server(auth=auth).run(transport="http", host=args.host, port=args.port, show_banner=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
