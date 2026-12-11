"""站的介面、工作內容（JobContext）、MCP 呼叫器（D1d 定，其他票只實作）。

- 站：`agents/stations/<nn>_<名>.py`，模組要有 `station`，具備 `name`、`display_name`（英文，給網頁）、
  `required`、`async run(ctx)`；選填 `skip_if(ctx)`（回 True 就跳過，可同步或 async）、
  `timeout_s`（覆寫 GC_ORCH_STATION_TIMEOUT）。失敗時丟 `StationError(code, message)`。
- 站裡要呼叫 MCP 一律經 `ctx.mcp`／`ctx.mcp_readonly`（fastmcp.Client），不直接 import server 或
  store、vision（tests/agents 會檢查）。Coach 與 Verifier 只拿 `ctx.mcp_readonly`。
- 每次 MCP 呼叫自動記 kind、名稱、毫秒、成功與否、是不是假站（回應 meta 的 stub），
  記進該站的 StageRecord 並發一則 mcp_call 事件；
  參數值不進紀錄也不進事件。job_id 放在 MCP request 的 meta 帶給 server。
  例外：站的 end 發出之後（逾時或取消後還沒停的站）才回來的呼叫，不記也不發。
- 呼叫要設逾時，一律用 `call_tool(..., timeout=秒)`：逾時記 failed＋error.code＝timeout。
  站自己用 asyncio.wait_for／asyncio.timeout 包的話，呼叫器只看得到取消，會記成 cancelled。
- 站不要吞掉 CancelledError：總管取消後最多等 CANCEL_GRACE_S 秒，之後這站的事件一律丟掉。
- 「現在是哪一站」放在 contextvar：parallel 模式同時跑好幾站，共用同一個 ctx，
  ctx.progress()、ctx.substep() 與 MCP 呼叫都靠它歸到正確的站。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass, field, fields
from typing import TYPE_CHECKING, Any, Literal

from fastmcp.exceptions import ToolError
from mcp import MCPError
from mcp.types import REQUEST_TIMEOUT

from groundedcoach.agents.events import EventLog, Kind, State, make_error, ms_since, one_line
from groundedcoach.errors import GCError

if TYPE_CHECKING:
    from fastmcp import Client

logger = logging.getLogger(__name__)


class StationError(GCError):
    """站失敗時丟這個：code 是給程式和網頁對的代碼，message 是一行說明。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class ReadOnlyToolError(StationError):
    """唯讀呼叫器拒絕了沒標 readOnlyHint=True 的工具；請求沒有送出去。"""

    def __init__(self, tool: str) -> None:
        super().__init__("readonly_denied", f"tool {tool!r} is not marked readOnlyHint=True")
        self.tool = tool


@dataclass
class ToolCall:
    kind: Kind
    name: str
    ms: int
    ok: bool
    stub: bool = (
        False  # MCP 回應的 meta 標了 stub（D1c 假站）；D1e 照填 JobStatus 的 tool_calls[].stub
    )


@dataclass
class StageRecord:
    """一站跑完的紀錄。status：done｜failed｜timeout｜skipped。對外的 job_status 由 D1e 轉。"""

    name: str
    display_name: str
    stage: int
    required: bool
    status: State | Literal["pending"] = "pending"
    ms: int | None = None
    started_at: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    error: str | None = None  # 一行
    error_code: str | None = None
    progress: dict[str, Any] | None = None  # 最後一次 {current, total}
    progress_note: str | None = None
    substeps: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


CancelCode = Literal["timeout", "cancelled"]


@dataclass
class ScopeGate:
    """一站（含它的 substep）共用：總管取消這站時記原因；這站的 end 發出前關上，之後的事件一律丟掉。"""

    cancel_code: CancelCode | None = None
    closed: bool = False
    open_substeps: list[_Substep] = field(default_factory=list)

    def cancel(self, reason: CancelCode) -> None:
        self.cancel_code = reason


