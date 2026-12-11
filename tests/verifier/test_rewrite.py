"""D6b3 改寫一次與固定句：可引用事實、數字守門、逾時、固定句涵蓋每個原因代碼。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from groundedcoach.errors import GCError
from groundedcoach.verifier.outcome import REASON_CODES
from groundedcoach.verifier.rewrite import (
    REWRITE_PROMPT,
    REWRITE_SCHEMA,
    Rewriter,
    build_facts,
    unknown_numbers,
)
from groundedcoach.verifier.rules_verifier import verify_claim
from groundedcoach.verifier.templates import CROSS_CHECK_CODES, TEMPLATES, template_for
from tests.fixtures.verifier import d6b3


class FakePrompts:
    """假的 MCP 讀取器：get_prompt 回 fastmcp GetPromptResult 的形狀。"""

    def __init__(
        self, text: str = "Rewrite the sentence so it only states supported facts."
    ) -> None:
        self.text = text
        self.calls: list[tuple[str, dict]] = []

    async def get_prompt(self, name: str, arguments: dict | None = None):
        self.calls.append((name, dict(arguments or {})))
        msg = SimpleNamespace(role="user", content=SimpleNamespace(type="text", text=self.text))
        return SimpleNamespace(messages=[msg])


def _claim(sid: str) -> dict:
    return next(c for c in d6b3.draft()["claims"] if c["id"] == sid)


def _rewriter(client, prompts=None, timeout_s: float = 2.0) -> Rewriter:
    return Rewriter(
        prompts or FakePrompts(),
        client,
        session_id=d6b3.SESSION_ID,
        lang="en",
        timeout_s=timeout_s,
    )


def _verdict(sid: str):
    return verify_claim(_claim(sid), d6b3.session(), d6b3.rules())


def test_every_reason_code_has_a_template_without_numbers():
    codes = set(REASON_CODES) | set(CROSS_CHECK_CODES)
    assert codes <= set(TEMPLATES), sorted(codes - set(TEMPLATES))
    for code in codes:
        text = template_for(code, topic="knee_valgus", view="side")
        assert unknown_numbers(text, {}) == [], (code, text)
    assert template_for("view_unobservable", topic="knee_alignment", view="side") == (
        "I can't judge knee alignment from a side view."
    )


def test_facts_hold_summary_rule_and_table_values_of_cited_reps():
    facts = build_facts(_claim("s2"), d6b3.session(), d6b3.rules())
    assert facts["reps_counted"] == 6
    assert facts["rule"] == {
        "rule_id": "trunk_swing",
        "feature": "trunk_swing_deg",
        "op": ">",
        "value": 10,
        "or": [{"feature": "shoulder_shift_norm", "op": ">", "value": 0.1}],
    }
    assert [r["rep"] for r in facts["rep_rows"]] == [4, 5]
    assert facts["rep_rows"][1]["trunk_swing_deg"] == 14.2


@pytest.mark.parametrize(
    ("text", "bad"),
    [
        ("You completed 6 reps.", []),
        ("Your torso swung 14.2 degrees on rep 5.", []),
        ("Your torso swung 14 degrees on rep 5.", []),  # 四捨五入到句子寫的位數
        ("Your torso swung 25 degrees on rep 5.", ["25"]),  # 驗收 4：事實裡沒有的數字
        ("Rest 45 seconds, then do 8 more reps.", ["45", "8"]),
        ("Your torso swung -5 degrees.", ["-5"]),
        ("Your shoulders shifted more than 0.1.", []),  # trunk_swing 的「或」條件門檻
    ],
)
def test_unknown_numbers(text, bad):
    facts = build_facts(_claim("s2"), d6b3.session(), d6b3.rules())
    assert unknown_numbers(text, facts) == bad


def test_rewrite_sends_mcp_prompt_plus_facts_and_calls_llm_once():
    client = d6b3.FakeRewriteClient(replies={d6b3.BAD_COUNT: "You completed 6 reps in this set."})
    prompts = FakePrompts("PROMPT-FROM-MCP v1")
    claim, verdict = _claim("s1"), _verdict("s1")
    facts = build_facts(claim, d6b3.session(), d6b3.rules())
    attempt = asyncio.run(_rewriter(client, prompts)(claim, verdict, facts))
    assert attempt.text == "You completed 6 reps in this set."
    assert attempt.problem is None and attempt.llm_calls == 1
    assert prompts.calls == [
        (
            REWRITE_PROMPT,
            {
                "session_id": d6b3.SESSION_ID,
                "claim_text": d6b3.BAD_COUNT,
                "reason_code": "count_contradicted",
            },
        )
    ]
    (call,) = client.calls
    assert call["role"] == "rewrite" and call["schema"] == REWRITE_SCHEMA
    assert call["messages"][0] == {"role": "user", "content": "PROMPT-FROM-MCP v1"}
    payload = json.loads(call["messages"][-1]["content"].split("\n", 1)[1])
    assert payload["sentence"] == d6b3.BAD_COUNT and payload["facts"]["reps_counted"] == 6


@pytest.mark.parametrize(
    ("client", "problem", "calls"),
    [
        (None, "llm_unavailable", 0),
        (SimpleNamespace(), "llm_unavailable", 0),  # 還沒有 achat_json 的舊 client
        (d6b3.FakeRewriteClient(delay_s=5.0), "llm_timeout", 1),  # 驗收 5
        (d6b3.FakeRewriteClient(error=GCError("both models failed")), "llm_error", 1),
    ],
)
def test_rewrite_without_working_llm_gives_no_text(client, problem, calls):
    attempt = asyncio.run(
        _rewriter(client, timeout_s=0.05)(_claim("s1"), _verdict("s1"), {"reps_counted": 6})
    )
    assert (attempt.text, attempt.problem, attempt.llm_calls) == (None, problem, calls)


def test_rewrite_without_prompt_does_not_call_llm():
    class Broken(FakePrompts):
        async def get_prompt(self, name, arguments=None):
            raise RuntimeError("prompt server down")

    client = d6b3.FakeRewriteClient()
    attempt = asyncio.run(_rewriter(client, Broken())(_claim("s1"), _verdict("s1"), {}))
    assert (attempt.text, attempt.problem, client.calls) == (None, "prompt_unavailable", [])
