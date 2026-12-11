"""MCP 名字比對（ROY-677 D1c）：主 server 掛載後的清單 vs 命名表（contracts/mcp/）。

  uv run python scripts/mcp_names_check.py

主 server 照平常啟動的方式建（build_main：子 server、假站、GC_MCP_STUBS 都照環境變數），
tool、resource、resource 模板、prompt 四種清單逐一比名字（不是比數量），印少了哪個、多了哪個；
另外比 tool 的 readOnlyHint 和命名表的 read_only。命名表標 deferred 的兩邊都不比。

結束碼：0 names: MATCH；1 MISMATCH 或主 server 起不來；2 用法錯誤。
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from groundedcoach import contracts
from groundedcoach.errors import GCError

LABELS = {
    "tools": "tool",
    "resources": "resource",
    "templates": "resource 模板",
    "prompts": "prompt",
}


def run() -> int:
    from groundedcoach.mcp import build_main, list_components
    from groundedcoach.mcp.stubs import names_diff, stubbed_names, table_names

    table = contracts.load_naming_table()
    main = build_main()
    components = asyncio.run(list_components(main))
    diff = names_diff(components, table)

    stubbed = stubbed_names(components)
    total = sum(len(v) for v in table_names(table).values())
    deferred = sum(len(v) for v in table_names(table, deferred=True).values())
    print(f"命名表：{total} 個名字要比（延後 {deferred} 個不比）；假站頂著 {len(stubbed)} 個")
    for name in stubbed:
        print(f"  stub  {name}")
    for key, label in LABELS.items():
        for name in diff.missing[key]:
            print(f"missing {label}: {name}（命名表有，server 沒有）")
        for name in diff.extra[key]:
            print(f"extra   {label}: {name}（server 有，命名表沒有）")
    for line in diff.read_only:
        print(f"read_only: {line}")
    if diff.ok:
        print("names: MATCH")
        return 0
    n_missing = sum(len(v) for v in diff.missing.values())
    n_extra = sum(len(v) for v in diff.extra.values())
    print(f"names: MISMATCH（少 {n_missing}、多 {n_extra}、唯讀標示不符 {len(diff.read_only)}）")
    return 1


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(
        prog="scripts/mcp_names_check.py",
        description="主 MCP server 掛載後的名字和命名表 contracts/mcp/ 逐一比對",
    ).parse_args(argv)
    try:
        return run()
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
