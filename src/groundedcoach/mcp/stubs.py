"""D1c（ROY-677）：還沒做好的元件先由假站頂著，回合約範例資料。

主 server（D1a 的 build_main）掛完本機與別台的子 server 後呼叫 install(main, state)：
命名表（contracts/mcp/）上沒標 deferred、主 server 又還沒有的名字，由假站補上。
真的子 server 只要新增自己的檔，假站就自動讓位：真的先掛，撞名時先掛的贏。

假站照命名表的「本地名」註冊，再用同一個 namespace 掛上（同一個 namespace 掛兩個 server
可行，實跑見 PR），所以掛載後的名字和真的子 server 走同一套規則；命名表的掛載後名字
和 fastmcp 的規則對不上時，names check 會紅。

  GC_MCP_STUBS=on|off          沒設＝on；off 時不補，缺的就是缺（names check 會紅）
  GC_MCP_STUB_DELAY_MS=<整數>   沒設＝0；假元件回應前先等這麼多毫秒（D1f 量平行與依序）

每個元件的 meta 都帶 stub：假站 true、真的 false（MCP client 從 _meta 也看得到）。
假站另帶 owner_ticket 與 stub_example（回的是哪個範例）；找不到範例時回空物件並帶
stub_no_example，範例檔壞掉另帶 stub_example_error（不擋啟動）。
命名表的 audit（例 redact_args）照抄到 meta，稽核照樣遮。
寫入類的假工具（例 profile_save）只回範例資料，不落檔。
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from collections.abc import Callable, Coroutine, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import anyio
from fastmcp import FastMCP
from fastmcp.exceptions import PromptError, ToolError
from fastmcp.prompts.base import Prompt, PromptArgument
from fastmcp.resources.base import Resource
from fastmcp.resources.template import ResourceTemplate
from fastmcp.server.transforms import Transform
from fastmcp.tools.base import Tool, ToolResult
from jsonschema import Draft202012Validator
from mcp.types import ToolAnnotations
from pydantic import Field

from groundedcoach import contracts
from groundedcoach.contracts import ExampleNotFound, NamingEntry
from groundedcoach.errors import GCError

STUB_SOURCE = "stubs（D1c 假站）"  # list_components 的 namespaces[*].sources 裡看得到
KIND_KEYS = {"tool": "tools", "resource": "resources", "template": "templates", "prompt": "prompts"}
_NAME_FIELD = {"tools": "name", "resources": "uri", "templates": "uri_template", "prompts": "name"}
_PLACEHOLDER = re.compile(r"\{([^}]+)\}")
# 回傳不是物件時照 fastmcp 函式工具的做法包成 {"result": …}，client 的 .data 拿到原值
_WRAP_OUTPUT = {
    "type": "object",
    "properties": {"result": {}},
    "required": ["result"],
    "x-fastmcp-wrap-result": True,
}

T = TypeVar("T")


# ---- 設定 -----------------------------------------------------------------------------


def _env_switch(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("on", "off"):
        return raw == "on"
    raise GCError(f"{name} 只能是 on 或 off，拿到 {raw!r}")


def _env_ms(name: str) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        raise GCError(f"{name} 要是整數（毫秒），拿到 {raw!r}") from None
    if value < 0:
        raise GCError(f"{name} 不能是負的，拿到 {value}")
    return value


@dataclass(frozen=True)
class StubSettings:
    """測試用 StubSettings(...) 直接建，不碰環境變數。"""

    enabled: bool = field(default_factory=lambda: _env_switch("GC_MCP_STUBS", True))
    delay_ms: int = field(default_factory=lambda: _env_ms("GC_MCP_STUB_DELAY_MS"))


def load_stub_settings() -> StubSettings:
    return StubSettings()


# ---- 名字比對 -------------------------------------------------------------------------


def listed_names(components: dict) -> dict[str, set[str]]:
    """list_components() 的結果 → 四種清單各自的名字（resource、模板用 URI）。"""
    return {
        key: {str(item[name_field]) for item in components.get(key) or []}
        for key, name_field in _NAME_FIELD.items()
    }


def stubbed_names(components: dict) -> list[str]:
    """list_components() 裡 meta.stub 是 true 的元件名字（resource、模板用 URI）。"""
    return sorted(
        str(item[name_field])
        for key, name_field in _NAME_FIELD.items()
        for item in components.get(key) or []
        if (item.get("meta") or {}).get("stub") is True
    )


def table_names(table: Iterable[NamingEntry], *, deferred: bool = False) -> dict[str, set[str]]:
    """命名表掛載後的名字，依四種清單分；deferred=True 取延後項目。"""
    out: dict[str, set[str]] = {key: set() for key in _NAME_FIELD}
    for entry in table:
        if entry.deferred == deferred:
            out[KIND_KEYS[entry.kind]].add(entry.mounted)
    return out


@dataclass(frozen=True)
class NamesDiff:
    missing: dict[str, list[str]]  # 命名表有、server 沒有
    extra: dict[str, list[str]]  # server 有、命名表沒有（延後項目不算）
    read_only: list[str]  # tool 的 readOnlyHint 和命名表的 read_only 對不上

    @property
    def ok(self) -> bool:
        return (
            not any(self.missing.values()) and not any(self.extra.values()) and not self.read_only
        )


def names_diff(components: dict, table: Sequence[NamingEntry]) -> NamesDiff:
    """逐一比名字（不是比數量）；命名表標 deferred 的兩邊都不比。"""
    actual = listed_names(components)
    expected = table_names(table)
    skipped = table_names(table, deferred=True)
    missing = {key: sorted(expected[key] - actual[key]) for key in _NAME_FIELD}
    extra = {key: sorted(actual[key] - expected[key] - skipped[key]) for key in _NAME_FIELD}
    hints = {
        t["name"]: (t.get("annotations") or {}).get("readOnlyHint")
        for t in components.get("tools") or []
    }
    read_only = sorted(
        f"{e.mounted}：命名表 read_only={e.read_only}，server "
        + (
            "沒標 readOnlyHint"
            if hints[e.mounted] is None
            else f"標 readOnlyHint={hints[e.mounted]}"
        )
        for e in table
        if e.kind == "tool"
        and not e.deferred
        and e.read_only is not None
        and e.mounted in hints
        and hints[e.mounted] != e.read_only
    )
    return NamesDiff(missing=missing, extra=extra, read_only=read_only)


# ---- 假站回的資料 ---------------------------------------------------------------------


@dataclass(frozen=True)
class StubPayload:
    data: Any
    example: str | None  # 實際用到的範例參照；None＝找不到，回空物件
    error: str | None = None  # 範例檔在但讀不出來（JSON 壞、指標找不到）的原因


def _uri_slug(uri: str) -> str:
    """gc://standards/sources/{exercise} → standards_sources（找同名範例檔用）。"""
    rest = uri.partition("://")[2]
    return "_".join(p for p in rest.split("/") if p and "{" not in p)


