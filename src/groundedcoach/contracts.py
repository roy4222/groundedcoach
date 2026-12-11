"""合約（repo 根的 contracts/）在 Python 端的入口：JSON Schema 驗證、範例檔、MCP 命名表。

ROY-677（D1c）提供；之後各票驗自己的輸入、輸出都用 validate()。
合約本身由 D 區塊的合約票維護（C1、C1c、C1g），這裡只讀、不改。

  validate(schema_name, obj) -> list[str]   問題清單；空的＝合法。名字後面加 [] 表示陣列
  load_example(ref) -> Any                  命名表 example 欄位指到的範例資料
  load_naming_table() -> list[NamingEntry]  contracts/mcp/<namespace>.json 攤平，一個元件一列
  fixture_files()、fixture_schema_names()   scripts/contract_check.py --all-fixtures 用

schema 名怎麼對到匯出檔（contracts/schema/*.schema.json），先到先贏：
  1. contracts/README.md 的對照表（左欄 --schema 名、中欄匯出檔、右欄檔裡的 schema）
  2. 匯出檔名（session.schema.json → session）
  3. 匯出檔根的 title、$defs 的鍵，轉成蛇形（JobStatus → job_status）

合約資料夾預設是 repo 根的 contracts/；GC_CONTRACTS_DIR 可換（測試用暫存資料夾）。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError

DEFAULT_CONTRACTS_DIR = REPO_ROOT / "contracts"
SCHEMA_SUFFIX = ".schema.json"
EXAMPLE_PREFIX = "contracts/"  # 命名表的 example 一律從 repo 根寫起
_BASE_URI = "https://groundedcoach.invalid/contracts/schema/"  # 只給 $ref 解析用，不連網
_ROOT_KEYS = {"type", "properties", "$ref", "anyOf", "oneOf", "allOf", "enum", "const", "items"}
_MAX_MESSAGE = 300  # jsonschema 的訊息會帶整個值，太長截掉


class SchemaNotFound(GCError):
    """--schema 名對不到任何匯出檔。"""


class ExampleNotFound(GCError):
    """example 指到的範例檔（或資料夾）不存在。檔案在但壞掉丟的是 GCError。"""


def contracts_dir() -> Path:
    raw = os.environ.get("GC_CONTRACTS_DIR")
    return Path(raw).expanduser() if raw else DEFAULT_CONTRACTS_DIR


def _dir(cdir: Path | str | None) -> Path:
    return Path(cdir) if cdir is not None else contracts_dir()


# ---- schema ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SchemaRef:
    file: str  # 匯出檔名，例 job.schema.json
    pointer: str  # "" ＝整份；"/$defs/JobStatus"
    primary: bool  # README 對照表、檔名或根 title 對到的；$defs 的鍵對到的不算


@dataclass(frozen=True)
class _Schemas:
    index: dict[str, SchemaRef]
    registry: Registry


def snake(name: str) -> str:
    """JobStatus → job_status；RepRow → rep_row。"""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", s)
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


_README_ROW = re.compile(
    r"^\|\s*`?([a-z0-9_]+)`?\s*\|\s*`?(?:contracts/schema/)?([A-Za-z0-9_.-]+\.schema\.json)`?"
    r"\s*\|\s*`?([A-Za-z0-9_]+)`?[^|]*\|"  # 右欄後面可以有備註，例 Report（步驟 2 加）
)


def _readme_rows(readme: Path) -> list[tuple[str, str, str]]:
    if not readme.is_file():
        return []
    rows = []
    for line in readme.read_text(encoding="utf-8").splitlines():
        m = _README_ROW.match(line.strip())
        if m:
            rows.append((m.group(1), m.group(2), m.group(3)))
    return rows


def _pointer_in(doc: dict, file: str, schema_title: str) -> str | None:
    """README 右欄的 schema 名在檔裡的位置：$defs 的鍵；或整份（根的 title 或檔名對得上）。

    都對不上回 None（這一列不採用），不默默對到整份。
    """
    if schema_title in (doc.get("$defs") or {}):
        return f"/$defs/{schema_title}"
    stem = file[: -len(SCHEMA_SUFFIX)]
    if _has_root(doc) and (doc.get("title") == schema_title or snake(schema_title) == stem):
        return ""
    return None


def _has_root(doc: dict) -> bool:
    return bool(_ROOT_KEYS & doc.keys())


def _signature(cdir: Path) -> tuple:
    sdir = cdir / "schema"
    files = sorted(sdir.glob(f"*{SCHEMA_SUFFIX}")) if sdir.is_dir() else []
    readme = cdir / "README.md"
    if readme.is_file():
        files.append(readme)
    stats = [(p.name, p.stat()) for p in files]
    return tuple((name, st.st_mtime_ns, st.st_size) for name, st in stats)


def _schemas(cdir: Path) -> _Schemas:
    return _build_schemas(str(cdir.resolve()), _signature(cdir))


@lru_cache(maxsize=16)
def _build_schemas(cdir_str: str, _sig: tuple) -> _Schemas:
    """_sig 是檔名＋修改時間＋大小：檔案一改，快取就換。"""
    cdir = Path(cdir_str)
    sdir = cdir / "schema"
    docs: dict[str, dict] = {}
    for path in sorted(sdir.glob(f"*{SCHEMA_SUFFIX}")) if sdir.is_dir() else []:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise GCError(f"{path.name}: JSON 壞掉：{e}") from e
        if not isinstance(doc, dict):
            raise GCError(f"{path.name}: 匯出的 schema 要是物件")
        docs[path.name] = doc

    index: dict[str, SchemaRef] = {}
    for name, file, title in _readme_rows(cdir / "README.md"):
        pointer = _pointer_in(docs[file], file, title) if file in docs else None
        if pointer is not None:
            index.setdefault(name, SchemaRef(file, pointer, primary=True))
    for file, doc in docs.items():
        stem = file[: -len(SCHEMA_SUFFIX)]
        defs = doc.get("$defs") or {}
        if _has_root(doc):
            index.setdefault(stem, SchemaRef(file, "", primary=True))
            if isinstance(doc.get("title"), str):
                index.setdefault(snake(doc["title"]), SchemaRef(file, "", primary=True))
        elif len(defs) == 1:
            index.setdefault(stem, SchemaRef(file, f"/$defs/{next(iter(defs))}", primary=True))
    for file, doc in docs.items():
        for key in doc.get("$defs") or {}:
            ref = SchemaRef(file, f"/$defs/{key}", primary=False)
            index.setdefault(snake(key), ref)
            index.setdefault(key, ref)  # 合約自己的 validate 也認 schema 名本身（JobCreated）

    resources = []
    for file, doc in docs.items():
        resource = Resource.from_contents(doc, default_specification=DRAFT202012)
        resources.append((_BASE_URI + file, resource))
        if isinstance(doc.get("$id"), str):
            resources.append((doc["$id"], resource))
    return _Schemas(index=index, registry=Registry().with_resources(resources))


def schema_names(*, contracts_dir: Path | str | None = None) -> list[str]:
    return sorted(_schemas(_dir(contracts_dir)).index)


def _split_array(schema_name: str) -> tuple[str, bool]:
    if schema_name.endswith("[]"):
        return schema_name[:-2], True
    return schema_name, False


def has_schema(schema_name: str, *, contracts_dir: Path | str | None = None) -> bool:
    name, _ = _split_array(schema_name)
    return name in _schemas(_dir(contracts_dir)).index


def _describe(err: ValidationError) -> str:
    if err.context:
        # anyOf／oneOf：講型別對得上的那個分支錯在哪（例 物件｜null 給了物件，就講物件缺什麼）；
        # 每個分支都只是型別不對時，留原本的「都不符合」
        branches = [e for e in err.context if not (e.validator == "type" and not e.relative_path)]
        if branches:
            err = best_match(branches)
    message = err.message
    if len(message) > _MAX_MESSAGE:
        message = message[:_MAX_MESSAGE] + "…"
    return f"{err.json_path}: {message}"


def _path_key(path) -> list[tuple[int, int, str]]:
    """錯誤依 JSON 路徑排序：數字索引照數字（reps[2] 在 reps[10] 前面）。"""
    return [(0, p, "") if isinstance(p, int) else (1, 0, str(p)) for p in path]


def validate(schema_name: str, obj: Any, *, contracts_dir: Path | str | None = None) -> list[str]:
    """用匯出的 JSON Schema（draft 2020-12）驗 obj，回問題清單；空的＝合法。

    每條問題是「JSON 路徑: 原因」，例 `$.reps[0]: 'min_elbow' is a required property`。
    schema 名對不到 → SchemaNotFound（合約還沒匯出，不是資料的錯）。
    """
    cdir = _dir(contracts_dir)
    name, is_array = _split_array(schema_name)
    schemas = _schemas(cdir)
    ref = schemas.index.get(name)
    if ref is None:
        known = "、".join(sorted(schemas.index)) or "（沒有）"
        raise SchemaNotFound(f"找不到 schema {name!r}（{cdir / 'schema'}；已知：{known}）")
    target: dict[str, Any] = {"$ref": f"{_BASE_URI}{ref.file}#{ref.pointer}"}
    if is_array:
        target = {"type": "array", "items": target}
    validator = Draft202012Validator(target, registry=schemas.registry)
    errors = sorted(validator.iter_errors(obj), key=lambda e: _path_key(e.absolute_path))
    return [_describe(e) for e in errors]


# ---- 範例檔 ---------------------------------------------------------------------------


def _resolve_pointer(data: Any, pointer: str, where: str) -> Any:
    """RFC 6901 的 JSON 指標，例 /reps/0/min_elbow。"""
    if pointer in ("", "/"):
        return data
    if not pointer.startswith("/"):
        raise GCError(f"{where}: JSON 指標要從 / 開始，拿到 {pointer!r}")
    node = data
    for raw in pointer[1:].split("/"):
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise GCError(f"{where}: JSON 指標 {pointer} 找不到值")
    return node


def example_path(ref: str, *, contracts_dir: Path | str | None = None) -> Path:
    """example 參照（不含 #指標）→ 實際讀的檔。資料夾取檔名排序第一份 .json。"""
    cdir = _dir(contracts_dir)
    path_part = ref.partition("#")[0]
    if not path_part.startswith(EXAMPLE_PREFIX):
        raise GCError(f"example {ref!r} 要從 {EXAMPLE_PREFIX} 寫起")
    target = cdir / path_part[len(EXAMPLE_PREFIX) :]
    if not target.resolve().is_relative_to(cdir.resolve()):
        raise GCError(f"example {ref!r} 跑出合約資料夾")
    if path_part.endswith("/"):
        files = sorted(p for p in target.glob("*.json") if p.is_file()) if target.is_dir() else []
        if not files:
            raise ExampleNotFound(f"example {ref!r}：{target} 裡沒有 .json 範例檔")
        return files[0]
    if not target.is_file():
        raise ExampleNotFound(f"example {ref!r}：找不到 {target}")
    return target


