"""D6b3 改寫一次與固定句：可引用事實、數字守門、逾時、固定句涵蓋每個原因代碼。"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.llm.client import FakeClient
from groundedcoach.verifier.outcome import REASON_CODES
from groundedcoach.verifier.rewrite import (
    REWRITE_PROMPT,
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
        ("軀幹在第5下擺了25度，共6下。", ["25"]),  # 中文字緊貼數字也要查
        ("rep7 swung 99 degrees", ["7", "99"]),  # 緊貼英文字母也要查
        ("Do 3x10 next time.", ["3"]),  # 10 是規則門檻（在事實裡）
    ],
)
def test_unknown_numbers(text, bad):
    facts = build_facts(_claim("s2"), d6b3.session(), d6b3.rules())
    assert unknown_numbers(text, facts) == bad


def test_rewrite_sends_mcp_prompt_plus_facts_and_calls_llm_once(tmp_path):
    client = d6b3.fake_llm(tmp_path, {d6b3.BAD_COUNT: "You completed 6 reps in this set."})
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
    ((model, messages),) = client.json_calls  # X16 FakeClient：真的送出 1 次
    assert model == attempt.model == client.roles["rewrite"].model  # 主用一次就成功，沒走備援
    assert messages[0] == {"role": "user", "content": "PROMPT-FROM-MCP v1"}
    payload = json.loads(messages[-1]["content"].split("\n", 1)[1])
    assert payload["sentence"] == d6b3.BAD_COUNT and payload["facts"]["reps_counted"] == 6
    (row,) = client.logger.read_all()  # call log 照 X16 記：用途 rewrite、格式合格
    assert (row["role"], row["prompt_ref"], row["schema_ok"]) == ("rewrite", REWRITE_PROMPT, True)
    assert row["session_id"] == d6b3.SESSION_ID


@pytest.mark.parametrize(
    ("make", "problem", "calls"),
    [
        (lambda tmp: None, "llm_unavailable", 0),
        (lambda tmp: SimpleNamespace(), "llm_unavailable", 0),  # 還沒有 achat_json 的舊 client
        (lambda tmp: d6b3.fake_llm(tmp, delay_s=5.0), "llm_timeout", 1),  # 驗收 5
        # 主用、備援都失敗（X16 丟 GCError）
        (lambda tmp: d6b3.fake_llm(tmp, error=GCError("upstream timed out")), "llm_error", 1),
    ],
)
def test_rewrite_without_working_llm_gives_no_text(tmp_path, make, problem, calls):
    attempt = asyncio.run(
        _rewriter(make(tmp_path), timeout_s=0.05)(_claim("s1"), _verdict("s1"), {"reps_counted": 6})
    )
    assert (attempt.text, attempt.problem, attempt.llm_calls) == (None, problem, calls)


def test_rewrite_uses_x16_fallback_when_primary_fails(tmp_path):
    """主用 Qwen 失敗時由 X16 的 client 換備援 DeepSeek；對這一站來說仍是「改寫一次」。"""

    client = FakeClient(settings=Settings(runs_dir=tmp_path))
    rs = client.roles["rewrite"]
    assert rs.fallback_model  # 預設有備援（X16：主用 Qwen、備援 DeepSeek）

    def reply(messages, model):
        if model == rs.model:
            return GCError("primary timed out")
        return {"text": "You completed 6 reps in this set."}

    client.json_reply = reply
    attempt = asyncio.run(_rewriter(client)(_claim("s1"), _verdict("s1"), {}))
    assert (attempt.text, attempt.llm_calls) == ("You completed 6 reps in this set.", 1)
    assert attempt.model == rs.fallback_model
    assert [m for m, _ in client.json_calls] == [rs.model, rs.fallback_model]


def test_rewrite_without_prompt_does_not_call_llm(tmp_path):
    class Broken(FakePrompts):
        async def get_prompt(self, name, arguments=None):
            raise RuntimeError("prompt server down")

    client = d6b3.fake_llm(tmp_path)
    attempt = asyncio.run(_rewriter(client, Broken())(_claim("s1"), _verdict("s1"), {}))
    assert (attempt.text, attempt.problem, client.json_calls) == (None, "prompt_unavailable", [])


def test_facts_skip_evidence_rep_that_cannot_be_a_table_key():
    claim = {**_claim("s2"), "evidence": [{"rep": [4, 5], "field": "trunk_swing_deg", "value": 1}]}
    facts = build_facts(claim, d6b3.session(), d6b3.rules())
    assert facts["rep_rows"] == []


def test_slow_prompt_counts_against_the_rewrite_timeout(tmp_path):
    """取提示詞卡住也算在逾時裡：不會一直等，不叫語言模型，交給固定句。"""

    class Slow(FakePrompts):
        async def get_prompt(self, name, arguments=None):
            await asyncio.sleep(5)

    client = d6b3.fake_llm(tmp_path)
    attempt = asyncio.run(
        _rewriter(client, Slow(), timeout_s=0.05)(_claim("s1"), _verdict("s1"), {})
    )
    assert (attempt.text, attempt.problem, client.json_calls) == (None, "prompt_unavailable", [])


def test_prompt_and_llm_share_one_rewrite_timeout(tmp_path):
    """GC_VERIFIER_REWRITE_TIMEOUT 是一句改寫的總時間（取提示詞＋語言模型），不是各算一次。"""

    class SlowPrompts(FakePrompts):
        async def get_prompt(self, name, arguments=None):
            await asyncio.sleep(0.2)
            return await super().get_prompt(name, arguments)

    client = d6b3.fake_llm(
        tmp_path, {d6b3.BAD_COUNT: "You completed 6 reps in this set."}, delay_s=0.2
    )
    attempt = asyncio.run(
        _rewriter(client, SlowPrompts(), timeout_s=0.3)(_claim("s1"), _verdict("s1"), {})
    )
    assert (attempt.text, attempt.problem) == (None, "llm_timeout")