def _same_name_refs(entry: NamingEntry) -> list[str]:
    if entry.kind in ("tool", "prompt"):
        names = [entry.mounted, entry.local]
    else:
        names = [_uri_slug(entry.mounted), _uri_slug(entry.local)]
    refs: list[str] = []
    for name in dict.fromkeys(n for n in names if n):
        refs += [f"contracts/fixtures/{name}/", f"contracts/fixtures/{name}.json"]
    return refs


def stub_payload(entry: NamingEntry, *, contracts_dir: Path | str | None = None) -> StubPayload:
    """假站要回的資料：命名表的 example；沒寫或檔案還不在，找 fixtures/ 裡和元件同名的；
    都沒有回空物件。returns 是陣列（x[]）而範例是單一物件時，包成一個元素的陣列。

    範例檔壞掉（JSON 壞、指標找不到）不擋主 server 啟動：照「找不到」處理，原因放 error，
    contract_check --all-stubs 會把它驗成 FAIL。
    """
    refs = ([entry.example] if entry.example else []) + _same_name_refs(entry)
    error: str | None = None
    for ref in refs:
        try:
            data = contracts.load_example(ref, contracts_dir=contracts_dir)
        except ExampleNotFound:
            continue
        except GCError as e:
            error = error or str(e)
            continue
        if (entry.returns or "").endswith("[]") and not isinstance(data, list):
            data = [data]
        return StubPayload(data, ref)
    return StubPayload({}, None, error)