def load_example(ref: str, *, contracts_dir: Path | str | None = None) -> Any:
    """讀命名表 example 欄位指到的資料：`<概念>/`、`<概念>/<檔>.json`，都可加 `#/JSON 指標`。"""
    path = example_path(ref, contracts_dir=contracts_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"{path.name}: JSON 壞掉：{e}") from e
    return _resolve_pointer(data, ref.partition("#")[2], ref)


def fixture_files(*, contracts_dir: Path | str | None = None) -> list[Path]:
    """contracts/fixtures/<概念>/*.json（invalid/ 底下的壞檔不收）。"""
    fdir = _dir(contracts_dir) / "fixtures"
    return sorted(fdir.glob("*/*.json")) if fdir.is_dir() else []


def fixture_schema_names(concept: str, *, contracts_dir: Path | str | None = None) -> list[str]:
    """fixtures/<概念>/ 的檔可能是 <概念>.schema.json 裡的哪些 schema（一個位置取一個名字）。

    範例檔對哪個 schema 寫在合約的 TS 原始碼（contracts/src/<概念>.ts 的 fixtures），
    Python 讀不到，所以 --all-fixtures 逐一試、對上一個就算過；匯出的物件都
    additionalProperties: false，形狀不同的 schema 互相驗不過。
    """
    index = _schemas(_dir(contracts_dir)).index
    file = f"{concept}{SCHEMA_SUFFIX}"
    by_pointer: dict[str, str] = {}
    for name, ref in index.items():
        if ref.file == file:
            by_pointer.setdefault(ref.pointer, name)
    return list(by_pointer.values())


