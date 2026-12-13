"""GET /api/health：版本、commit、主機名、runner 種類、每個掛載 namespace 的工具數、要不要示範碼。"""

from __future__ import annotations

import functools
import importlib.metadata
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


async def namespace_tool_counts() -> dict[str, int]:
    """每個掛載 namespace 的工具數：照 D1a 的 build_main()＋list_components()["namespaces"]。

    不寫死模組清單：掛了哪些 namespace 全由 D1a 掃 servers/ 與各安裝點決定。
    主 MCP server（groundedcoach.mcp.main）不存在時回 {}。
    """
    try:
        from groundedcoach.mcp.main import build_main, list_components
    except ImportError:
        return {}
    try:
        comps = await list_components(build_main())
    except Exception as e:  # 健康檢查本身不能因為 MCP 壞掉而 500
        print(f"[api] health: cannot list MCP namespaces: {e}", file=sys.stderr)
        return {}
    return {ns: info["tools"] for ns, info in sorted(comps["namespaces"].items())}


def auth_mode(app) -> str:
    """要不要示範碼（ROY-784）：守門沒裝、GC_API_OPEN=1 或 GC_API_NO_CODE=1 → none；其他 → code。

    前端靠它決定設定頁要不要顯示示範碼欄位；只是提示，真正擋不擋仍由守門決定。
    """
    guard = getattr(app.state, "guard", None)
    if guard is None:
        return "none"
    return "none" if (guard.open or guard.no_code) else "code"


async def health(request: Request):
    return JSONResponse(
        {
            "status": "ok",
            "version": package_version(),
            "commit": commit(),
            "hostname": socket.gethostname(),
            "runner": request.app.state.runner.kind,
            "namespaces": await namespace_tool_counts(),
            "auth": auth_mode(request.app),
        }
    )


routes = [Route("/api/health", health, methods=["GET"])]
