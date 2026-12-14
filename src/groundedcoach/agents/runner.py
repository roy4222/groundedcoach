"""D1f：API 的 orchestrator runner 接主 MCP server 的地方，加上站共用的小工具。

- `open_mcp(job)`：D1e 的 OrchestratorRunner 每個 job 呼叫一次（掛點 groundedcoach.agents.runner，
  見 api/jobs.py 的 MCP_HOOK）。主 server 用同程序的 `build_main()`，`Client(main)` 走記憶體內連線、
  不開埠。一個程序只建一次主 server（第一次用時丟到執行緒建，不卡住 API 的事件迴圈）。
- `tool_data(result)`、`resource_data(contents)`：MCP 回應轉回 JSON 值；站與站之間只傳 dict／list。
- `require_mcp(ctx)`：站拿 ctx.mcp，沒連上就丟 StationError（不默默跳過）。

ctx.data 的鍵（D1f 定，之後的站照用；新的鍵要加在這裡，tests/e2e 會擋沒列的鍵）：
  profile、policy        10_profile（profile_get、profile_get_policy）
  rules、questions       10_standards（gc://standards/rules|questions/{exercise}）
  session                30_vision（vision_analyze_set 回的整份 session）
  judge_results          40_judge：{第幾下: judge_result[]}；那一下呼叫失敗是 None；
                         每題帶 questions.json 的 maps_to_rule（格式見 agents/coach.py 的 DATA_JUDGE）；
                         動作沒有題庫時 40 站跳過，沒有這個鍵（ROY-785）
  rest_advice            45（D5a3）
  coach_draft            50 Coach 草稿（D6a；票面原寫 draft，照 Coach 實際用的名字）
  verifier_outcomes、grounding   60 Verifier 的逐句結果與根據率（D6b3）
  llm_client             60 Verifier 改寫用的語言模型 client（測試放假的；沒放＝建預設的）
  retention              90 到期清理刪了什麼（D7a3）
ctx.report 是最終報告：50／60 寫；都沒寫時 65_report_fallback 填合約範例並標 meta.source=fixture
（Coach 因為輸入錯誤 coach_input_invalid 失敗時不填，工作失敗，ROY-806）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from groundedcoach.agents.base import JobContext, McpCaller, StationError

if TYPE_CHECKING:
    from fastmcp import FastMCP

DATA_KEYS: tuple[str, ...] = (
    "ingest",  # 05_ingest：轉檔前後的影片資訊（mode、source、output、ms）
    "profile",
    "policy",
    "rules",
    "questions",
    "session",
    "judge_results",
    "rest_advice",
    "coach_draft",
    "verifier_outcomes",
    "grounding",
    "llm_client",
    "retention",
)

_main: FastMCP | None = None
_main_lock = threading.Lock()


def main_server() -> FastMCP:
    """這個程序共用的主 server；第一次呼叫時 build_main()（讀當下的 GC_MCP_*、GC_RUNS_DIR）。"""
    global _main
    with _main_lock:
        if _main is None:
            from groundedcoach.mcp.main import build_main

            _main = build_main()
        return _main


def reset_main_server() -> None:
    """丟掉快取的主 server（測試換環境變數後用）。"""
    global _main
    with _main_lock:
        _main = None


@contextlib.asynccontextmanager
async def open_mcp(job: Any, *, main: FastMCP | None = None) -> AsyncIterator[McpCaller]:
    """D1e 的掛點：進去後給這個 job 的 McpCaller（job_id 放在每次請求的 meta）。

    job 只用到 job_id（D1e 的 JobRequest）。main 給了就用它（測試用），否則用 main_server()。
    """
    from fastmcp import Client

    server = main if main is not None else await asyncio.to_thread(main_server)
    async with Client(server) as client:
        yield McpCaller(client, job_id=job.job_id)


def require_mcp(ctx: JobContext) -> McpCaller:
    if ctx.mcp is None:
        raise StationError("mcp_unavailable", "MCP client is not connected")
    return ctx.mcp


def tool_data(result: Any) -> Any:
    """fastmcp 的 CallToolResult → JSON 值。

    用 structured_content（原始 JSON），不用 .data（fastmcp 會照 output schema 轉成物件）。
    回傳不是物件時 fastmcp 包成 {"result": …} 並在 meta 標 wrap_result，這裡拆開。
    沒有結構化內容時讀第一段文字，是 JSON 就解開。
    """
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if ((getattr(result, "meta", None) or {}).get("fastmcp") or {}).get("wrap_result"):
            return structured.get("result")
        return structured
    return _first_text(getattr(result, "content", None) or [])


def resource_data(contents: Any) -> Any:
    """client.read_resource 回的 contents 清單 → JSON 值（第一段文字）。"""
    return _first_text(contents or [])


def _first_text(items: list[Any]) -> Any:
    for item in items:
        text = getattr(item, "text", None)
        if text is None:
            continue
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return None
