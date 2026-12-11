"""組 Starlette app：掃描端點檔、裝掛點、啟動時把中斷的 job 標失敗。

加端點只加檔：`api/routes/<名>.py` 要有 `routes`（Route 或 WebSocketRoute 的清單），
app 建立時依檔名順序註冊。端點從 `request.app.state` 拿 settings、jobs（JobStore）、
runner、tasks。

預先登記的掛點（模組存在才載入，各自提供 `install(app)`；選填 `lifespan(app)`，
回 async context manager，跟著 app 一起開關）：
  groundedcoach.api.security  C 區塊 D7a1：示範碼、限流、上傳大小上限
  groundedcoach.mcp.http      D1g：把 /mcp 掛進同一個 app
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import importlib.util
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import BaseRoute

from groundedcoach.api import routes as routes_pkg
from groundedcoach.api.jobs import REPORT_STORE_MODULE, JobStore, ReportStore, Runner, make_runner
from groundedcoach.api.settings import ApiSettings
from groundedcoach.errors import GCError

SECURITY_HOOK = "groundedcoach.api.security"
HOOKS = (SECURITY_HOOK, "groundedcoach.mcp.http")
DEFAULT_ROUTES_DIR = Path(routes_pkg.__file__).parent


def error_response(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    """合約的錯誤格式 {error:{code,message}}，message 一行。"""
    line = " ".join(str(message).split())
    return JSONResponse(
        {"error": {"code": code, "message": line}}, status_code=status, headers=headers
    )


# 代碼表正本是 contracts/src/errors.ts；表裡沒有的狀態：4xx 記 bad_request、5xx 記 internal
_HTTP_CODES = {
    400: "bad_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    413: "too_large",
    429: "rate_limited",
}


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    fallback = "internal" if exc.status_code >= 500 else "bad_request"
    code = _HTTP_CODES.get(exc.status_code, fallback)
    # 例外帶的標頭照留：405 的 Allow、守門模組 429 的 Retry-After、401 的 WWW-Authenticate
    return error_response(exc.status_code, code, exc.detail or code, headers=exc.headers)


async def _internal_error(request: Request, exc: Exception) -> JSONResponse:
    return error_response(500, "internal", type(exc).__name__)


def _find_hook(name: str) -> ModuleType | None:
    if name in sys.modules:
        return sys.modules[name]
    try:
        spec = importlib.util.find_spec(name)
    except ModuleNotFoundError:  # 上層套件不存在
        return None
    if spec is None:
        return None
    return importlib.import_module(name)  # 存在但壞掉：讓例外出去，拒絕啟動


def load_hooks(settings: ApiSettings, hook_names=HOOKS) -> list[ModuleType]:
    """守門開關：沒設 GC_API_OPEN=1 又沒有守門模組 → GCError（程序拒絕啟動）。"""
    hooks = []
    for name in hook_names:
        mod = _find_hook(name)
        if mod is not None:
            hooks.append(mod)
    if SECURITY_HOOK in hook_names and not any(h.__name__ == SECURITY_HOOK for h in hooks):
        if not settings.open:
            raise GCError(f"refusing to start: {SECURITY_HOOK} not found and GC_API_OPEN is not 1")
        print(
            f"[api] WARNING: {SECURITY_HOOK} not installed; API is open (GC_API_OPEN=1)",
            file=sys.stderr,
        )
    return hooks


def _load_route_module(path: Path, routes_dir: Path) -> ModuleType:
    if routes_dir.resolve() == DEFAULT_ROUTES_DIR.resolve():
        return importlib.import_module(f"{routes_pkg.__name__}.{path.stem}")
    mod_name = f"_gc_api_routes_{abs(hash(str(routes_dir.resolve())))}_{path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise GCError(f"cannot load route file {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def discover_routes(routes_dir: Path | None = None) -> list[BaseRoute]:
    """依檔名順序收集每個端點檔的 `routes`；沒有 `routes` 或路徑撞名 → GCError。"""
    routes_dir = Path(routes_dir or DEFAULT_ROUTES_DIR)
    found: list[BaseRoute] = []
    seen: dict[tuple[str, str], str] = {}
    for path in sorted(routes_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mod = _load_route_module(path, routes_dir)
        file_routes = getattr(mod, "routes", None)
        if not isinstance(file_routes, list | tuple):
            raise GCError(f"{path.name}: route file must define a list named `routes`")
        for r in file_routes:
            if not isinstance(r, BaseRoute):
                raise GCError(f"{path.name}: {r!r} is not a Starlette route")
            methods = sorted(getattr(r, "methods", None) or {"WS"})
            for m in methods:
                key = (m, getattr(r, "path", ""))
                if key in seen:
                    raise GCError(f"{path.name}: {m} {key[1]} already defined in {seen[key]}")
                seen[key] = path.name
            found.append(r)
    return found


def create_app(
    settings: ApiSettings,
    *,
    routes_dir: Path | None = None,
    runner: Runner | None = None,
    hook_names=HOOKS,
) -> Starlette:
    hooks = load_hooks(settings, hook_names)
    store = JobStore(settings.runs_dir, ReportStore())
    if not store.reports.available():
        print(
            f"[api] WARNING: {REPORT_STORE_MODULE} (ROY-675) not installed; "
            "finished jobs will fail with report_store_unavailable",
            file=sys.stderr,
        )
    runner = runner or make_runner(settings)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        interrupted = store.recover_interrupted()
        if interrupted:
            print(f"[api] marked {len(interrupted)} interrupted job(s) failed", file=sys.stderr)
        async with contextlib.AsyncExitStack() as stack:
            for h in hooks:
                if hasattr(h, "lifespan"):
                    await stack.enter_async_context(h.lifespan(app))
            try:
                yield
            finally:
                tasks = list(app.state.tasks)
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app = Starlette(
        routes=discover_routes(routes_dir),
        lifespan=lifespan,
        exception_handlers={HTTPException: _http_error, Exception: _internal_error},
    )
    app.state.settings = settings
    app.state.jobs = store
    app.state.runner = runner
    app.state.tasks = set()
    for h in hooks:
        h.install(app)
    return app
