"""GET /api/health：版本、commit、主機名、runner 種類、每個掛載 namespace 的工具數。"""

from __future__ import annotations

import functools
import importlib
import importlib.metadata
import inspect
import os
import socket
import subprocess
import sys

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.config import REPO_ROOT


@functools.cache
def package_version() -> str:
    try:
        return importlib.metadata.version("groundedcoach")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


@functools.cache
def commit() -> str:
    """GC_COMMIT 優先（部署時沒有 .git）；否則問 git；都沒有回 unknown。"""
    if os.environ.get("GC_COMMIT"):
        return os.environ["GC_COMMIT"]
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"


def _tool_name(t) -> str:
    return t if isinstance(t, str) else (t.get("name") if isinstance(t, dict) else t.name)


async def namespace_tool_counts() -> dict[str, int]:
    """照 D1a 的介面數：servers/<ns>.py 的 NAMESPACE＋list_components(main) 的 tools。

    主 MCP server（groundedcoach.mcp.main）還不存在時回 {}：沒有掛載任何 namespace。
    """
    try:
        main_mod = importlib.import_module("groundedcoach.mcp.main")
        servers = importlib.import_module("groundedcoach.mcp.servers")
    except ImportError:
        return {}
    try:
        main = main_mod.build_main()
        comps = main_mod.list_components(main)
        if inspect.isawaitable(comps):
            comps = await comps
        namespaces = sorted(_namespaces(servers), key=len, reverse=True)
        counts = {ns: 0 for ns in sorted(namespaces)}
        for t in comps.get("tools", []):
            name = _tool_name(t)
            ns = next((n for n in namespaces if name.startswith(n + "_")), None)
            if ns is not None:
                counts[ns] += 1
        return counts
    except Exception as e:  # 健康檢查本身不能因為 MCP 壞掉而 500
        print(f"[api] health: cannot list MCP namespaces: {e}", file=sys.stderr)
        return {}


def _namespaces(servers_pkg) -> list[str]:
    import pkgutil

    out = []
    for info in pkgutil.iter_modules(servers_pkg.__path__):
        mod = importlib.import_module(f"{servers_pkg.__name__}.{info.name}")
        ns = getattr(mod, "NAMESPACE", None)
        if isinstance(ns, str):
            out.append(ns)
    return out


async def health(request: Request):
    return JSONResponse(
        {
            "status": "ok",
            "version": package_version(),
            "commit": commit(),
            "hostname": socket.gethostname(),
            "runner": request.app.state.runner.kind,
            "namespaces": await namespace_tool_counts(),
        }
    )


routes = [Route("/api/health", health, methods=["GET"])]
