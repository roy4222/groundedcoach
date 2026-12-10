"""T3：client、成本、call log（AC-19、AC-20、AC-21）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import openai
import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.llm import client as client_mod
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.client import FakeClient, OpenRouterClient, make_client
from groundedcoach.llm.cost import cost_usd
from groundedcoach.llm.system1 import naive_coach
from groundedcoach.schema import LLM_CALL_FIELDS

TEST_KEY = "sk-or-TEST-1234"  # 短於 scan_public 的金鑰樣式門檻
KEY_PART = TEST_KEY.removeprefix("sk-or-")  # 金鑰的一段：連部分外洩也要抓到


@pytest.fixture
def session(fixtures_dir):
    return json.loads((fixtures_dir / "session_sample.json").read_text())


def _ns(obj):
    """dict → 巢狀 SimpleNamespace（像 openai 回傳物件那樣用屬性取）。"""
    if isinstance(obj, dict):
        return SimpleNamespace(**{k: _ns(v) for k, v in obj.items()})
    if isinstance(obj, list):
        return [_ns(v) for v in obj]
    return obj


class _FakeOpenAI:
    """取代 openai.OpenAI：記下建構參數，chat.completions.create 依序回 responses。"""

    instances: list[_FakeOpenAI] = []

    def __init__(self, responses, **kwargs):
        self.kwargs = kwargs
        self.requests: list[dict] = []
        self._responses = list(responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        _FakeOpenAI.instances.append(self)

    def _create(self, **req):
        self.requests.append(req)
        r = self._responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _patch_openai(monkeypatch, responses):
    _FakeOpenAI.instances = []
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: _FakeOpenAI(responses, **kw))


def test_cost_usd():
    assert cost_usd(1000, 500, 0.15, 0.60) == 0.00045
    assert cost_usd(0, 0, 0.15, 0.60) == 0


def test_fake_logs(session, tmp_path, monkeypatch):
    """AC-19：FakeClient 跑 System 1，log 一列、欄位順序與值正確。"""
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    res = naive_coach(session, "en", FakeClient(prompt_tokens=1000, completion_tokens=500))
    assert res.text == "FAKE"
    assert res.cost_usd == 0.00045
    assert res.latency_ms > 0
    lines = (tmp_path / "runs" / "llm_calls.jsonl").read_text().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert tuple(row) == LLM_CALL_FIELDS
    assert row["mode"] == "system1"
    assert row["prompt_ref"] == "system1_naive_v1"
    assert row["n_images"] == 0
    assert row["session_id"] == "sample-bicep-0001"
    assert row["prompt_tokens"] == 1000 and row["completion_tokens"] == 500
    assert row["cost_usd"] == 0.00045 and row["cost_usd_reported"] is None
    assert row["text"] == "FAKE" and row["lang"] == "en"


def test_fake_records_calls_and_callable_reply(tmp_path):
    s = Settings(runs_dir=tmp_path)
    fc = FakeClient(lambda msgs: f"n={len(msgs)}", settings=s)
    res = fc.chat(
        [{"role": "user", "content": "hi"}],
        mode="system1",
        lang="zh",
        session_id=None,
        prompt_ref="system1_naive_v1",
    )
    assert res.text == "n=1"
    assert fc.calls == [[{"role": "user", "content": "hi"}]]
    assert CallLogger(tmp_path / "llm_calls.jsonl", s).read_all()[0]["text"] == "n=1"


def test_missing_key(monkeypatch, tmp_path):
    """AC-20：沒 key ⇒ 建構時 MissingAPIKey，且沒碰 openai.OpenAI。"""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("GC_ENV_FILE", "/nonexistent")

    def _boom(**kw):
        raise AssertionError("openai.OpenAI must not be constructed without a key")

    monkeypatch.setattr(openai, "OpenAI", _boom)
    with pytest.raises(MissingAPIKey, match="OPENROUTER_API_KEY"):
        OpenRouterClient(Settings(runs_dir=tmp_path))
    with pytest.raises(MissingAPIKey, match="OPENROUTER_API_KEY"):
        make_client(Settings(runs_dir=tmp_path), fake=False)
    assert isinstance(make_client(Settings(runs_dir=tmp_path), fake=True), FakeClient)


def test_key_not_leaked(monkeypatch, tmp_path, capsys, fixtures_dir, session):
    """AC-21：key 不進 log、不進 stdout／stderr；logger 拒絕含 key 的列。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", TEST_KEY)
    resp = _ns(json.loads((fixtures_dir / "llm" / "fake_completion.json").read_text()))
    _patch_openai(monkeypatch, [resp])
    s = Settings(runs_dir=tmp_path)
    c = OpenRouterClient(s)
    res = naive_coach(session, "en", c)

    fake = _FakeOpenAI.instances[0]
    assert fake.kwargs == {"base_url": s.llm_base_url, "api_key": TEST_KEY}
    assert fake.requests[0]["model"] == s.llm_model
    assert res.text == "Nice set! Keep your elbows tucked."
    assert res.cost_usd == 0.00045 and res.usage.cost_reported == 0.00046
    assert res.model == s.llm_model

    log_text = (tmp_path / "llm_calls.jsonl").read_text()
    row = json.loads(log_text)
    assert tuple(row) == LLM_CALL_FIELDS and row["cost_usd_reported"] == 0.00046
    out = capsys.readouterr()
    for blob in (log_text, out.out, out.err, repr(res)):
        assert KEY_PART not in blob

    with pytest.raises(GCError) as ei:
        c.logger.append({**row, "text": TEST_KEY})
    assert KEY_PART not in str(ei.value)
    assert len((tmp_path / "llm_calls.jsonl").read_text().splitlines()) == 1


