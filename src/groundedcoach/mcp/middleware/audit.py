"""稽核（D1a 步驟 2）：經主 server 的每次 tool／resource／prompt 呼叫，寫一列到 runs/mcp_audit.jsonl。

裝在主 server 上，掛載的子 server 也涵蓋（名稱是掛載後的名字）；子 server 不用自己記。
欄位只增不改：期中 6 欄（mcp_server/audit.py:13）＋ namespace、job_id。
  args：影像（data:image/…、base64）整個換成 <redacted:image>；
        工具 meta 帶 audit=redact_args 時只留參數鍵名。
  job_id：呼叫端用 call_tool(..., meta={"job_id": …}) 帶；沒帶就是 null。

job_usage（ROY-762）：讀回同一個檔，給 GET /api/jobs/{job_id}/mcp 依 namespace 分組。
job_calls（ROY-787）：同一個檔逐列讀回，給 GET /api/jobs/{job_id}/mcp/calls（參數只回鍵名）；
  即時那組（job_id＝web-<set_key>，ROY-781）也走這裡。
unassigned_calls（ROY-789）：job_id 是 null 的列（例：設定頁存 Profile 的 profile_save），最近幾列、最新的在前，
  給 GET /api/jobs/other/mcp/calls。
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from collections.abc import Sequence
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
# 主 server 掛的 7 個 namespace（mcp/servers/*.py 的 NAMESPACE），照分析流程的順序排。
# tests/api/test_mcp_usage.py 對照 build_main() 真的掛上去的清單：加 server 時這裡一起改。
NAMESPACES = ("vision", "standards", "judge", "verifier", "profile", "session", "coach")
UNKNOWN_NAMESPACE = "unknown"  # 名字對不到掛載（稽核寫 null）的呼叫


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


_NULL_JOB = re.compile(r'"job_id"\s*:\s*null')


def _job_rows(path: Path, job_id: str | None):
    """稽核檔裡這個 job 的列（照檔案順序）。檔案不存在＝沒有；讀不出來的行（寫到一半、壞掉）跳過。

    job_id 是 None：不屬於任何工作的列（job_id 是 null）。沒有這一欄的舊列只在整行都沒有 "job_id" 字樣時才算
    （預篩看字串：參數裡帶了非 null 的 "job_id" 鍵的舊列會被篩掉；現有工具沒有這個參數）。
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        # 先用字串篩，檔案累積很多工作時不用每行都解析
        if job_id is not None and job_id not in line:
            continue
        if job_id is None and '"job_id"' in line and not _NULL_JOB.search(line):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("job_id") == job_id:
            yield row


def _namespace(row: dict) -> str:
    ns = row.get("namespace")
    return ns if isinstance(ns, str) and ns else UNKNOWN_NAMESPACE


def _ms(row: dict) -> float:
    ms = row.get("ms")
    return (
        float(ms) if isinstance(ms, int | float) and not isinstance(ms, bool) and ms >= 0 else 0.0
    )


def job_usage(path: Path, job_id: str, namespaces: Sequence[str] = NAMESPACES) -> list[dict]:
    """這個 job 的 MCP 呼叫，依 namespace 分組：[{namespace, calls, failed, ms}]（合約 McpUsage）。

    namespaces 照給的順序全列，沒用到的是 0；稽核裡出現、不在清單的 namespace 照出現順序接在後面，
    namespace 是 null 的記在 unknown。別的 job、沒帶 job_id 的列不算。檔案不存在＝全 0；
    讀不出來的行（寫到一半、壞掉）跳過，不讓整個端點失敗。ms＝這組呼叫的毫秒加總。
    """
    out = {ns: {"namespace": ns, "calls": 0, "failed": 0, "ms": 0.0} for ns in namespaces}
    for row in _job_rows(path, job_id):
        ns = _namespace(row)
        agg = out.setdefault(ns, {"namespace": ns, "calls": 0, "failed": 0, "ms": 0.0})
        agg["calls"] += 1
        agg["failed"] += int(row.get("ok") is not True)
        agg["ms"] += _ms(row)
    for agg in out.values():
        agg["ms"] = round(agg["ms"], 2)
    return list(out.values())


def _arg_keys(args: Any) -> list[str]:
    """參數只留鍵名：dict 取鍵；redact_args 的工具本來就只記鍵名（list）；影像換掉的字串沒有鍵。"""
    if isinstance(args, dict):
        return [str(k) for k in args if str(k)]
    if isinstance(args, list):
        return [str(k) for k in args if isinstance(k, str) and k]
    return []


def _rep(args: Any) -> int | None:
    """參數裡的第幾下：rep（judge_ask_rep、judge_ask_live_rep）；verifier_check_rep 放在 rep_row.rep（ROY-781）。"""
    if not isinstance(args, dict):
        return None
    rep = args.get("rep")
    if rep is None and isinstance(args.get("rep_row"), dict):
        rep = args["rep_row"].get("rep")
    return rep if isinstance(rep, int) and not isinstance(rep, bool) and rep >= 1 else None


def job_calls(path: Path, job_id: str) -> list[dict]:
    """這個 job 的每一次 MCP 呼叫，照稽核檔的順序（＝結束的先後）（合約 McpCalls 的 calls，不含時間換算）。

    每列 {seq, ts, kind, name, namespace, ok, ms, arg_keys, rep}。args 的值一律不回（可能有 user_id、
    整份報告），只回鍵名；唯一例外是 rep（第幾下，整數），Judge 的列才對得到同一下的決策模型呼叫，
    即時那組（web-<set_key>）的 Verifier 列也看得出是哪一下。
    ts 照稽核原樣（UTC、只到秒、沒有時區）。kind 不是 tool／resource／prompt 的列跳過。
    """
    out: list[dict] = []
    for row in _job_rows(path, job_id):
        if (call := _call(row)) is not None:
            out.append({"seq": len(out) + 1, **call})
    return out


def unassigned_calls(path: Path, limit: int) -> list[dict]:
    """不屬於任何工作的呼叫（job_id 是 null，例：設定頁存 Profile 的 profile_save，ROY-789）：最近 limit 列。

    跟 job_calls 同一個格式、同樣只回參數鍵名；順序反過來：最新的在前，seq 1 是最新的一列（連續）。
    """
    recent: deque[dict] = deque(maxlen=max(0, limit))
    for row in _job_rows(path, None):
        if (call := _call(row)) is not None:
            recent.append(call)
    return [{"seq": i, **call} for i, call in enumerate(reversed(recent), 1)]


def _call(row: dict) -> dict | None:
    """稽核的一列 → 合約 McpCall 的欄位（不含 seq 與時間換算）；kind 不是 tool／resource／prompt 回 None。"""
    kind, name = row.get("kind"), row.get("name")
    if kind not in ("tool", "resource", "prompt") or not isinstance(name, str) or not name:
        return None
    args = row.get("args")
    return {
        "ts": row.get("ts"),
        "kind": kind,
        "name": name,
        "namespace": _namespace(row),
        "ok": row.get("ok") is True,
        "ms": round(_ms(row), 2),
        "arg_keys": _arg_keys(args),
        "rep": _rep(args),
    }
