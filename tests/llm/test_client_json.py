"""X16（ROY-665）步驟 1：achat_json、備援、守門、逾時。

網路一律用 tests/llm/wire.py 的假傳輸攔下；openai SDK 與 client 都是真的在跑。
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace

import jsonschema
import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.llm import client as client_mod
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.client import FakeClient, OpenRouterClient
from groundedcoach.llm.settings import load_role_settings
from groundedcoach.llm.system1 import naive_coach
from groundedcoach.schema import LLM_CALL_FIELDS
from tests.llm.wire import (
    DEEPSEEK,
    KEY_PART,
    MSGS,
    QWEN,
    REPORT_SCHEMA,
    TEST_KEY,
    VALID_REPORT,
    Wire,
    completion,
    server_error,
)

MIDTERM_FIELDS = (
    "call_id", "ts", "model", "mode", "lang", "session_id", "prompt_ref",
    "prompt_tokens", "completion_tokens", "cost_usd", "cost_usd_reported", "latency_ms",
    "n_images", "text",
)  # fmt: skip
NEW_FIELDS = (
    "role", "provider", "reasoning_tokens", "finish_reason", "schema_ok", "error", "fallback_from",
)  # fmt: skip


def _ask(client, role="coach", schema=REPORT_SCHEMA, session_id="s1"):
    return asyncio.run(
        client.achat_json(
            MSGS, role=role, schema=schema, session_id=session_id, prompt_ref="test_v1"
        )
    )


def _ok(body):
    return completion(json.dumps(VALID_REPORT), model=body["model"])


def _client(tmp_path, wire, no_sleep=None, **role_overrides):
    s = Settings(runs_dir=tmp_path)
    roles = None
    if role_overrides:
        roles = {"coach": replace(load_role_settings("coach", s), **role_overrides)}
    c = OpenRouterClient(s, async_http_client=wire.async_client(), role_settings=roles)
    if no_sleep is not None:
        c._asleep = no_sleep
    return c


# ---- 1. FakeClient ----


def test_fake_achat_json_passes_schema(tmp_path):
    fc = FakeClient(settings=Settings(runs_dir=tmp_path))
    r = _ask(fc)
    jsonschema.validate(r.data, REPORT_SCHEMA)
    assert json.loads(r.text) == r.data
    assert r.model == QWEN and r.fallback_from is None and r.role == "coach"
    (row,) = fc.logger.read_all()
    assert row["schema_ok"] is True and row["role"] == "coach" and row["provider"] == "fake"
    assert row["mode"] == "coach" and row["prompt_ref"] == "test_v1"


def test_fake_broken_json_retries_once_then_fallback_then_format_error(tmp_path):
    seen: list[str] = []

    def broken(messages, model):
        seen.append(model)
        return '{"overview": "cut off'

    fc = FakeClient(json_reply=broken, settings=Settings(runs_dir=tmp_path))
    with pytest.raises(GCError, match="format") as ei:
        _ask(fc)
    assert "json" in str(ei.value).lower()
    assert seen == [QWEN, QWEN, DEEPSEEK]  # 主用 2 次（格式重試 1 次）→ 備援 1 次
    rows = fc.logger.read_all()
    assert [r["schema_ok"] for r in rows] == [False, False, False]
    assert [r["fallback_from"] for r in rows] == [None, None, QWEN]
    assert all(r["error"] for r in rows)


def test_fake_bad_once_then_good_does_not_fall_back(tmp_path):
    replies = iter(['{"overview": 1}', VALID_REPORT])
    seen: list[str] = []

    def flaky(messages, model):
        seen.append(model)
        return next(replies)

    fc = FakeClient(json_reply=flaky, settings=Settings(runs_dir=tmp_path))
    r = _ask(fc)
    assert r.data == VALID_REPORT and seen == [QWEN, QWEN] and r.fallback_from is None
    assert [row["schema_ok"] for row in fc.logger.read_all()] == [False, True]


# ---- 2. 參數真的送出去 ----


def test_json_request_body_carries_format_reasoning_provider(tmp_path):
    wire = Wire(_ok)
    r = _ask(_client(tmp_path, wire))
    (body,) = wire.requests
    print("INTERCEPTED coach body:", json.dumps(body, ensure_ascii=False))
    assert wire.urls == ["https://openrouter.ai/api/v1/chat/completions"]
    assert body["model"] == QWEN and body["messages"] == MSGS
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "coach", "strict": True, "schema": REPORT_SCHEMA},
    }
    assert body["reasoning"] == {"enabled": False}
    assert body["provider"]["require_parameters"] is True
    assert body["provider"]["data_collection"] == "deny"
    # 主用預設鎖 Alibaba（X16 量測後 PM 代 Boss 決定，12/11）
    assert body["provider"]["order"] == ["alibaba"]
    assert body["provider"]["allow_fallbacks"] is False
    assert r.data == VALID_REPORT and r.provider == "TestProvider"


def test_provider_lock_is_sent(tmp_path):
    wire = Wire(_ok)
    _ask(_client(tmp_path, wire, provider="alibaba"))
    prov = wire.requests[0]["provider"]
    assert prov["order"] == ["alibaba"] and prov["allow_fallbacks"] is False


def test_system1_body_is_only_model_and_messages(tmp_path, fixtures_dir):
    session = json.loads((fixtures_dir / "session_sample.json").read_text())
    wire = Wire(lambda body: completion("Nice set!", model=body["model"]))
    s = Settings(runs_dir=tmp_path)
    c = OpenRouterClient(s, http_client=wire.sync_client())  # role 預設 system1
    res = naive_coach(session, "en", c)
    (body,) = wire.requests
    print("INTERCEPTED system1 body:", json.dumps(body, ensure_ascii=False)[:300], "…")
    assert set(body) == {"model", "messages"}
    assert body["model"] == s.llm_model == DEEPSEEK
    assert res.text == "Nice set!"
    (row,) = c.logger.read_all()
    assert row["role"] == "system1" and row["mode"] == "system1"
    assert row["provider"] == "TestProvider" and row["reasoning_tokens"] == 0
    assert row["schema_ok"] is None and row["fallback_from"] is None


# ---- 4. 備援（先紅後綠）----


def _primary_down(body):
    return server_error(500) if body["model"] == QWEN else _ok(body)


def test_fallback_red_without_fallback_green_with_fallback(tmp_path, no_sleep):
    # 紅：沒設備援 → 主用 500 重試 2 次後丟錯
    red_wire = Wire(_primary_down)
    red = _client(tmp_path / "red", red_wire, no_sleep, fallback_model=None)
    with pytest.raises(GCError, match="500"):
        _ask(red)
    assert red_wire.models == [QWEN] * 3
    assert no_sleep.slept == list(client_mod.RETRY_DELAYS_SEC) == [1.0, 2.0]

    # 綠：預設設定有備援 → 換 DeepSeek 叫一次就成功
    wire = Wire(_primary_down)
    c = _client(tmp_path / "green", wire, no_sleep)
    r = _ask(c)
    assert wire.models == [QWEN, QWEN, QWEN, DEEPSEEK]
    assert r.model == DEEPSEEK and r.fallback_from == QWEN and r.data == VALID_REPORT
    first, second = c.logger.read_all()
    assert first["model"] == QWEN and "500" in first["error"] and first["schema_ok"] is None
    assert second["model"] == DEEPSEEK and second["fallback_from"] == QWEN
    assert second["schema_ok"] is True and second["error"] is None


def test_fallback_also_fails_raises(tmp_path, no_sleep):
    wire = Wire(lambda body: server_error(503))
    with pytest.raises(GCError, match="503"):
        _ask(_client(tmp_path, wire, no_sleep))
    assert wire.models == [QWEN] * 3 + [DEEPSEEK] * 3


def test_fallback_locks_deepinfra_by_default_and_is_swappable_by_env(
    tmp_path, no_sleep, monkeypatch
):
    """備援預設 DeepSeek 鎖 DeepInfra（12/11 Boss 定案）；模型與供應商都能用環境變數換。"""
    wire = Wire(_primary_down)
    _ask(_client(tmp_path / "default", wire, no_sleep))
    assert wire.models[-1] == DEEPSEEK
    assert wire.requests[0]["provider"]["order"] == ["alibaba"]
    assert wire.requests[-1]["provider"]["order"] == ["deepinfra/fp8"]
    assert wire.requests[-1]["provider"]["allow_fallbacks"] is False

    # 換了備援模型又沒指定供應商：不套 DeepInfra 的預設鎖
    monkeypatch.setenv("GC_LLM_COACH_FALLBACK", "acme/backup-1")
    wire2 = Wire(_primary_down)
    r = _ask(_client(tmp_path / "env", wire2, no_sleep))
    assert wire2.models == [QWEN] * 3 + ["acme/backup-1"]
    assert "order" not in wire2.requests[-1]["provider"]
    assert r.fallback_from == QWEN

    # 預設的 DeepSeek，但供應商設成空字串＝不鎖
    monkeypatch.delenv("GC_LLM_COACH_FALLBACK")
    monkeypatch.setenv("GC_LLM_COACH_FALLBACK_PROVIDER", "")
    wire3 = Wire(_primary_down)
    _ask(_client(tmp_path / "unlock", wire3, no_sleep))
    assert wire3.models[-1] == DEEPSEEK and "order" not in wire3.requests[-1]["provider"]


def test_fallback_has_its_own_provider_lock(tmp_path, no_sleep):
    wire = Wire(_primary_down)
    _ask(_client(tmp_path, wire, no_sleep, provider="alibaba", fallback_provider="deepinfra/fp8"))
    assert wire.requests[0]["provider"]["order"] == ["alibaba"]
    assert wire.requests[-1]["provider"]["order"] == ["deepinfra/fp8"]


# ---- 5. 守門保留（先紅後綠）----


def test_reply_containing_key_is_refused(tmp_path, capsys):
    wire = Wire(
        lambda body: completion(
            json.dumps({**VALID_REPORT, "overview": TEST_KEY}), model=body["model"]
        )
    )
    c = _client(tmp_path, wire)
    with pytest.raises(GCError, match="API key") as ei:
        _ask(c)
    log = tmp_path / "llm_calls.jsonl"
    assert not log.exists() or KEY_PART not in log.read_text()
    out = capsys.readouterr()
    for blob in (str(ei.value), out.out, out.err):
        assert KEY_PART not in blob


def test_reply_containing_image_data_is_refused(tmp_path):
    img = {**VALID_REPORT, "overview": "data:image/png;base64,AAAA"}
    wire = Wire(lambda body: completion(json.dumps(img), model=body["model"]))
    c = _client(tmp_path, wire)
    with pytest.raises(GCError, match="data:image"):
        _ask(c)
    assert c.logger.read_all() == []


def test_error_echoing_key_is_scrubbed_before_logging(tmp_path, no_sleep):
    """新的 error 欄是新的外洩路徑：伺服器把金鑰回顯在錯誤訊息裡，紀錄與例外都不能帶到。"""
    wire = Wire(lambda body: server_error(401, f"invalid key {TEST_KEY}"))
    c = _client(tmp_path, wire, no_sleep, fallback_model=None)
    with pytest.raises(GCError, match="401") as ei:
        _ask(c)
    assert KEY_PART not in str(ei.value)
    (row,) = c.logger.read_all()  # 有寫進去（金鑰已遮掉），不是被守門擋掉
    assert "401" in row["error"] and "***" in row["error"]
    assert KEY_PART not in (tmp_path / "llm_calls.jsonl").read_text()


def test_log_fields_append_only_and_old_log_still_reads(tmp_path):
    assert LLM_CALL_FIELDS[: len(MIDTERM_FIELDS)] == MIDTERM_FIELDS
    assert LLM_CALL_FIELDS[len(MIDTERM_FIELDS) :] == NEW_FIELDS

    path = tmp_path / "llm_calls.jsonl"
    old = {k: None for k in MIDTERM_FIELDS} | {"call_id": "old1", "model": DEEPSEEK, "text": "hi"}
    path.write_text(json.dumps(old) + "\n")  # 期中格式的一列（14 欄）
    lg = CallLogger(path, Settings(runs_dir=tmp_path))
    lg.append({"call_id": "new1", "role": "coach", "schema_ok": True})
    rows = lg.read_all()
    assert [r["call_id"] for r in rows] == ["old1", "new1"]
    assert tuple(rows[0]) == LLM_CALL_FIELDS  # 舊列補上新欄（None）
    assert rows[0]["text"] == "hi" and all(rows[0][k] is None for k in NEW_FIELDS)
    assert rows[1]["role"] == "coach" and rows[1]["schema_ok"] is True


# ---- 6. 逾時 ----


def test_timeout_raises_logs_one_row_and_does_not_block_loop(tmp_path, no_sleep):
    async def slow(body):
        await asyncio.sleep(5)
        return _ok(body)

    wire = Wire(slow)
    c = _client(tmp_path, wire, no_sleep, fallback_model=None, timeout_sec=0.2)

    async def main():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        t = asyncio.create_task(ticker())
        t0 = time.perf_counter()
        with pytest.raises(GCError, match="timed out"):
            await c.achat_json(
                MSGS, role="coach", schema=REPORT_SCHEMA, session_id="s1", prompt_ref="test_v1"
            )
        elapsed = time.perf_counter() - t0
        t.cancel()
        return ticks, elapsed

    ticks, elapsed = asyncio.run(main())
    assert elapsed < 2.0  # 沒等滿 5 秒
    assert ticks >= 5  # 等的時候另一個 coroutine 照跑
    assert wire.models == [QWEN]  # 逾時不重試，直接換備援（這裡沒設備援）
    (row,) = c.logger.read_all()
    assert "timed out" in row["error"] and row["latency_ms"] >= 200
    assert row["text"] == "" and row["schema_ok"] is None


def test_timeout_goes_to_fallback(tmp_path, no_sleep):
    async def primary_slow(body):
        if body["model"] == QWEN:
            await asyncio.sleep(5)
        return _ok(body)

    wire = Wire(primary_slow)
    r = _ask(_client(tmp_path, wire, no_sleep, timeout_sec=0.2))
    assert wire.models == [QWEN, DEEPSEEK] and r.fallback_from == QWEN


# ---- 其他：紀錄欄位 ----


def test_json_row_records_provider_reasoning_finish(tmp_path):
    wire = Wire(
        lambda body: completion(
            json.dumps(VALID_REPORT), model=body["model"], provider="Alibaba", reasoning_tokens=7
        )
    )
    r = _ask(_client(tmp_path, wire))
    assert r.reasoning_tokens == 7 and r.usage.cost_reported == 0.0001
    (row,) = OpenRouterClient(Settings(runs_dir=tmp_path)).logger.read_all()
    assert tuple(row) == LLM_CALL_FIELDS
    assert row["provider"] == "Alibaba" and row["reasoning_tokens"] == 7
    assert row["finish_reason"] == "stop" and row["schema_ok"] is True
    assert row["cost_usd_reported"] == 0.0001 and row["n_images"] == 0
    assert json.loads(row["text"]) == VALID_REPORT


def test_missing_reasoning_details_logged_as_none(tmp_path):
    wire = Wire(
        lambda body: completion(
            json.dumps(VALID_REPORT), model=body["model"], provider=None, reasoning_tokens=None
        )
    )
    r = _ask(_client(tmp_path, wire))
    assert r.reasoning_tokens is None and r.provider is None
