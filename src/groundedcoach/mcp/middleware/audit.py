"""稽核（D1a 步驟 2）：經主 server 的每次 tool／resource／prompt 呼叫，寫一列到 runs/mcp_audit.jsonl。

裝在主 server 上，掛載的子 server 也涵蓋（名稱是掛載後的名字）；子 server 不用自己記。
欄位只增不改：期中 6 欄（ts、kind、name、args、ok、ms）＋ namespace、job_id。
  args：影像（data:image/…、base64）整個換成 <redacted:image>；
        工具 meta 帶 audit=redact_args 時只留參數鍵名。
  job_id：呼叫端用 call_tool(..., meta={"job_id": …}) 帶；沒帶就是 null。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware, MiddlewareContext

from groundedcoach.lockedfile import append_locked
from groundedcoach.mcp.main import MainState, _namespace_of_name, _namespace_of_uri

FIELDS = ("ts", "kind", "name", "args", "ok", "ms", "namespace", "job_id")
AUDIT_FILE = "mcp_audit.jsonl"
REDACTED_IMAGE = "<redacted:image>"
_IMAGE_PREFIXES = ("data:image/", "/9j/", "iVBOR")  # data URI、JPEG／PNG 的 base64 開頭


def _has_image(obj: Any) -> bool:
    if isinstance(obj, dict):
        return any(_has_image(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return any(_has_image(v) for v in obj)
    if isinstance(obj, (bytes, bytearray)):
        return True
    if isinstance(obj, str):
        return obj.startswith(_IMAGE_PREFIXES) or "base64," in obj
    return False


def _job_id(context: MiddlewareContext) -> Any:
    try:
        meta = context.fastmcp_context.request_context.meta  # type: ignore[union-attr]
    except (AttributeError, LookupError, RuntimeError):
        return None
    if isinstance(meta, dict):
        return meta.get("job_id")
    return getattr(meta, "job_id", None)


class AuditMiddleware(Middleware):
    def __init__(self, main: FastMCP, state: MainState, path: Path):
        self.main, self.state, self.path = main, state, path

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        name = context.message.name
        args: Any = dict(context.message.arguments or {})
        tool = await self.main.get_tool(name)
        if tool is not None and (tool.meta or {}).get("audit") == "redact_args":
            args = sorted(args)
        return await self._audited(context, call_next, "tool", name, args)

    async def on_read_resource(self, context: MiddlewareContext, call_next):
        return await self._audited(context, call_next, "resource", str(context.message.uri), {})

    async def on_get_prompt(self, context: MiddlewareContext, call_next):
        args = dict(context.message.arguments or {})
        return await self._audited(context, call_next, "prompt", context.message.name, args)

    async def _audited(self, context, call_next, kind: str, name: str, args: Any):
        t0 = time.perf_counter()
        ok = False
        try:
            result = await call_next(context)
            ok = not getattr(result, "is_error", False)
            return result
        finally:
            self._write(kind, name, args, ok, time.perf_counter() - t0, _job_id(context))

    def _write(self, kind: str, name: str, args: Any, ok: bool, seconds: float, job_id: Any):
        known = list(dict.fromkeys(m.namespace for m in self.state.mounts))
        namespace = (
            _namespace_of_uri(name, known)
            if kind == "resource"
            else _namespace_of_name(name, known)
        )
        row = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            "kind": kind,
            "name": name,
            "args": REDACTED_IMAGE if _has_image(args) else args,
            "ok": ok,
            "ms": round(seconds * 1000, 2),
            "namespace": namespace,
            "job_id": job_id,
        }
        line = json.dumps({k: row[k] for k in FIELDS}, ensure_ascii=False, default=str)
        append_locked(self.path, line + "\n")


def install(main: FastMCP, state: MainState) -> None:
    main.add_middleware(AuditMiddleware(main, state, state.settings.runs_dir / AUDIT_FILE))