# ---- MCP 命名表 -----------------------------------------------------------------------

KINDS = ("tool", "resource", "template", "prompt")  # template＝帶 {參數} 的 resource


@dataclass(frozen=True)
class NamingEntry:
    namespace: str
    kind: str  # KINDS 之一
    mounted: str  # 掛載後的名字或 URI
    local: str  # 子 server 裡註冊的名字或 URI
    description: str
    params: tuple[dict, ...]  # tool、prompt 的參數，照命名表原樣
    returns: str | None  # 合約 schema 名（陣列帶 []）
    example: str | None  # 指到 contracts/fixtures/ 的範例
    read_only: bool | None  # 只有 tool 有；命名表沒寫是 None
    audit: str | None  # redact_args：稽核只記參數鍵名
    owner_ticket: str | None
    deferred: bool
    source: str  # 哪個命名檔


def _field(item: dict, key: str, where: str) -> Any:
    if key not in item:
        raise GCError(f"{where}: 缺 {key}")
    return item[key]


def _entries(path: Path) -> list[NamingEntry]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"{path.name}: JSON 壞掉：{e}") from e
    if not isinstance(doc, dict):
        raise GCError(f"{path.name}: 頂層要是物件")
    namespace = _field(doc, "namespace", path.name)
    out: list[NamingEntry] = []

    def params(item: dict, where: str) -> tuple[dict, ...]:
        out = tuple(item.get("params") or ())
        for j, p in enumerate(out):
            if not isinstance(p, dict) or not isinstance(p.get("name"), str):
                raise GCError(f"{where} params[{j}]: 缺 name")
            if not isinstance(p.get("type"), str):
                raise GCError(f"{where} params[{j}] {p['name']}: 缺 type")
        return out

    def common(item: dict, where: str) -> dict:
        return {
            "namespace": namespace,
            "description": item.get("description") or "",
            "owner_ticket": item.get("owner_ticket"),
            "deferred": bool(item.get("deferred", False)),
            "source": path.name,
        }

    for i, item in enumerate(doc.get("tools") or []):
        where = f"{path.name} tools[{i}]"
        out.append(
            NamingEntry(
                kind="tool",
                mounted=_field(item, "mounted_name", where),
                local=_field(item, "local_name", where),
                params=params(item, where),
                returns=item.get("returns"),
                example=item.get("example"),
                read_only=item.get("read_only"),
                audit=item.get("audit"),
                **common(item, where),
            )
        )
    for i, item in enumerate(doc.get("resources") or []):
        where = f"{path.name} resources[{i}]"
        local = _field(item, "local_uri", where)
        out.append(
            NamingEntry(
                kind="template" if item.get("template", "{" in local) else "resource",
                mounted=_field(item, "mounted_uri", where),
                local=local,
                params=(),
                returns=item.get("returns"),
                example=item.get("example"),
                read_only=None,
                audit=None,
                **common(item, where),
            )
        )
    for i, item in enumerate(doc.get("prompts") or []):
        where = f"{path.name} prompts[{i}]"
        out.append(
            NamingEntry(
                kind="prompt",
                mounted=_field(item, "mounted_name", where),
                local=_field(item, "local_name", where),
                params=params(item, where),
                returns=None,
                example=None,
                read_only=None,
                audit=None,
                **common(item, where),
            )
        )
    return out


def load_naming_table(*, contracts_dir: Path | str | None = None) -> list[NamingEntry]:
    """讀 contracts/mcp/<namespace>.json（invalid/ 底下的壞檔不收），一個元件一列。

    只取 D1c 要用的欄位、擋缺欄位；完整格式檢查是 node contracts/mcp/check.mjs 的事。
    """
    mdir = _dir(contracts_dir) / "mcp"
    files = sorted(mdir.glob("*.json")) if mdir.is_dir() else []
    if not files:
        raise GCError(f"找不到 MCP 命名表：{mdir}/*.json（C1g；或設 GC_CONTRACTS_DIR）")
    return [entry for path in files for entry in _entries(path)]
