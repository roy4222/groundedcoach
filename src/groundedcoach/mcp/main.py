"""主 MCP server：掃子 server 資料夾，依檔名順序用 namespace 掛上，再跑預先登記的安裝點。

介面（ROY-663 定，其他票只實作、不改這個檔）：
  build_main(*, servers_dir=None, auth=None, settings=None) -> FastMCP
  await list_components(main) -> dict   client 看得到的 tools、resources、templates、prompts
                                        （和協定層一樣去重，撞名時先掛的贏），每個元件帶
                                        namespace；另附每個 namespace 的來源與件數
  mount(main, server, *, namespace, source)   安裝點要再掛 server 時用（會記進 state）；
                                              同一個 namespace 可以掛第二次（D1c 補缺）
  get_state(main) -> MainState                 安裝點拿到的 state 就是它
  run_sync(lambda: coro)                       同步的 install 裡要跑 async（例 list_components）
                                              時用；已在事件迴圈裡（uvicorn 載入 app）也能跑
子 server 檔的寫法見 groundedcoach/mcp/servers/__init__.py。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.util
import re
import sys
import weakref
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar

from fastmcp import FastMCP
from fastmcp.utilities.versions import dedupe_with_versions

from groundedcoach.errors import GCError
from groundedcoach.mcp.settings import SERVERS_DIR, McpSettings, load_mcp_settings

NAMESPACE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
NAMESPACE_RULE = "小寫英文字母開頭，只能有小寫英數與底線"

# 安裝點：模組存在才 import，並呼叫它的 install(main, state)。
# 順序固定寫在這裡：本機子 server 掛完 → 別台的 → 補缺的假站 → 稽核 → 守門最後檢查全部。
INSTALLERS: tuple[str, ...] = (
    "groundedcoach.mcp.remote",  # D1g：別台的子 server
    "groundedcoach.mcp.stubs",  # D1c：還沒做好的元件先回範例資料（真的先掛，撞名時真的贏）
    "groundedcoach.mcp.middleware.audit",  # D1a 步驟 2：每次呼叫一列稽核
    "groundedcoach.mcp.guards",  # D1a 步驟 2：沒標唯讀／寫入就不啟動
)

_URI_NS_RE = re.compile(r"^[^:]+://([^/]+)/")


@dataclass(frozen=True)
class Mount:
    namespace: str
    source: str  # 從哪來：子 server 的檔名，或安裝點自己寫的一句說明
    server: FastMCP


@dataclass
class MainState:
    settings: McpSettings
    servers_dir: Path
    mounts: list[Mount] = field(default_factory=list)


_STATES: weakref.WeakKeyDictionary[FastMCP, MainState] = weakref.WeakKeyDictionary()


def get_state(main: FastMCP) -> MainState:
    try:
        return _STATES[main]
    except KeyError:
        raise GCError("這個 FastMCP 不是 build_main() 建的，沒有掛載紀錄") from None


def _check_namespace(namespace: Any, source: str) -> str:
    if not isinstance(namespace, str) or not NAMESPACE_RE.match(namespace):
        raise GCError(f"{source}: NAMESPACE {namespace!r} 不合規則（{NAMESPACE_RULE}）")
    return namespace


def _check_server(server: Any, source: str) -> FastMCP:
    if not isinstance(server, FastMCP):
        raise GCError(f"{source}: server 要是 FastMCP 物件，拿到 {type(server).__name__}")
    return server


def mount(main: FastMCP, server: FastMCP, *, namespace: str, source: str) -> None:
    """用 fastmcp 的 mount 掛上，並記進 state（list_components 靠它分 namespace）。

    同一個 namespace 可以掛第二次（D1c 的假站補缺）：撞名時先掛的贏，清單只列一次。
    """
    _check_namespace(namespace, source)
    _check_server(server, source)
    state = get_state(main)
    main.mount(server, namespace=namespace)
    state.mounts.append(Mount(namespace, source, server))


# ---- 掃子 server 資料夾 ---------------------------------------------------------------


def _server_files(servers_dir: Path) -> list[Path]:
    if not servers_dir.is_dir():
        raise GCError(f"找不到子 server 資料夾：{servers_dir}（設定 GC_MCP_SERVERS_DIR）")
    return sorted(p for p in servers_dir.glob("*.py") if not p.name.startswith("_"))


def _load_module(path: Path, servers_dir: Path) -> ModuleType:
    if servers_dir.resolve() == SERVERS_DIR.resolve():
        # 套件自己的子 server 用正式模組名載入，別處 import 到的是同一個物件
        return importlib.import_module(f"groundedcoach.mcp.servers.{path.stem}")
    digest = hashlib.sha1(str(servers_dir.resolve()).encode()).hexdigest()[:8]
    name = f"_gc_mcp_servers_{digest}_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise GCError(f"{path.name}: 無法載入")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # 每次 build 都重新執行檔案，不沿用舊的
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _discover(servers_dir: Path) -> list[Mount]:
    """全部檔案先驗完再掛：任何一個不合規則，整個啟動失敗，訊息指出檔名。"""
    found: list[Mount] = []
    seen: dict[str, Path] = {}
    for path in _server_files(servers_dir):
        try:
            module = _load_module(path, servers_dir)
        except GCError:
            raise
        except Exception as e:
            raise GCError(f"{path.name}: 載入失敗：{type(e).__name__}: {e}") from e
        if not hasattr(module, "NAMESPACE"):
            raise GCError(f'{path.name}: 缺 NAMESPACE（例 NAMESPACE = "{path.stem}"）')
        namespace = _check_namespace(module.NAMESPACE, path.name)
        if getattr(module, "server", None) is None:
            raise GCError(f"{path.name}: 缺 server（FastMCP 物件）")
        server = _check_server(module.server, path.name)
        if namespace in seen:
            raise GCError(
                f"NAMESPACE {namespace!r} 重複：{seen[namespace].name} 和 {path.name}（一個 namespace 只能一個檔）"
            )
        seen[namespace] = path
        found.append(Mount(namespace, path.name, server))
    return found


# ---- 安裝點 ---------------------------------------------------------------------------


def _import_optional(name: str) -> ModuleType | None:
    """模組（或它的上層套件）不存在就回 None；模組在、但它 import 的東西壞了要照樣丟出。"""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        parts = name.split(".")
        own = {".".join(parts[:i]) for i in range(1, len(parts) + 1)}
        if e.name in own:
            return None
        raise


def _run_installers(main: FastMCP, state: MainState) -> None:
    for name in INSTALLERS:
        module = _import_optional(name)
        if module is None:
            continue
        install = getattr(module, "install", None)
        if not callable(install):
            raise GCError(f"{name} 存在但沒有 install(main, state)")
        install(main, state)


# ---- 對外介面 -------------------------------------------------------------------------


def build_main(
    *,
    servers_dir: Path | str | None = None,
    auth: Any = None,
    settings: McpSettings | None = None,
) -> FastMCP:
    """建主 server：servers_dir 沒給就用 settings.servers_dir（GC_MCP_SERVERS_DIR）。"""
    settings = settings or load_mcp_settings()
    servers_dir = Path(servers_dir) if servers_dir is not None else settings.servers_dir
    found = _discover(servers_dir)
    main = FastMCP("groundedcoach", auth=auth)
    state = MainState(settings=settings, servers_dir=servers_dir)
    _STATES[main] = state
    for m in found:
        mount(main, m.server, namespace=m.namespace, source=m.source)
    _run_installers(main, state)
    return main


T = TypeVar("T")


def run_sync(fn: Callable[[], Awaitable[T]]) -> T:
    """在同步程式（例 install(main, state)）裡跑 async，回傳結果。

    呼叫端已在事件迴圈裡（uvicorn 在迴圈裡才載入 app）時，asyncio.run 會失敗，
    這時改到另一條執行緒用新的迴圈跑。fn 是回傳 coroutine 的函式，例 lambda: list_components(main)。
    """

    async def _call() -> T:
        return await fn()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_call())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, _call()).result()


def _namespace_of_name(name: str, known: list[str]) -> str | None:
    hits = [ns for ns in known if name.startswith(ns + "_")]
    return max(hits, key=len) if hits else None


def _namespace_of_uri(uri: str, known: list[str]) -> str | None:
    m = _URI_NS_RE.match(uri)
    return m.group(1) if m and m.group(1) in known else None


def _tags_and_meta(component: Any) -> dict:
    # meta 裡 fastmcp 自己放的 {"fastmcp": {"tags": …}} 和 tags 重複，不列
    meta = {k: v for k, v in (component.meta or {}).items() if k != "fastmcp"}
    return {"tags": sorted(component.tags or ()), "meta": meta}


async def list_components(main: FastMCP) -> dict:
    """掛載後、client 看得到的四種清單；namespaces 是每個 namespace 的來源與件數。

    FastMCP.list_*() 不去重（同一個 namespace 掛兩個 server 時會重複），去重在協定層；
    這裡用和協定層一樣的 dedupe_with_versions 與 key，結果才和 client 一樣。
    """
    mounts = get_state(main).mounts
    known = list(dict.fromkeys(m.namespace for m in mounts))
    tool_list = dedupe_with_versions(await main.list_tools(), lambda t: t.name)
    resource_list = dedupe_with_versions(await main.list_resources(), lambda r: str(r.uri))
    template_list = dedupe_with_versions(
        await main.list_resource_templates(), lambda t: t.uri_template
    )
    prompt_list = dedupe_with_versions(await main.list_prompts(), lambda p: p.name)
    tools = [
        {
            "name": t.name,
            "namespace": _namespace_of_name(t.name, known),
            "annotations": (
                t.annotations.model_dump(by_alias=True, exclude_none=True) if t.annotations else {}
            ),
            **_tags_and_meta(t),
        }
        for t in tool_list
    ]
    resources = [
        {
            "uri": str(r.uri),
            "name": r.name,
            "namespace": _namespace_of_uri(str(r.uri), known),
            **_tags_and_meta(r),
        }
        for r in resource_list
    ]
    templates = [
        {
            "uri_template": t.uri_template,
            "name": t.name,
            "namespace": _namespace_of_uri(t.uri_template, known),
            **_tags_and_meta(t),
        }
        for t in template_list
    ]
    prompts = [
        {"name": p.name, "namespace": _namespace_of_name(p.name, known), **_tags_and_meta(p)}
        for p in prompt_list
    ]
    out = {"tools": tools, "resources": resources, "templates": templates, "prompts": prompts}

    def blank() -> dict:
        return {"sources": [], "tools": 0, "resources": 0, "templates": 0, "prompts": 0}

    namespaces: dict[str, dict] = {}
    for m in mounts:
        namespaces.setdefault(m.namespace, blank())["sources"].append(m.source)
    for kind, items in out.items():
        for item in items:
            if item["namespace"] is not None:
                namespaces.setdefault(item["namespace"], blank())[kind] += 1
    return {**out, "namespaces": namespaces}
