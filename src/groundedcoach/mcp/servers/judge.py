"""Judge 子 server（ROY-606 D3a）：問某一下的固定選項題，回每題的選項機率、能不能判。

主 server 掃描 mcp/servers/ 時讀 NAMESPACE 與 server，`mount(server, namespace=NAMESPACE)`（D1a）。
本地名 ask_rep → 掛載後 judge_ask_rep；參數以命名表正本 contracts/mcp/judge.json 為準。
用哪個模型由 GC_JUDGE_PROVIDER 決定（預設假模型），每次呼叫都重讀設定。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from groundedcoach.errors import GCError
from groundedcoach.judge import service

NAMESPACE = "judge"

server = FastMCP(NAMESPACE)


@server.tool(
    name="ask_rep",
    annotations={"readOnlyHint": True},
    description=(
        "Ask the fixed-choice form questions about one rep. Returns, per question: choice, "
        "probabilities of every option, confidence, verdict (cannot_tell when the probability "
        "is between the thresholds), judgeable (false when the body is not visible, the model "
        "timed out or failed; see reason), used_frames and latency_ms. Keyframes are passed by "
        "id; the result never embeds images."
    ),
)
async def ask_rep(
    session_id: Annotated[str, Field(description="分析結果的代號")],
    exercise: Annotated[str, Field(description="動作 id，用來找題庫")],
    rep: Annotated[int, Field(description="第幾下（從 1 起）")],
    keyframe_ids: Annotated[list[str], Field(description="session.keyframes[].id，例 rep3_bottom")],
    question_ids: Annotated[
        list[str] | None,
        Field(description="要問的題號；不給就問這個動作題庫的全部題目"),
    ] = None,
) -> list[dict[str, Any]]:
    try:
        return await service.ask_rep(session_id, exercise, rep, keyframe_ids, question_ids)
    except GCError as e:
        raise ToolError(str(e)) from None