@dataclass
class StepScope:
    """目前這段程式屬於哪一站（或哪個 substep）；放在 contextvar，每個站的 task 各一份。"""

    events: EventLog
    record: StageRecord
    step_id: str
    step_name: str
    gate: ScopeGate = field(default_factory=ScopeGate)

    def reject_if_closed(self, what: str) -> bool:
        """這站已經結束：記一行 log、回 True，呼叫端就不發事件也不改紀錄。"""
        if self.gate.closed:
            logger.warning("站 %s 已結束（逾時或取消），丟掉晚到的 %s", self.record.name, what)
        return self.gate.closed

    def shut(self) -> None:
        """總管發這站的 end 之前呼叫：還開著的 substep 補 end（failed＋取消原因），然後關上閘門。"""
        for sub in reversed(list(self.gate.open_substeps)):
            sub.force_end(self.gate.cancel_code or "cancelled")
        self.gate.closed = True

    def progress(self, current: float, total: float, note: str | None = None) -> None:
        if self.reject_if_closed("progress 事件"):
            return
        event = self.events.emit(
            step_id=self.step_id,
            step_name=self.step_name,
            phase="progress",
            state="running",
            progress={"current": current, "total": total},
        )
        self.record.progress = dict(event["progress"])
        self.record.progress_note = note

    def mcp_call(
        self,
        kind: Kind,
        name: str,
        ms: int,
        ok: bool,
        error: dict[str, str] | None,
        stub: bool = False,
    ) -> None:
        if self.reject_if_closed("mcp_call 事件"):
            return
        self.record.tool_calls.append(ToolCall(kind=kind, name=name, ms=ms, ok=ok, stub=stub))
        self.events.emit(
            step_id=self.step_id,
            step_name=self.step_name,
            phase="mcp_call",
            state="done" if ok else "failed",
            ms=ms,
            error=error,
            kind=kind,
            name=name,
            ok=ok,
            stub=stub,
        )


def response_is_stub(result: Any) -> bool:
    """MCP 回應的 meta 有沒有標 stub＝true（D1c 假站會標）。

    工具、prompt 的結果看 .meta；resource 回的是內容清單，看每一段的 .meta。沒標或讀不到＝false。
    已知限制：呼叫失敗丟例外（例：假站擋下參數不合的呼叫）時沒有回應可讀，stub 記 false；
    要確定是不是假站，另看 list_components 裡元件的 meta.stub。
    """
    parts = result if isinstance(result, list) else [result]
    return any(
        isinstance(m := getattr(p, "meta", None), Mapping) and m.get("stub") is True for p in parts
    )


_URI_VAR = re.compile(r"\{([^}]*)\}")


def _template_pattern(template: str) -> re.Pattern[str]:
    """RFC 6570 模板轉 regex：{x} 對一段路徑，{x*}／{+x}／{/x}／{#x} 對任意長度。"""
    parts: list[str] = []
    pos = 0
    for m in _URI_VAR.finditer(template):
        parts.append(re.escape(template[pos : m.start()]))
        expr = m.group(1)
        if expr[:1] in ("?", "&"):
            parts.append(r"(?:[?&].*)?")
        elif expr.endswith("*") or expr[:1] in ("+", "/", "#"):
            parts.append(r".+")
        else:
            parts.append(r"[^/?#]+")
        pos = m.end()
    parts.append(re.escape(template[pos:]))
    return re.compile("".join(parts))


_SCOPE: ContextVar[StepScope | None] = ContextVar("groundedcoach_step_scope", default=None)


def current_scope() -> StepScope | None:
    return _SCOPE.get()


def bind_scope(scope: StepScope | None) -> Token:
    return _SCOPE.set(scope)


def _is_timeout(exc: BaseException) -> bool:
    """MCP 請求逾時（fastmcp 丟 MCPError，code -32001）或 asyncio／內建的 TimeoutError。"""
    if isinstance(exc, MCPError):
        return exc.code == REQUEST_TIMEOUT
    return isinstance(exc, (TimeoutError, asyncio.TimeoutError))


def _error_for(exc: BaseException, scope: StepScope | None = None) -> dict[str, str]:
    """MCP 呼叫失敗的事件錯誤：只放代碼與例外類別，不放訊息（訊息可能帶參數值）。

    逾時一律 code＝timeout（合約 C1）。被總管取消時，照取消原因記 timeout 或 cancelled。
    """
    if isinstance(exc, asyncio.CancelledError):
        reason = scope.gate.cancel_code if scope is not None else None
        return make_error(reason or "cancelled", "CancelledError")
    if _is_timeout(exc):
        return make_error("timeout", type(exc).__name__)
    if isinstance(exc, StationError):
        return make_error(exc.code, type(exc).__name__)
    if isinstance(exc, ToolError):
        return make_error("tool_error", type(exc).__name__)
    if isinstance(exc, MCPError):
        return make_error("mcp_error", type(exc).__name__)
    return make_error("unexpected_error", type(exc).__name__)


