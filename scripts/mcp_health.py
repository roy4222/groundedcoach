"""主 MCP server 健康檢查（ROY-642 D1g）：逐個 namespace 看誰在、誰是假站、誰不在。

  uv run python scripts/mcp_health.py [--require-real] [--json]

照 `python -m groundedcoach.mcp` 一樣的環境變數在程序內建主 server（本機子 server、
GC_MCP_REMOTE_* 別台的、D1c 假站都照常掛），列出 client 看得到的元件，逐 namespace 判斷。
別台先直接連一次（PROBE_TIMEOUT_S 內）；連不上的不掛（省得每次列清單都等它逾時），直接算 down。


  real     本機的子 server，元件都是真的
  remote   別台的子 server（GC_MCP_REMOTE_<NS>）：直接連得上，主 server 也列得出它的元件
  stub     有元件還是 D1c 的假站頂著（meta.stub）；--require-real 時算失敗
  missing  命名表（contracts/mcp/）上沒標 deferred 的名字有缺，或這個 namespace 一個元件都沒有
  down     設了 GC_MCP_REMOTE_<NS>，但連不上、或主 server 列不出它的元件
           （fastmcp 的 proxy 在後端斷線時只會讓元件從清單消失、不報錯，這裡把它抓出來）

命名表標 deferred 的項目不算缺，--require-real 也不看。
結束碼：0 全部在線；1 有 missing、down（--require-real 時加上 stub），或主 server 建不起來；2 用法錯誤。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field

import httpx

from groundedcoach import contracts

KINDS = ("tools", "resources", "templates", "prompts")
NAME_FIELD = {"tools": "name", "resources": "uri", "templates": "uri_template", "prompts": "name"}
FAILING = ("down", "missing")
PROBE_TIMEOUT_S = 10.0


@dataclass
class NamespaceHealth:
    namespace: str
    status: str  # real | remote | stub | missing | down
    sources: list[str]
    counts: dict[str, int]  # 真的（本機或別台）元件，每種幾個
    stubbed: list[str] = field(default_factory=list)  # 假站頂著的名字
    missing: list[str] = field(default_factory=list)  # 命名表有、主 server 沒有的名字
    error: str | None = None  # down 的原因

    def fails(self, require_real: bool) -> bool:
        return self.status in FAILING or (require_real and self.status == "stub")


def _one_line(e: BaseException) -> str:
    text = " ".join(f"{type(e).__name__}: {e}".split())
    return text if len(text) <= 300 else text[:297] + "..."


# MCP 的 initialize：probe 失敗時用一般 HTTP 再打一次，拿狀態碼（MCP client 會把 401 吃成泛用錯誤）
_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "mcp_health", "version": "0"},
    },
}


async def _http_status(remote) -> str | None:
    """那台回 4xx、5xx 時回 "HTTP 401 Unauthorized" 這種字串；連不上或 2xx 回 None。"""
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {remote.token}",
    }
    try:
        async with httpx.AsyncClient(timeout=5) as h:
            r = await h.post(remote.url, json=_INITIALIZE, headers=headers)
    except Exception:  # noqa: BLE001 — 只是補充原因，連不上就算了
        return None
    return f"HTTP {r.status_code} {r.reason_phrase}" if r.status_code >= 400 else None


async def _probe(remote) -> str | None:
    """直接連那台、列工具：成功回 None，失敗回一行原因（不經過主 server 的 proxy）。"""
    from groundedcoach.mcp.remote import client_for

    async def go() -> None:
        async with client_for(remote) as c:
            await c.list_tools()

    try:
        await asyncio.wait_for(go(), PROBE_TIMEOUT_S)
    except TimeoutError:
        return f"no answer in {PROBE_TIMEOUT_S:g}s"
    except Exception as e:  # noqa: BLE001 — 連不上的原因各式各樣，一律收成一行
        status = await _http_status(remote)
        return f"{status} ({_one_line(e)})" if status else _one_line(e)
    return None


def _table(entries) -> tuple[dict[str, set[str]], list[str]]:
    """命名表 → 每個 namespace 要有的名字（不含 deferred）、命名表上的 namespace（照檔名順序）。"""
    expected: dict[str, set[str]] = {}
    order: list[str] = []
    for e in entries:
        if e.namespace not in order:
            order.append(e.namespace)
        if not e.deferred:
            expected.setdefault(e.namespace, set()).add(e.mounted)
    return expected, order


def classify(
    components: dict, mounts, entries, remotes: dict, probes: dict
) -> list[NamespaceHealth]:
    """list_components 的結果＋掛載紀錄＋命名表＋別台的連線結果 → 每個 namespace 一筆。"""
    expected, table_order = _table(entries)
    order = list(dict.fromkeys([m.namespace for m in mounts] + list(remotes) + table_order))
    sources: dict[str, list[str]] = {}
    for m in mounts:
        sources.setdefault(m.namespace, []).append(m.source)
    for ns, remote in remotes.items():  # 連不上的沒掛，來源照樣列出網址
        if remote.source not in sources.setdefault(ns, []):
            sources[ns].insert(0, remote.source)

    out: list[NamespaceHealth] = []
    for ns in order:
        counts = dict.fromkeys(KINDS, 0)
        present: set[str] = set()
        stubbed: list[str] = []
        for kind in KINDS:
            for item in components.get(kind) or []:
                if item.get("namespace") != ns:
                    continue
                name = str(item[NAME_FIELD[kind]])
                present.add(name)
                if (item.get("meta") or {}).get("stub") is True:
                    stubbed.append(name)
                else:
                    counts[kind] += 1
        missing = sorted(expected.get(ns, set()) - present)
        real_total = sum(counts.values())
        error = None
        if ns in remotes:
            error = probes.get(ns)
            if error is None and real_total == 0:
                error = "connected, but the main server lists nothing from it"
        if error is not None:
            status = "down"
        elif missing or not present:
            status = "missing"
        elif stubbed:
            status = "stub"
        else:
            status = "remote" if ns in remotes else "real"
        out.append(
            NamespaceHealth(
                namespace=ns,
                status=status,
                sources=sources.get(ns, []),
                counts=counts,
                stubbed=sorted(stubbed),
                missing=missing,
                error=error,
            )
        )
    return out


async def collect() -> list[NamespaceHealth]:
    from groundedcoach.mcp import build_main, list_components
    from groundedcoach.mcp.main import get_state
    from groundedcoach.mcp.remote import TOKEN_SUFFIX, check_not_local, load_remotes

    # proxy 後端斷線時 fastmcp 會印多行 WARNING；這裡自己報 down，不重複印。
    # fastmcp 在 import 時設定自己的 logger，所以要在 import 之後才調。
    logging.getLogger("fastmcp").setLevel(logging.ERROR)
    entries = contracts.load_naming_table()
    remotes = {r.namespace: r for r in load_remotes()}
    results = await asyncio.gather(*(_probe(r) for r in remotes.values()))
    probes = dict(zip(remotes, results, strict=True))
    # 連不上的別台先不掛：不然建主 server、列清單時每次都要等它逾時，結果一樣是 down
    skipped = [remotes[ns] for ns, error in probes.items() if error is not None]
    for remote in skipped:
        os.environ.pop(remote.env, None)
        os.environ.pop(remote.env + TOKEN_SUFFIX, None)
    main = build_main()  # 在事件迴圈裡也行：安裝點用 run_sync
    mounts = get_state(main).mounts
    # 沒掛的那幾台照樣要擋「和本機的子 server 檔撞名」（真的啟動時會被擋下）
    local_files = [m for m in mounts if m.source.endswith(".py")]
    for remote in skipped:
        check_not_local(remote, local_files)
    components = await list_components(main)
    return classify(components, mounts, entries, remotes, probes)


def _detail(h: NamespaceHealth) -> str:
    if h.status == "down":
        where = next((x for x in h.sources if x.startswith("remote ")), "remote")
        return f"{where}: {h.error}"
    parts = []
    real = [f"{k} {h.counts[k]}" for k in KINDS if h.counts[k]]
    if real:
        parts.append(", ".join(real))
    elif not h.stubbed:
        parts.append("nothing listed")
    if h.stubbed:
        parts.append(f"stub {len(h.stubbed)}: " + ", ".join(h.stubbed))
    if h.missing:
        parts.append(f"missing {len(h.missing)}: " + ", ".join(h.missing))
    if h.sources:
        parts.append("from " + ", ".join(h.sources))
    return "; ".join(parts)


def _summary(report: list[NamespaceHealth], require_real: bool) -> tuple[bool, str]:
    bad = [h for h in report if h.fails(require_real)]
    if not bad:
        counts: dict[str, int] = {}
        for h in report:
            counts[h.status] = counts.get(h.status, 0) + 1
        detail = ", ".join(f"{n} {s}" for s, n in counts.items())
        return True, f"mcp_health: OK ({len(report)} namespaces: {detail})"
    by_status: dict[str, list[str]] = {}
    for h in bad:
        by_status.setdefault(h.status, []).append(h.namespace)
    detail = "; ".join(f"{s}: {', '.join(ns)}" for s, ns in by_status.items())
    return False, f"mcp_health: FAIL ({detail})"


def run(require_real: bool, as_json: bool) -> int:
    report = asyncio.run(collect())
    ok, summary = _summary(report, require_real)
    if as_json:
        doc = {
            "ok": ok,
            "require_real": require_real,
            "namespaces": [asdict(h) for h in report],
        }
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        width = max([len(h.namespace) for h in report] + [9])
        for h in report:
            print(f"{h.namespace:<{width}}  {h.status:<7}  {_detail(h)}")
        print(summary)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="scripts/mcp_health.py",
        description="主 MCP server 逐 namespace 的狀態：real、remote、stub、missing、down",
    )
    p.add_argument("--require-real", action="store_true", help="有任何假站（stub）就算失敗")
    p.add_argument("--json", action="store_true", help="輸出 JSON（stdout 只有 JSON）")
    args = p.parse_args(argv)
    try:
        return run(args.require_real, args.json)
    except Exception as e:  # noqa: BLE001 — CLI 邊界：一行訊息（GC_DEBUG=1 才印 traceback）
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"mcp_health: FAIL: {_one_line(e)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
