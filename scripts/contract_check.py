"""合約檢查（ROY-677 D1c）：Python 端用合約匯出的 JSON Schema 驗資料。

  uv run python scripts/contract_check.py --schema <名> <檔>   驗一個檔（名字後面加 [] 表示陣列）
  uv run python scripts/contract_check.py --all-fixtures        contracts/fixtures/<概念>/*.json 全驗
  uv run python scripts/contract_check.py --all-stubs           假站回的每一份資料都驗：
                                                                 經 MCP client 實際呼叫，不是直接讀範例檔
  --strict  找不到 schema（合約還沒匯出）也算失敗；沒加時只印 SKIP

結束碼：0 全過；1 有資料不合格（--strict 時 SKIP 也算）；2 用法錯誤。
合約資料夾：GC_CONTRACTS_DIR，沒設＝repo 根的 contracts/。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from groundedcoach import contracts
from groundedcoach.contracts import NamingEntry, SchemaNotFound
from groundedcoach.errors import GCError


class Tally:
    def __init__(self, strict: bool) -> None:
        self.strict = strict
        self.counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}

    def line(self, status: str, what: str, problems: list[str] | None = None) -> None:
        self.counts[status] += 1
        print(f"{status}  {what}")
        for p in problems or []:
            print(f"      {p}")

    def finish(self, label: str) -> int:
        c = self.counts
        print(f"{label}: {c['PASS']} PASS, {c['FAIL']} FAIL, {c['SKIP']} SKIP")
        failed = c["FAIL"] or (self.strict and c["SKIP"])
        return 1 if failed else 0


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def check_one(schema_name: str, path: Path) -> int:
    if not path.is_file():
        print(f"contract_check: 找不到檔案 {path}", file=sys.stderr)
        return 2
    try:
        problems = contracts.validate(schema_name, _read_json(path))
    except SchemaNotFound as e:
        print(f"contract_check: {e}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as e:
        print(f"FAIL  {path}：JSON 壞掉：{e}")
        return 1
    tally = Tally(strict=False)
    tally.line("FAIL" if problems else "PASS", f"{path}（{schema_name}）", problems)
    return tally.finish("contract_check")


def check_fixtures(strict: bool) -> int:
    files = contracts.fixture_files()
    tally = Tally(strict)
    if not files:
        print(f"SKIP  {contracts.contracts_dir() / 'fixtures'} 裡沒有範例檔")
        tally.counts["SKIP"] += 1
    for path in files:
        concept = path.parent.name
        rel = f"fixtures/{concept}/{path.name}"
        names = contracts.fixture_schema_names(concept)
        if not names:
            tally.line("SKIP", f"{rel}：沒有 schema/{concept}{contracts.SCHEMA_SUFFIX}")
            continue
        try:
            data = _read_json(path)
        except json.JSONDecodeError as e:
            tally.line("FAIL", rel, [f"JSON 壞掉：{e}"])
            continue
        candidates = [c for n in names for c in ((n, f"{n}[]") if isinstance(data, list) else (n,))]
        results = {n: contracts.validate(n, data) for n in candidates}
        passed = [n for n, problems in results.items() if not problems]
        if passed:
            tally.line("PASS", f"{rel}（{passed[0]}）")
        else:
            closest = min(results, key=lambda n: len(results[n]))
            tally.line("FAIL", f"{rel}（最接近 {closest}）", results[closest])
    return tally.finish("fixtures")


def _payload_from_tool(result: Any) -> Any:
    """工具回的原值：非物件的回傳包在 structured_content["result"]（fastmcp 的 wrap_result）。"""
    structured = result.structured_content
    if structured is not None:
        if (result.meta or {}).get("fastmcp", {}).get("wrap_result"):
            return structured.get("result")
        return structured
    return json.loads(result.content[0].text) if result.content else None


Row = tuple[NamingEntry, Any, dict, str | None]  # 元件、回傳、假站的 meta、呼叫失敗原因


async def _collect(entries: list[NamingEntry]) -> list[Row]:
    """把全部假站掛到一個暫時的主 server，經 MCP client 逐一呼叫，收回傳。"""
    from fastmcp import Client, FastMCP

    from groundedcoach.mcp.stubs import build_stub_servers, sample_arguments, sample_uri

    main = FastMCP("contract_check")
    for namespace, server in build_stub_servers(entries).items():
        main.mount(server, namespace=namespace)
    out: list[Row] = []
    async with Client(main) as client:
        listed = {t.name: t for t in await client.list_tools()}
        listed.update({str(r.uri): r for r in await client.list_resources()})
        listed.update({t.uri_template: t for t in await client.list_resource_templates()})
        listed.update({p.name: p for p in await client.list_prompts()})
        for e in entries:
            if e.mounted not in listed:
                out.append((e, None, {}, "假站沒有掛出這個名字（掛載規則和命名表對不上？）"))
                continue
            meta = listed[e.mounted].meta or {}
            try:
                if e.kind == "tool":
                    r = await client.call_tool(e.mounted, sample_arguments(e.params))
                    out.append((e, _payload_from_tool(r), meta, None))
                elif e.kind in ("resource", "template"):
                    uri = sample_uri(e.mounted) if e.kind == "template" else e.mounted
                    contents = await client.read_resource(uri)
                    out.append((e, json.loads(contents[0].text), meta, None))
                else:
                    await client.get_prompt(e.mounted, sample_arguments(e.params))
                    out.append((e, None, meta, None))
            except Exception as exc:  # 呼叫失敗本身就是這一列的結果
                out.append((e, None, meta, f"呼叫失敗：{type(exc).__name__}: {exc}"))
    return out


def check_stubs(strict: bool) -> int:
    entries = [e for e in contracts.load_naming_table() if not e.deferred]
    tally = Tally(strict)
    for e, payload, meta, error in asyncio.run(_collect(entries)):
        what = f"{e.kind:<8} {e.mounted}"
        broken = meta.get("stub_example_error")
        if error:
            tally.line("FAIL", what, [error])
        elif broken and (not e.returns or not contracts.has_schema(e.returns)):
            # 沒有 schema 可驗時也不能 SKIP：範例檔本身壞了
            tally.line("FAIL", f"{what}（範例檔壞了）", [f"範例檔讀不出來：{broken}"])
        elif e.kind == "prompt":
            tally.line("PASS", f"{what}（prompt，沒有回傳 schema；呼叫成功）")
        elif not e.returns:
            tally.line("SKIP", f"{what}（命名表 returns: null）")
        elif not contracts.has_schema(e.returns):
            tally.line("SKIP", f"{what}（schema {e.returns} 還沒匯出）")
        else:
            problems = contracts.validate(e.returns, payload)
            if broken:
                problems = [f"範例檔讀不出來：{broken}", *problems]
            source = meta.get("stub_example") or "沒有範例檔，回空物件"
            tally.line(
                "FAIL" if problems else "PASS", f"{what}（{e.returns} ← {source}）", problems
            )
    return tally.finish("stubs")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scripts/contract_check.py", description="用合約匯出的 JSON Schema 驗資料"
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--schema", metavar="名", help="schema 名（加 [] 表示陣列），後面接檔案")
    mode.add_argument("--all-fixtures", action="store_true", help="驗 contracts/fixtures 全部")
    mode.add_argument("--all-stubs", action="store_true", help="驗假站回的每一份資料")
    p.add_argument("file", nargs="?", type=Path, help="--schema 要驗的檔")
    p.add_argument("--strict", action="store_true", help="找不到 schema 也算失敗")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.schema and args.file is None:
        parser.error("--schema 後面要接檔案")
    if not args.schema and args.file is not None:
        parser.error("只有 --schema 要接檔案")
    try:
        if args.schema:
            return check_one(args.schema, args.file)
        if args.all_fixtures:
            return check_fixtures(args.strict)
        return check_stubs(args.strict)
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