ProgressHandler = Callable[[float, "float | None", "str | None"], Awaitable[None]]


class McpCaller:
    """包一個已連線的 fastmcp.Client：call_tool、read_resource、get_prompt，自動計時與記錄。

    同一個 Client 可以同時發多個呼叫（parallel 模式靠這個）。Client 的開關由呼叫端負責。
    """

    def __init__(self, client: Client, *, job_id: str) -> None:
        self.client = client
        self.job_id = job_id
        self._resource_names: list[tuple[str, re.Pattern[str]]] | None = None
        self._resource_lock: asyncio.Lock | None = None

    def readonly(self) -> ReadOnlyMcpCaller:
        return ReadOnlyMcpCaller(self.client, job_id=self.job_id)

    async def resource_name(self, uri: str) -> str:
        """URI 對到的掛載後名字：靜態 resource 用它的 URI，模板用模板字串（只有參數名，沒有值）。

        第一次用時跑 list_resources、list_resource_templates，之後用快取。對不到就回 URI 的 scheme。
        """
        if self._resource_lock is None:
            self._resource_lock = asyncio.Lock()
        async with self._resource_lock:
            if self._resource_names is None:
                self._resource_names = await self._load_resource_names()
        for name, pattern in self._resource_names:
            if pattern.fullmatch(uri):
                return name
        return uri.split("://", 1)[0]

    async def _load_resource_names(self) -> list[tuple[str, re.Pattern[str]]]:
        try:
            statics = await self.client.list_resources()
            templates = await self.client.list_resource_templates()
        except Exception:  # server 沒開 resources 能力之類：退回 scheme
            logger.warning("列不出 resource，事件的 name 只放 scheme", exc_info=True)
            return []
        names = [(str(r.uri), re.compile(re.escape(str(r.uri)))) for r in statics]
        names += [(t.uri_template, _template_pattern(t.uri_template)) for t in templates]
        return names

    @property
    def _meta(self) -> dict[str, Any]:
        return {"job_id": self.job_id}

    async def _timed(self, kind: Kind, name: str, call: Callable[[], Awaitable[Any]]) -> Any:
        scope = current_scope()
        t0 = time.perf_counter()
        ok = False
        stub = False
        error: dict[str, str] | None = None
        try:
            result = await call()
            ok = not getattr(result, "is_error", False)
            stub = response_is_stub(result)
            if not ok:
                error = make_error("tool_error", "is_error")
            return result
        except BaseException as exc:
            error = _error_for(exc, scope)
            raise
        finally:
            if scope is not None:
                scope.mcp_call(kind, name, ms_since(t0), ok, error, stub)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        progress_handler: ProgressHandler | None = None,
        raise_on_error: bool = True,
    ) -> Any:
        """回 fastmcp 的 CallToolResult（.data 是結構化結果）。

        沒給 progress_handler 時，server 的 MCP 進度通知會轉成這一站的 progress 事件。
        """
        handler = progress_handler or _forward_progress(current_scope())
        return await self._timed(
            "tool",
            name,
            lambda: self.client.call_tool(
                name,
                arguments or {},
                timeout=timeout,
                progress_handler=handler,
                raise_on_error=raise_on_error,
                meta=self._meta,
            ),
        )

    async def read_resource(self, uri: str, *, label: str | None = None) -> Any:
        """事件與紀錄的 name 預設是掛載後的名字（見 resource_name），不放 URI 裡的參數值。"""
        name = label or await self.resource_name(uri)
        return await self._timed(
            "resource", name, lambda: self.client.read_resource(uri, meta=self._meta)
        )

    async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        return await self._timed(
            "prompt", name, lambda: self.client.get_prompt(name, arguments, meta=self._meta)
        )


def _progress_counts(progress: float, total: float | None) -> tuple[int, int] | None:
    """MCP 進度通知轉成合約的 {current, total}（非負整數、current ≤ total）。

    沒有 total 或 total ≤ 0 就不轉；不是整數（例 0.37／1.0）就換成百分比。
    """
    if total is None or total <= 0:
        return None
    if float(progress).is_integer() and float(total).is_integer():
        cur, tot = int(progress), int(total)
    else:
        cur, tot = round(progress / total * 100), 100
    return min(max(cur, 0), tot), tot


def _forward_progress(scope: StepScope | None) -> ProgressHandler | None:
    if scope is None:
        return None

    async def handler(progress: float, total: float | None, message: str | None) -> None:
        counts = _progress_counts(progress, total)
        if counts is not None:
            scope.progress(*counts, message)

    return handler


