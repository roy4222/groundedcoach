"""X16（ROY-665）步驟 1：每個用途（coach、rewrite、system1）各一組設定。"""

from __future__ import annotations

import asyncio
import json

import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.llm.client import FakeClient, OpenRouterClient, make_client
from groundedcoach.llm.settings import ROLES, load_role_settings
from groundedcoach.llm.system1 import naive_coach
from tests.llm.wire import (
    DEEPSEEK,
    MSGS,
    QWEN,
    REPORT_SCHEMA,
    VALID_REPORT,
    Wire,
    completion,
    server_error,
)

REWRITE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text"],
    "properties": {"text": {"type": "string"}},
}


def _reply(body):
    if "response_format" in body:
        name = body["response_format"]["json_schema"]["name"]
        data = VALID_REPORT if name == "coach" else {"text": "Keep your elbows still."}
        return completion(json.dumps(data), model=body["model"])
    return completion("Nice set!", model=body["model"])


def test_defaults_per_role():
    s = Settings()
    coach, rewrite, system1 = (load_role_settings(r, s) for r in ("coach", "rewrite", "system1"))
    assert ROLES == ("coach", "rewrite", "system1")
    assert (coach.model, coach.fallback_model) == (QWEN, DEEPSEEK)
    assert (rewrite.model, rewrite.fallback_model) == (QWEN, DEEPSEEK)
    assert system1.model == s.llm_model == DEEPSEEK  # 和期中同一顆
    assert system1.fallback_model is None and system1.structured is False
    for rs in (coach, rewrite):
        assert rs.structured is True and rs.reasoning is False
        assert rs.provider == "alibaba"  # 主用預設鎖 Alibaba（X16）
        assert rs.fallback_provider == "deepinfra/fp8"  # 備援鎖 DeepInfra（12/11 Boss 定案）
        assert rs.api_key_env == "OPENROUTER_API_KEY" and rs.base_url == s.llm_base_url
        assert rs.temperature == 0.2  # 和 X16 量測同條件


def test_three_roles_send_their_own_model(tmp_path, monkeypatch, fixtures_dir):
    monkeypatch.setenv("GC_LLM_COACH_MODEL", "acme/coach-1")
    monkeypatch.setenv("GC_LLM_REWRITE_MODEL", "acme/rewrite-1")
    monkeypatch.setenv("GC_LLM_SYSTEM1_MODEL", "acme/system1-1")
    monkeypatch.setenv("GC_LLM_REWRITE_PROVIDER", "deepinfra/fp8")
    wire = Wire(_reply)
    s = Settings(runs_dir=tmp_path)
    c = OpenRouterClient(s, http_client=wire.sync_client(), async_http_client=wire.async_client())
    session = json.loads((fixtures_dir / "session_sample.json").read_text())

    async def both():
        await c.achat_json(
            MSGS, role="coach", schema=REPORT_SCHEMA, session_id=None, prompt_ref="t"
        )
        await c.achat_json(
            MSGS, role="rewrite", schema=REWRITE_SCHEMA, session_id=None, prompt_ref="t"
        )

    asyncio.run(both())
    naive_coach(session, "en", c)
    assert wire.models == ["acme/coach-1", "acme/rewrite-1", "acme/system1-1"]
    coach_body, rewrite_body, system1_body = wire.requests
    # 換了主用模型又沒指定供應商：不套 Alibaba 的預設鎖（那家不一定有這顆）
    assert "order" not in coach_body["provider"]
    assert rewrite_body["provider"]["order"] == ["deepinfra/fp8"]
    assert set(system1_body) == {"model", "messages"}
    assert [r["role"] for r in c.logger.read_all()] == ["coach", "rewrite", "system1"]


def test_primary_lock_can_be_turned_off_or_changed(monkeypatch):
    monkeypatch.setenv("GC_LLM_COACH_PROVIDER", "")
    monkeypatch.setenv("GC_LLM_REWRITE_PROVIDER", "fireworks")
    s = Settings()
    assert load_role_settings("coach", s).provider is None
    assert load_role_settings("rewrite", s).provider == "fireworks"


