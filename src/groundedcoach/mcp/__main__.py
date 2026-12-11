"""python -m groundedcoach.mcp [--transport stdio|http] [--host H] [--port P] [--list]

stdout 只放 JSON-RPC（stdio）或 --list 的 JSON；其他訊息一律走 stderr。
結束碼：0 正常；1 啟動失敗（子 server 檔不合規則等，只印一行；GC_DEBUG=1 才印 traceback）；2 用法錯誤。
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import ipaddress
import json
import os
import sys

from groundedcoach.mcp.main import build_main, list_components
from groundedcoach.mcp.settings import DEFAULT_HOST, DEFAULT_PORT, load_mcp_settings


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m groundedcoach.mcp", description="GroundedCoach 主 MCP server"
    )
    p.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    p.add_argument("--host", help=f"HTTP 綁的位址（預設 GC_MCP_HOST，否則 {DEFAULT_HOST}）")
    p.add_argument("--port", type=int, help=f"HTTP 埠（預設 GC_MCP_PORT，否則 {DEFAULT_PORT}）")
    p.add_argument(
        "--list",
        action="store_true",
        help="印出掛載後的 tools、resources、templates、prompts（JSON）就結束",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except Exception as e:  # noqa: BLE001 — CLI 邊界：一行訊息，不印 traceback（同 cli.py）
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    overrides: dict = {"transport": args.transport}
    if args.host:
        overrides["host"] = args.host
    if args.port is not None:
        overrides["port"] = args.port
    settings = dataclasses.replace(load_mcp_settings(), **overrides)
    server = build_main(settings=settings)

    if args.list:
        components = asyncio.run(list_components(server))
        print(json.dumps(components, ensure_ascii=False, indent=2, default=str))
        return 0
    if args.transport == "stdio":
        server.run(transport="stdio", show_banner=False)
        return 0
    if server.auth is None and not _is_loopback(settings.host):
        print(
            f"GCError: 沒有設定 auth 時，HTTP 只能綁本機（127.0.0.1、::1、localhost），"
            f"拿到 {settings.host}",
            file=sys.stderr,
        )
        return 2
    server.run(transport="http", host=settings.host, port=settings.port, show_banner=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