class ReadOnlyMcpCaller(McpCaller):
    """給 Coach 與 Verifier：只准呼叫 list_tools 裡 readOnlyHint 是 True 的工具。

    resource 與 prompt 本來就是讀取，照常放行。
    """

    def __init__(self, client: Client, *, job_id: str) -> None:
        super().__init__(client, job_id=job_id)
        self._allowed: frozenset[str] | None = None
        self._lock: asyncio.Lock | None = None

    def readonly(self) -> ReadOnlyMcpCaller:
        return self

    async def readonly_tools(self) -> frozenset[str]:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._allowed is None:
                tools = await self.client.list_tools()
                self._allowed = frozenset(
                    t.name
                    for t in tools
                    if t.annotations is not None and t.annotations.read_only_hint is True
                )
        return self._allowed

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
        progress_handler: ProgressHandler | None = None,
        raise_on_error: bool = True,
    ) -> Any:
        if name not in await self.readonly_tools():
            # 不送出請求；照樣記一筆失敗的呼叫，事件看得到被擋
            scope = current_scope()
            denied = ReadOnlyToolError(name)
            if scope is not None:
                scope.mcp_call("tool", name, 0, False, _error_for(denied))
            raise denied
        return await super().call_tool(
            name,
            arguments,
            timeout=timeout,
            progress_handler=progress_handler,
            raise_on_error=raise_on_error,
        )


@dataclass
class JobOptions:
    """工作選項。`start_from_session` 有值時，從既有 session 開始（上傳檢查、骨架靠 skip_if 跳過）。

    `consent_cloud`、`compare` 由 D1e 照 POST /api/jobs 同名欄位填（合約 C1）。
    其他鍵放 extra；`options["鍵"]` 與 `options.get("鍵")` 都查得到。
    """

    start_from_session: str | None = None
    consent_cloud: bool = False
    compare: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> JobOptions:
        known = {f.name for f in fields(cls)} - {"extra"}
        kwargs = {k: v for k, v in raw.items() if k in known}
        extra = {k: v for k, v in raw.items() if k not in known}
        return cls(**kwargs, extra=extra)

    def get(self, key: str, default: Any = None) -> Any:
        if key != "extra" and key in {f.name for f in fields(self)}:
            return getattr(self, key)
        return self.extra.get(key, default)

    def __getitem__(self, key: str) -> Any:
        sentinel = object()
        value = self.get(key, sentinel)
        if value is sentinel:
            raise KeyError(key)
        return value


class _Substep:
    """一站拆成兩個以上顯示步驟時用（例：骨架、計次）。`with` 和 `async with` 都可以。"""

    def __init__(self, step_id: str, display_name: str) -> None:
        self.step_id = step_id
        self.display_name = display_name

    def __enter__(self) -> _Substep:
        parent = current_scope()
        if parent is None:
            raise RuntimeError("ctx.substep() 只能在站的 run() 裡用")
        self._scope = StepScope(
            parent.events, parent.record, self.step_id, self.display_name, gate=parent.gate
        )
        self._ended = False
        self._entry: dict[str, Any] = {
            "step_id": self.step_id,
            "name": self.display_name,
            "status": "running",
            "ms": None,
            "error_code": None,
        }
        self._token = bind_scope(self._scope)
        self._t0 = time.perf_counter()
        if parent.reject_if_closed("substep"):
            self._ended = True  # 站已經結束：不開新的顯示步驟，什麼都不發
            return self
        parent.record.substeps.append(self._entry)
        parent.events.emit(
            step_id=self.step_id, step_name=self.display_name, phase="start", state="running"
        )
        self.gate.open_substeps.append(self)
        return self

    @property
    def gate(self) -> ScopeGate:
        return self._scope.gate

    def _end(self, error: dict[str, str] | None) -> None:
        self._ended = True
        if self in self.gate.open_substeps:
            self.gate.open_substeps.remove(self)
        ms = ms_since(self._t0)
        state = "done" if error is None else "failed"
        self._entry.update(status=state, ms=ms, error_code=error and error["code"])
        self._scope.events.emit(
            step_id=self.step_id,
            step_name=self.display_name,
            phase="end",
            state=state,
            ms=ms,
            error=error,
        )

    def force_end(self, code: str) -> None:
        """站要結束了這個 substep 還開著（站吞掉取消、拖過寬限）：由總管補 end。"""
        if not self._ended:
            self._end(make_error(code, "station ended before this step finished"))

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        _SCOPE.reset(self._token)
        # 先看閘門：已由總管補過 end、或站已結束，就不動紀錄也不發事件
        if self._ended or self._scope.reject_if_closed("substep end 事件"):
            if self in self.gate.open_substeps:
                self.gate.open_substeps.remove(self)
            return False
        self._end(None if exc is None else station_error(exc, self._scope))
        return False

    async def __aenter__(self) -> _Substep:
        return self.__enter__()

    async def __aexit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> bool:
        return self.__exit__(exc_type, exc, tb)