def test_env_overrides_and_fallback_can_be_disabled(monkeypatch):
    monkeypatch.setenv("GC_LLM_COACH_FALLBACK", "")
    monkeypatch.setenv("GC_LLM_REWRITE_FALLBACK", "acme/backup")
    monkeypatch.setenv("GC_LLM_REWRITE_FALLBACK_PROVIDER", "fireworks")
    monkeypatch.setenv("GC_LLM_REWRITE_TIMEOUT", "7.5")
    monkeypatch.setenv("GC_LLM_REWRITE_MAX_TOKENS", "128")
    monkeypatch.setenv("GC_LLM_REWRITE_TEMPERATURE", "0.2")
    monkeypatch.setenv("GC_LLM_REWRITE_REASONING", "on")
    s = Settings()
    assert load_role_settings("coach", s).fallback_model is None
    rw = load_role_settings("rewrite", s)
    assert (rw.fallback_model, rw.fallback_provider) == ("acme/backup", "fireworks")
    assert (rw.timeout_sec, rw.max_tokens, rw.temperature, rw.reasoning) == (7.5, 128, 0.2, True)


def test_rewrite_options_reach_the_body(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_LLM_REWRITE_MAX_TOKENS", "128")
    monkeypatch.setenv("GC_LLM_REWRITE_TEMPERATURE", "0.2")
    wire = Wire(_reply)
    c = OpenRouterClient(Settings(runs_dir=tmp_path), async_http_client=wire.async_client())
    asyncio.run(
        c.achat_json(MSGS, role="rewrite", schema=REWRITE_SCHEMA, session_id=None, prompt_ref="t")
    )
    (body,) = wire.requests
    assert body["max_tokens"] == 128 and body["temperature"] == 0.2
    assert body["response_format"]["json_schema"]["name"] == "rewrite"


def test_system1_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_LLM_SYSTEM1_FALLBACK", QWEN)  # 沒有這個變數：設了也不理
    assert load_role_settings("system1", Settings()).fallback_model is None
    wire = Wire(lambda body: server_error(500))
    c = OpenRouterClient(Settings(runs_dir=tmp_path), http_client=wire.sync_client())
    c._sleep = lambda sec: None
    with pytest.raises(GCError, match="500"):
        c.chat(MSGS, mode="system1", lang="en", session_id=None, prompt_ref="system1_naive_v1")
    assert wire.models == [DEEPSEEK] * 3  # 只有期中那顆，重試 2 次，沒有換模型
    (row,) = c.logger.read_all()
    assert "500" in row["error"] and row["fallback_from"] is None


def test_system1_is_not_a_json_role(tmp_path):
    fc = FakeClient(settings=Settings(runs_dir=tmp_path))
    with pytest.raises(GCError, match="system1"):
        asyncio.run(
            fc.achat_json(
                MSGS, role="system1", schema=REPORT_SCHEMA, session_id=None, prompt_ref="t"
            )
        )


def test_unknown_role_rejected():
    with pytest.raises(GCError, match="unknown llm role"):
        load_role_settings("judge", Settings())


def test_make_client_role(tmp_path, monkeypatch):
    s = Settings(runs_dir=tmp_path)
    fc = make_client(s, fake=True, role="coach")
    assert isinstance(fc, FakeClient) and fc.role == "coach"
    real = make_client(s, fake=False)
    assert isinstance(real, OpenRouterClient) and real.role == "system1"
    assert real.model == s.llm_model
    monkeypatch.setenv("GC_LLM_COACH_MODEL", "acme/coach-1")
    assert make_client(s, fake=False, role="coach").model == "acme/coach-1"


def test_role_key_env_missing_is_reported_by_name(tmp_path, monkeypatch):
    monkeypatch.setenv("GC_LLM_REWRITE_KEY_ENV", "OTHER_ROUTER_KEY")
    monkeypatch.delenv("OTHER_ROUTER_KEY", raising=False)
    c = OpenRouterClient(Settings(runs_dir=tmp_path))
    with pytest.raises(MissingAPIKey, match="OTHER_ROUTER_KEY"):
        asyncio.run(
            c.achat_json(
                MSGS, role="rewrite", schema=REWRITE_SCHEMA, session_id=None, prompt_ref="t"
            )
        )


def test_smoke_fake_prints_json_and_row(tmp_path, monkeypatch, capsys):
    from groundedcoach.llm import smoke

    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path))
    assert smoke.main(["--role", "coach", "--fake"]) == 0
    out = capsys.readouterr().out
    body, rest = out.split("\n# ", 1)
    assert set(json.loads(body)) == {"overview", "tip"}
    row = json.loads(rest.splitlines()[1])
    assert row["role"] == "coach" and row["schema_ok"] is True and row["provider"] == "fake"
    assert row["model"] == QWEN


def test_smoke_without_key_exits_2(tmp_path, monkeypatch, capsys):
    from groundedcoach.llm import smoke

    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert smoke.main(["--role", "rewrite"]) == 2
    assert capsys.readouterr().err.startswith("MissingAPIKey: OPENROUTER_API_KEY not set")
