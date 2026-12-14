"""80 System 1 對照（D6a4，ROY-666）：同一場加跑期中的簡單教練，原文原樣存進報告的 system1。

- 只在 `ctx.options.compare` 是 True 時跑（`POST /api/jobs` 的 compare，合約 C1 步驟 1，預設關：
  每場多一次語言模型呼叫）。沒帶時這一站 skipped，不呼叫模型、不重存；報告的 `system1: null`
  由組報告的站放（合約 C1 步驟 2：鍵一定要在）。
- 讀 `ctx.data["session"]`，用期中的 `naive_coach()` 與 `make_client(role="system1")`（X16），
  兩者都不改：請求只有 model 與 messages，提示詞是 `system1_naive_messages()`。
  即時模式（options.start_from_session）30 站跳過，session 平常由 40 或 62 取進 ctx.data；動作沒有題庫
  （40 跳過）又 Coach 沒寫出報告（62 跳過）時一路上都沒有，這一站照 62 的做法自己經唯讀 MCP 的
  `session_get_session` 取那一組（ROY-785 PR5a）。取回的不是物件 ⇒ bad_session。
- System 1 刻意不加防護（這是對照組的意義）：回覆原文逐字存，不修、不切句、不查核；
  結果只寫 `ctx.report["system1"]`，不會進 Coach、Verifier 的主流程。`ctx.data` 只在上面那種情況寫
  `ctx.data["session"]`（自己取回的那一組，照 62 的做法放回去）；System 1 的回覆不寫進 `ctx.data`。
- 段號 80 排在存檔（70）之後：補上 system1 後由這一站自己再呼叫一次 `session_save_report`。
- System 1 失敗、逾時、或被呼叫紀錄的守門擋下（回覆含金鑰或 `data:image`）→ `text` 是 null、
  `error` 寫一行原因，主報告照出。原文超過 `system1.text` 的上限（8000，12/11 PM 定）或像影像
  資料 → 不截斷、不存原文，`call_id` 留著，可以到 runs/llm_calls.jsonl 找原文。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from typing import Any

from groundedcoach.agents.base import JobContext, McpCaller, Station, StationError
from groundedcoach.agents.events import one_line
from groundedcoach.agents.runner import tool_data
from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.llm.client import LLMClient, LLMResult, make_client
from groundedcoach.llm.settings import load_role_settings
from groundedcoach.llm.system1 import naive_coach

# naive_coach() 寫死的 prompt_ref（LLMResult 不帶，這裡照抄；測試比對呼叫紀錄那一列）
PROMPT_REF = "system1_naive_v1"
# 合約 C1 步驟 2 的 System1 物件（strictObject，不收多餘的鍵）
SYSTEM1_KEYS: tuple[str, ...] = ("text", "model", "prompt_ref", "call_id", "lang", "error")
# 合約 common.ts 的 Str：超過 2000 字、含 `base64,`、以 JPEG／PNG 的 base64 開頭就擋（error 用這個）
MAX_STR_LEN = 2000
# system1.text 另放寬到 8000（12/11 PM 同意，ROY-618 改合約）；其他規則和 Str 一樣
SYSTEM1_TEXT_MAX = 8000
_IMAGE_LIKE = re.compile(r"^(?:/9j/|iVBOR)|base64,")

# 模型呼叫自己的上限（秒）；站的 timeout_s 多留時間給重存報告，逾時也能把原因寫進報告
LLM_TIMEOUT_S = 60.0
SAVE_TOOL = "session_save_report"
SESSION_TOOL = "session_get_session"
MCP_TIMEOUT_S = 10.0  # 唯讀取 session 一次最多等幾秒（同 62）


async def _session(ctx: JobContext) -> dict:
    """ctx.data 的 session；沒有時（即時模式）經唯讀 MCP 取 options.start_from_session 那一組並放回 ctx.data。"""
    session = ctx.data.get("session")
    session_id = ctx.options.get("start_from_session")
    if session is None and session_id and ctx.mcp_readonly is not None:
        result = await ctx.mcp_readonly.call_tool(
            SESSION_TOOL, {"session_id": session_id}, timeout=MCP_TIMEOUT_S
        )
        session = tool_data(result)
        if not isinstance(session, dict):
            raise StationError("bad_session", f"{SESSION_TOOL} did not return a session object")
        ctx.data["session"] = session
    if not isinstance(session, dict):
        raise StationError("no_session", "ctx.data has no session for System 1")
    return session


def _system1_client() -> LLMClient:
    return make_client(load_settings(), fake=False, role="system1")


def _configured_model() -> str:
    """還沒有 client 時記的模型：X16 的 system1 設定（GC_LLM_SYSTEM1_MODEL，沒設＝Settings.llm_model）。"""
    return load_role_settings("system1", load_settings()).model


def _not_storable(text: str, limit: int) -> str | None:
    """字串不合合約規則時回原因；合的話回 None。不修改字串。

    長度照前端 Zod 的算法數 UTF-16 單位（emoji 算 2），比 JSON Schema 的字元數嚴。
    """
    units = len(text.encode("utf-16-le")) // 2
    if units > limit:
        return f"reply is {units} UTF-16 units, over the contract limit {limit}; not stored"
    if _IMAGE_LIKE.search(text):
        return "reply looks like image or base64 data; not stored"
    return None


def _error_message(exc: BaseException) -> str:
    """完整的原因（還沒壓成一行、還沒截斷）。"""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):  # 3.10 的 wait_for 丟前者
        return f"system1 call timed out after {LLM_TIMEOUT_S:g}s"
    if isinstance(exc, GCError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def _safe_error(exc: BaseException) -> str:
    """一行原因：先在完整訊息上遮金鑰，再壓一行、截斷（反過來的話，金鑰跨過截斷點時前半段會留下）。

    萬一訊息本身不合合約字串規則（像影像資料），只留例外類別。
    """
    message = _error_message(exc)
    key = load_settings().api_key
    if key:
        message = message.replace(key, "***")
    line = one_line(message)
    ok = _not_storable(line, MAX_STR_LEN) is None
    return line if ok else f"{type(exc).__name__}: message withheld"


class System1Compare(Station):
    name = "system1_compare"
    display_name = "System 1 baseline"
    required = False
    timeout_s = LLM_TIMEOUT_S + 30.0

    # 測試換成回傳 FakeClient 的函式；正式執行用 X16 的 make_client(role="system1")
    client_factory: Callable[[], LLMClient] = staticmethod(_system1_client)

    def skip_if(self, ctx: JobContext) -> bool:
        return not ctx.options.get("compare")

    async def run(self, ctx: JobContext) -> None:
        session = await _session(ctx)
        if ctx.mcp is None:  # 先擋：存不回去就不花這一次模型呼叫
            raise StationError("no_mcp", "no MCP caller to save the report")
        ctx.report["system1"] = await self._ask(session, ctx.lang)
        await self._save(ctx, ctx.mcp, session)

    async def _ask(self, session: dict, lang: str) -> dict[str, Any]:
        model = _configured_model()
        try:
            client = self.client_factory()
            model = getattr(client, "model", None) or model
            result: LLMResult = await asyncio.wait_for(
                asyncio.to_thread(naive_coach, session, lang, client), timeout=LLM_TIMEOUT_S
            )
        except Exception as exc:  # 失敗只記在 system1.error，主報告照出
            return self._block(model=model, lang=lang, error=_safe_error(exc))
        problem = _not_storable(result.text, SYSTEM1_TEXT_MAX)
        if problem is not None:
            return self._block(model=result.model, lang=lang, call_id=result.call_id, error=problem)
        return self._block(model=result.model, lang=lang, call_id=result.call_id, text=result.text)

    @staticmethod
    def _block(
        *,
        model: str,
        lang: str,
        text: str | None = None,
        call_id: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        return {
            "text": text,
            "model": model,
            "prompt_ref": PROMPT_REF,
            "call_id": call_id,
            "lang": lang,
            "error": error,
        }

    async def _save(self, ctx: JobContext, mcp: McpCaller, session: dict) -> None:
        session_id = ctx.session_id or session.get("session_id")
        try:
            await mcp.call_tool(
                SAVE_TOOL,
                {"user_id": ctx.user_id, "session_id": session_id, "report": ctx.report},
            )
        except Exception as exc:
            # 訊息不放參數值（server 回的錯誤可能回顯報告內容）
            raise StationError(
                "save_failed", f"{SAVE_TOOL} failed ({type(exc).__name__})"
            ) from None


station = System1Compare()
