"""GET /api/exercises（動作目錄）、GET /api/exercises/{exercise_id}/standards（規則，經主 MCP）。

清單：D2c 的 list_exercises()＋每個資料夾的 catalog.json（`exercises.catalog.entries`），
每次請求重讀，加資料夾不用重開。回 `{"exercises": [...]}`。每一筆先用合約 C1c 驗過，
不合約回 500，message 指出哪個動作、哪個欄位。

standards：不直接讀 rules.json。經主 MCP（D1a 的 build_main）讀 ROY-605 的 Resource
`gc://standards/rules/{exercise}`，和總管一樣用 fastmcp.Client；回應就是 Resource 的內容。
動作 id 先比對清單，不在清單裡（含 `..` 這類路徑）就 404，不讀任何檔、不呼叫 MCP。
主 MCP 在第一次讀 standards 時才建，稽核寫到 API 的 runs_dir。standards 子 server 讀
GC_EXERCISES_DIR；和 API 的 exercises_dir 不同時回 500，不拿別的資料夾的規則。
主 MCP 建不起來、或 standards 只有 D1c 假站頂著（沒掛真的子 server）：回 500，
不回假站的範例規則；建不起來的細節（可能帶主機路徑）只寫 server 的 stderr。
讀不出來（規則檔不合格等）回 500，message 是 MCP 回的一行原因。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from fastmcp import Client, FastMCP
from mcp import MCPError
from mcp.types import TextResourceContents
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.config import load_settings
from groundedcoach.contracts import SchemaNotFound
from groundedcoach.errors import GCError
from groundedcoach.exercises import catalog, list_exercises
from groundedcoach.mcp.main import build_main, get_state
from groundedcoach.mcp.settings import McpSettings
from groundedcoach.mcp.stubs import STUB_SOURCE

NAMESPACE = "standards"
RULES_URI = "gc://standards/rules/{exercise}"


def _main_mcp(app: Starlette) -> FastMCP:
    main = getattr(app.state, "exercises_mcp", None)
    if main is None:
        try:
            main = build_main(settings=McpSettings(runs_dir=app.state.settings.runs_dir))
        except Exception as e:  # 訊息可能帶子 server 資料夾的主機路徑，只寫 stderr
            print(f"[api] exercises: cannot build the main MCP: {e}", file=sys.stderr)
            raise GCError("main MCP failed to start (see server log)") from None
        if not any(
            m.namespace == NAMESPACE and m.source != STUB_SOURCE for m in get_state(main).mounts
        ):
            raise GCError(
                f"{NAMESPACE} sub-server is not mounted on the main MCP (only the D1c stub)"
            )
        app.state.exercises_mcp = main
    return main


async def read_rules(app: Starlette, exercise_id: str) -> Any:
    if Path(app.state.settings.exercises_dir).resolve() != load_settings().exercises_dir.resolve():
        raise GCError("API exercises_dir differs from GC_EXERCISES_DIR read by the main MCP")
    uri = RULES_URI.format(exercise=exercise_id)
    async with Client(_main_mcp(app)) as client:
        contents = await client.read_resource(uri)
    if not contents or not isinstance(contents[0], TextResourceContents):
        raise GCError(f"{uri}: expected one text resource")
    return json.loads(contents[0].text)


async def list_catalog(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    try:
        items = catalog.entries(settings.exercises_dir, settings.contracts_dir)
    except SchemaNotFound as e:  # 訊息帶 contracts 的主機路徑，只寫 stderr
        print(f"[api] exercises: {e}", file=sys.stderr)
        return error_response(500, "internal", "catalog contract schema not found (see server log)")
    except GCError as e:
        return error_response(500, "internal", str(e))
    return JSONResponse({"exercises": items})


async def get_standards(request: Request) -> JSONResponse:
    exercise_id = request.path_params["exercise_id"]
    if exercise_id not in list_exercises(request.app.state.settings.exercises_dir):
        return error_response(404, "not_found", "exercise not found")
    try:
        rules = await read_rules(request.app, exercise_id)
    except (GCError, MCPError, ValueError) as e:  # ValueError：回的不是 JSON
        return error_response(500, "internal", f"standards unavailable: {e}")
    return JSONResponse(rules)


routes = [
    Route("/api/exercises", list_catalog, methods=["GET"]),
    Route("/api/exercises/{exercise_id}/standards", get_standards, methods=["GET"]),
]