def station_error(exc: BaseException, scope: StepScope | None = None) -> dict[str, str]:
    """站（或 substep）失敗時 end 事件的 error：StationError 用它的代碼與一行訊息。

    站沒接住的 MCP 錯誤（ToolError、MCPError）和 mcp_call 事件一樣只放代碼與例外類別：
    server 回的訊息可能帶參數值（驗證錯誤的 input_value、`not found: <id>`、resource 的 URI）。
    逾時（MCP 的 -32001、TimeoutError）一律 code＝timeout；被總管取消時照 scope 記的原因
    （timeout 或 cancelled）。站自己丟 StationError 時，message 也不要放參數值。
    """
    if isinstance(exc, StationError):
        return make_error(exc.code, exc.message)
    if isinstance(exc, (asyncio.CancelledError, ToolError, MCPError)) or _is_timeout(exc):
        return _error_for(exc, scope)
    return make_error("unexpected_error", f"{type(exc).__name__}: {one_line(exc)}")


@dataclass(eq=False)
class JobContext:
    """一個分析工作的內容，所有站共用。站可以改寫 video_ref（05 會換成轉檔後的路徑）。

    data 是站與站之間傳東西的地方；report 放報告各段；stages 是已跑完的站的紀錄（照段號）。
    events 是這個工作的事件序列，D1e 自己發的 upload／done 事件也用它，seq 才會連續。
    """

    job_id: str
    user_id: str | None = None
    session_id: str | None = None
    exercise: str | None = None
    lang: str = "en"
    video_ref: str | None = None
    options: JobOptions | Mapping[str, Any] = field(default_factory=JobOptions)
    mcp: McpCaller | None = None
    mcp_readonly: ReadOnlyMcpCaller | None = None
    data: dict[str, Any] = field(default_factory=dict)
    report: dict[str, Any] = field(default_factory=dict)
    stages: list[StageRecord] = field(default_factory=list)
    events: EventLog = field(init=False)

    def __post_init__(self) -> None:
        if not isinstance(self.options, JobOptions):
            self.options = JobOptions.from_mapping(self.options)
        for caller in (self.mcp, self.mcp_readonly):
            if caller is not None and caller.job_id != self.job_id:
                raise ValueError(f"McpCaller 的 job_id {caller.job_id!r} 和工作不同")
        if self.mcp_readonly is None and self.mcp is not None:
            self.mcp_readonly = self.mcp.readonly()
        if self.session_id is None and self.options.start_from_session:
            self.session_id = self.options.start_from_session
        self.events = EventLog(self.job_id)

    def progress(self, current: float, total: float, note: str | None = None) -> None:
        """回報進度，例：ctx.progress(3, 6) 表示第 3 下／共 6 下。發一則 progress 事件。

        要在 event loop 的 thread 裡呼叫（seq 不是 thread-safe）；工作丟到 thread 時，回到 await 之後再回報。
        """
        scope = current_scope()
        if scope is None:
            raise RuntimeError("ctx.progress() 只能在站的 run() 裡呼叫")
        scope.progress(current, total, note)

    def substep(self, step_id: str, display_name: str) -> _Substep:
        return _Substep(step_id, display_name)


class Station:
    """方便用的基底類別（不一定要繼承，有同名屬性就行）。"""

    name: str
    display_name: str
    required: bool = True
    timeout_s: float | None = None

    async def run(self, ctx: JobContext) -> None:  # pragma: no cover - 子類別實作
        raise NotImplementedError


class _StartsFromSession:
    """給上傳檢查、骨架這類站當 skip_if：工作從既有 session 開始時跳過。

    寫成可呼叫的物件而不是函式：放在類別裡 `skip_if = starts_from_session` 不會被綁成方法。
    """

    def __call__(self, ctx: JobContext) -> bool:
        return bool(ctx.options.start_from_session)

    def __repr__(self) -> str:
        return "starts_from_session"


starts_from_session = _StartsFromSession()