def params_schema(params: Iterable[dict]) -> dict:
    """命名表的 params → 工具的 JSON Schema（client 看得到的 inputSchema）。"""
    properties: dict[str, dict] = {}
    required: list[str] = []
    for p in params:
        prop: dict[str, Any] = {"type": p["type"]}
        if p["type"] == "array" and p.get("items"):
            prop["items"] = {"type": p["items"]}
        for key in ("pattern", "default", "description"):
            if key in p:
                prop[key] = p[key]
        properties[p["name"]] = prop
        if p.get("required"):
            required.append(p["name"])
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def sample_arguments(params: Iterable[dict]) -> dict:
    """必填參數各給一個合格的假值（contract_check --all-stubs 實際呼叫假站用）。"""
    samples = {"string": "demo_1", "integer": 1, "number": 1, "boolean": False}
    out: dict[str, Any] = {}
    for p in params:
        if p.get("required"):
            out[p["name"]] = samples.get(p["type"], [] if p["type"] == "array" else {})
    return out


def sample_uri(uri_template: str) -> str:
    return _PLACEHOLDER.sub("demo_1", uri_template)


def _template_params(uri_template: str) -> dict:
    names = _PLACEHOLDER.findall(uri_template)
    return {
        "type": "object",
        "properties": {n: {"type": "string"} for n in names},
        "required": names,
    }


async def _wait(ms: int) -> None:
    if ms > 0:
        await anyio.sleep(ms / 1000)


# ---- 假元件 ---------------------------------------------------------------------------


class StubTool(Tool):
    """回範例資料的工具；參數照命名表檢查（缺必填、型別錯就丟 ToolError，和真的一樣會失敗）。"""

    stub_data: Any = Field(default=None, exclude=True)
    stub_delay_ms: int = Field(default=0, exclude=True)
    stub_label: str = Field(default="", exclude=True)  # 掛載後的名字（子 server 裡 name 是本地名）

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        await _wait(self.stub_delay_ms)
        validator = Draft202012Validator(self.parameters)
        problems = [f"{e.json_path}: {e.message}" for e in validator.iter_errors(arguments or {})]
        if problems:
            raise ToolError(f"{self.stub_label} 的參數不合命名表：" + "；".join(problems))
        return self.convert_result(copy.deepcopy(self.stub_data))


class StubResource(Resource):
    stub_data: Any = Field(default=None, exclude=True)
    stub_delay_ms: int = Field(default=0, exclude=True)

    async def read(self) -> str:
        await _wait(self.stub_delay_ms)
        return json.dumps(self.stub_data, ensure_ascii=False)


class StubTemplate(ResourceTemplate):
    stub_data: Any = Field(default=None, exclude=True)
    stub_delay_ms: int = Field(default=0, exclude=True)

    async def create_resource(self, uri: str, params: dict[str, Any]) -> Resource:
        return StubResource(
            uri=uri,
            name=self.name,
            description=self.description,
            mime_type=self.mime_type,
            meta=self.meta,
            stub_data=self.stub_data,
            stub_delay_ms=self.stub_delay_ms,
        )


class StubPrompt(Prompt):
    stub_owner: str | None = Field(default=None, exclude=True)
    stub_delay_ms: int = Field(default=0, exclude=True)
    stub_label: str = Field(default="", exclude=True)  # 掛載後的名字

    async def render(self, arguments: dict[str, Any] | None = None) -> str:
        await _wait(self.stub_delay_ms)
        arguments = arguments or {}
        missing = [a.name for a in self.arguments or [] if a.required and a.name not in arguments]
        if missing:
            raise PromptError(f"{self.stub_label} 缺必填參數：{', '.join(missing)}")
        args = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
        return f"[stub] {self.stub_label}：假站提示詞，真的由 {self.stub_owner} 實作。參數：{args}"


def _meta(entry: NamingEntry, payload: StubPayload | None) -> dict:
    meta: dict[str, Any] = {"stub": True, "owner_ticket": entry.owner_ticket}
    if entry.audit:
        meta["audit"] = entry.audit
    if payload is not None:
        if payload.example is None:
            meta["stub_no_example"] = True
        else:
            meta["stub_example"] = payload.example
        if payload.error:
            meta["stub_example_error"] = payload.error
    return meta