def test_logger_rejects_image_data_and_unknown_fields(tmp_path):
    lg = CallLogger(tmp_path / "x.jsonl", Settings(runs_dir=tmp_path))
    with pytest.raises(GCError, match="data:image"):
        lg.append({"call_id": "a", "text": "data:image/jpeg;base64,AAAA"})
    with pytest.raises(GCError, match="unknown"):
        lg.append({"call_id": "a", "image": "x"})
    lg.append({"call_id": "a"})
    assert lg.read_all() == [{k: ("a" if k == "call_id" else None) for k in LLM_CALL_FIELDS}]


def test_missing_usage_warns_once(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", TEST_KEY)
    resp = _ns({"choices": [{"message": {"content": "ok"}}]})
    resp.usage = None
    _patch_openai(monkeypatch, [resp, resp])
    c = OpenRouterClient(Settings(runs_dir=tmp_path))
    for _ in range(2):
        r = c.chat([], mode="system1", lang="en", session_id=None, prompt_ref="system1_naive_v1")
        assert r.usage.prompt_tokens == 0 and r.cost_usd == 0 and r.usage.cost_reported is None
    assert capsys.readouterr().err.count("no usage") == 1


def test_http_error_retries_then_gcerror(monkeypatch, tmp_path):
    """§9：HTTP 錯誤重試 2 次（1 s、2 s）後 GCError，log 仍寫一列 text=""、tokens 0。"""
    monkeypatch.setenv("OPENROUTER_API_KEY", TEST_KEY)
    import httpx

    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    err = openai.APIStatusError(
        "upstream busy", response=httpx.Response(503, request=req), body=None
    )
    _patch_openai(monkeypatch, [err, err, err])
    c = OpenRouterClient(Settings(runs_dir=tmp_path))
    sleeps: list[float] = []
    c._sleep = sleeps.append
    with pytest.raises(GCError, match="llm call failed: 503"):
        c.chat([], mode="system1", lang="en", session_id="s1", prompt_ref="system1_naive_v1")
    assert sleeps == list(client_mod.RETRY_DELAYS_SEC) == [1.0, 2.0]
    assert len(_FakeOpenAI.instances[0].requests) == 3
    (row,) = c.logger.read_all()
    assert row["text"] == "" and row["prompt_tokens"] == 0 and row["session_id"] == "s1"


def test_retry_then_success(monkeypatch, tmp_path, fixtures_dir):
    monkeypatch.setenv("OPENROUTER_API_KEY", TEST_KEY)
    resp = _ns(json.loads((fixtures_dir / "llm" / "fake_completion.json").read_text()))
    _patch_openai(monkeypatch, [openai.APIConnectionError(request=None), resp])
    c = OpenRouterClient(Settings(runs_dir=tmp_path))
    c._sleep = lambda s: None
    r = c.chat([], mode="system1", lang="en", session_id=None, prompt_ref="system1_naive_v1")
    assert r.text.startswith("Nice set") and len(c.logger.read_all()) == 1
