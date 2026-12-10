"""System 1（D1）：rep table JSON → 簡單 prompt → LLM。刻意不加防護。"""

from __future__ import annotations

from groundedcoach.llm.client import LLMClient, LLMResult
from groundedcoach.llm.prompts import system1_naive_messages


def naive_coach(session: dict, lang: str, client: LLMClient) -> LLMResult:
    return client.chat(
        system1_naive_messages(session, lang),
        mode="system1",
        lang=lang,
        session_id=session.get("session_id"),
        prompt_ref="system1_naive_v1",
    )