def _add_stub(server: FastMCP, entry: NamingEntry, *, delay_ms: int, contracts_dir: Any) -> None:
    description = f"[stub] {entry.description}".strip()
    if entry.kind == "prompt":
        server.add_prompt(
            StubPrompt(
                name=entry.local,
                description=description,
                arguments=[
                    PromptArgument(
                        name=p["name"],
                        description=p.get("description"),
                        required=bool(p.get("required")),
                    )
                    for p in entry.params
                ],
                meta=_meta(entry, None),
                stub_owner=entry.owner_ticket,
                stub_label=entry.mounted,
                stub_delay_ms=delay_ms,
            )
        )
        return
    payload = stub_payload(entry, contracts_dir=contracts_dir)
    common: dict[str, Any] = {
        "description": description,
        "meta": _meta(entry, payload),
        "stub_data": payload.data,
        "stub_delay_ms": delay_ms,
    }
    if entry.kind == "tool":
        server.add_tool(
            StubTool(
                name=entry.local,
                parameters=params_schema(entry.params),
                output_schema=None if isinstance(payload.data, dict) else _WRAP_OUTPUT,
                # 命名表沒寫 read_only 時當寫入：守門寧可擋
                annotations=ToolAnnotations(readOnlyHint=bool(entry.read_only)),
                stub_label=entry.mounted,
                **common,
            )
        )
    elif entry.kind == "template":
        server.add_template(
            StubTemplate(
                uri_template=entry.local,
                name=_uri_slug(entry.local) or entry.local,
                parameters=_template_params(entry.local),
                mime_type="application/json",
                **common,
            )
        )
    else:
        server.add_resource(
            StubResource(
                uri=entry.local,
                name=_uri_slug(entry.local) or entry.local,
                mime_type="application/json",
                **common,
            )
        )


def build_stub_servers(
    entries: Iterable[NamingEntry],
    *,
    delay_ms: int = 0,
    contracts_dir: Path | str | None = None,
) -> dict[str, FastMCP]:
    """每個 namespace 一個假站（用本地名註冊）；延後項目不建。"""
    servers: dict[str, FastMCP] = {}
    for entry in entries:
        if entry.deferred:
            continue
        server = servers.setdefault(entry.namespace, FastMCP(f"stub_{entry.namespace}"))
        _add_stub(server, entry, delay_ms=delay_ms, contracts_dir=contracts_dir)
    return servers


# ---- 標 stub 旗標 ---------------------------------------------------------------------


class MarkReal(Transform):
    """主 server 層的 transform：meta 沒帶 stub 的元件（真的）補 stub=false。"""

    @staticmethod
    def _mark(component: Any) -> Any:
        if component is None or "stub" in (component.meta or {}):
            return component
        return component.model_copy(update={"meta": {**(component.meta or {}), "stub": False}})

    async def list_tools(self, tools):
        return [self._mark(t) for t in tools]

    async def get_tool(self, name, call_next, *, version=None):
        return self._mark(await call_next(name, version=version))

    async def list_resources(self, resources):
        return [self._mark(r) for r in resources]

    async def get_resource(self, uri, call_next, *, version=None):
        return self._mark(await call_next(uri, version=version))

    async def list_resource_templates(self, templates):
        return [self._mark(t) for t in templates]

    async def get_resource_template(self, uri, call_next, *, version=None):
        return self._mark(await call_next(uri, version=version))

    async def list_prompts(self, prompts):
        return [self._mark(p) for p in prompts]

    async def get_prompt(self, name, call_next, *, version=None):
        return self._mark(await call_next(name, version=version))


# ---- 安裝點（D1a 預先登記） -----------------------------------------------------------


def _run_sync(factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """build_main 是同步的，但可能在 event loop 裡被呼叫（async 測試、async 啟動）。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(factory())).result()


def install(main: FastMCP, state: Any) -> None:
    """D1a 的 build_main 在掛完真的子 server（本機、別台）之後呼叫。"""
    from groundedcoach.mcp.main import list_components, mount  # main 載完才會呼叫到這裡

    main.add_transform(MarkReal())
    settings = load_stub_settings()
    if not settings.enabled:
        return
    table = contracts.load_naming_table()
    present = listed_names(_run_sync(lambda: list_components(main)))
    todo = [e for e in table if not e.deferred and e.mounted not in present[KIND_KEYS[e.kind]]]
    for namespace, server in build_stub_servers(todo, delay_ms=settings.delay_ms).items():
        mount(main, server, namespace=namespace, source=STUB_SOURCE)
