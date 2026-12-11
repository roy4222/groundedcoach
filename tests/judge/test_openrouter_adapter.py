"""OpenRouterProvider：接 ROY-606 的 JudgeProvider 介面，經 service.ask_rep 與主 MCP server 走一遍。

HTTP 用 httpx.MockTransport，不打真 API；經 MCP 的那個測試拿掉金鑰，確定不會連網。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import anyio
import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.judge import service
from groundedcoach.judge.models import FrameRef, ProviderReply
from groundedcoach.judge.providers import available, get_provider
from groundedcoach.judge.providers.openrouter import (
    OpenRouterFailed,
    OpenRouterJudge,
    OpenRouterProvider,
    OpenRouterSettings,
)
from groundedcoach.standards.loader import load_standards

EXERCISES = Path(__file__).parent / "fixtures" / "exercises"  # 同 conftest.py 的測試題庫
EXERCISE = "judge_curl"
KEY = "fake-openrouter-key-for-tests-0123456789abcdef"
QUESTIONS = load_standards(EXERCISE, EXERCISES).questions


def _jpeg_bytes(w: int, h: int) -> bytes:
    ok, buf = cv2.imencode(".jpg", np.full((h, w, 3), 120, np.uint8))
    assert ok
    return buf.tobytes()


def _answers() -> dict:
    """judge_curl 題庫的 5 題都答（Decisions API 的格式）。"""
    return {
        "body_in_frame": {"type": "noul", "noul": 0.93},
        "arm_visible": {"type": "noul", "noul": 0.85, "confidence": 0.7},
        "upper_arm_swing": {
            "type": "choice",
            "choice": "none",
            "probabilities": {"none": 0.82, "slight": 0.1, "large": 0.05, "cannot_tell": 0.03},
            "confidence": 0.66,
        },
        "trunk_swing": {"type": "noul", "noul": 0.12},
        "control": {
            "type": "score",
            "score": 1.7,
            "probabilities": {"0": 0.05, "1": 0.2, "2": 0.75},
        },
    }


def _body(**over) -> dict:
    answers = _answers() | over
    return {
        "model": "cloudflare/clef-flash",
        "answers": {k: v for k, v in answers.items() if v is not None},
        "usage": {"input_tokens": 600, "output_tokens": 0, "cost": 0.00004},
        "id": "gen-dec-test",
        "provider": "Cloudflare",
    }


class FakeAPI:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request):
        self.requests.append(request)
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return httpx.Response(200, json=r)


def _provider(api: FakeAPI, tmp_path, **kw) -> OpenRouterProvider:
    kw.setdefault("fallback", None)
    s = OpenRouterSettings(cache_dir=tmp_path / "cache", retry_wait_s=0, **kw)
    judge = OpenRouterJudge(s, transport=httpx.MockTransport(api), api_key=lambda: KEY)
    return OpenRouterProvider(judge)


def _frames(tmp_path, w=480, h=640) -> list[FrameRef]:
    out = []
    for role in ("bottom", "mid", "top"):
        p = tmp_path / f"rep2_{role}.jpg"
        p.write_bytes(_jpeg_bytes(w, h))
        out.append(FrameRef(id=f"rep2_{role}", role=role, path=p))
    return out


# ---------- 介面 ----------


def test_openrouter_is_loaded_automatically_next_to_fake():
    assert {"fake", "openrouter"} <= set(available())
    assert available()["openrouter"] is OpenRouterProvider


def test_get_provider_builds_without_a_key_and_uses_judge_settings(judge_env, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    prov = get_provider(judge_env.settings(provider="openrouter", timeout_s=7))
    assert isinstance(prov, OpenRouterProvider)
    assert prov.judge.settings.timeout_s == 7
    assert prov.judge.cache.root == judge_env.runs_dir / "judge_cache"
    assert (prov.judge.settings.model, prov.judge.settings.fallback) == ("gemini", "jev")


def test_reply_uses_option_codes_of_each_question(tmp_path):
    api = FakeAPI(_body())
    reply = asyncio.run(_provider(api, tmp_path).ask(_frames(tmp_path), "ctx", QUESTIONS))
    assert isinstance(reply, ProviderReply)
    assert reply.model == "cloudflare/clef-flash"
    assert (reply.upstream, reply.cost_usd) == ("Cloudflare", 0.00004)
    a = reply.answers
    assert a["body_in_frame"].probabilities == {"true": 0.93, "false": 0.07}
    assert a["arm_visible"].raw_confidence == 0.7
    assert a["upper_arm_swing"].probabilities["cannot_tell"] == 0.03
    # score 題：API 的等級 "0".."2" 換成題庫的等級名（judge.models.options）
    assert a["control"].probabilities == {
        "uncontrolled": 0.05,
        "partly controlled": 0.2,
        "fully controlled": 0.75,
    }
    sent = json.loads(api.requests[0].content)
    assert sent["questions"]["control"]["criteria"] == [
        "uncontrolled",
        "partly controlled",
        "fully controlled",
    ]


def test_unanswered_question_is_left_out(tmp_path):
    api = FakeAPI(_body(trunk_swing={"type": "refusal"}, control=None))
    reply = asyncio.run(_provider(api, tmp_path).ask(_frames(tmp_path), "ctx", QUESTIONS))
    assert set(reply.answers) == {"body_in_frame", "arm_visible", "upper_arm_swing"}


def test_failure_raises_an_exception_named_after_the_reason(tmp_path):
    api = FakeAPI(_body())
    prov = _provider(api, tmp_path)
    with pytest.raises(OpenRouterFailed) as e:
        asyncio.run(prov.ask(_frames(tmp_path, 200, 200), "ctx", QUESTIONS))
    assert type(e.value).__name__ == "ImageTooSmall"
    assert e.value.reason == "image_too_small"
    assert "200×200" in str(e.value)
    assert api.requests == []


def test_http_timeout_raises_timeout_error(tmp_path):
    api = FakeAPI(httpx.ReadTimeout("slow"))
    with pytest.raises(TimeoutError):
        asyncio.run(_provider(api, tmp_path).ask(_frames(tmp_path), "ctx", QUESTIONS))
    assert len(api.requests) == 2  # 重試 1 次


# ---------- 經 606 的 service.ask_rep ----------


def _real_keyframes(judge_env, w=480, h=640):
    """judge_env 放的是不能解碼的假 JPEG；換成真的圖，OpenRouter 這邊才會送出去。"""
    for p in (judge_env.runs_dir / "keyframes").rglob("*.jpg"):
        p.write_bytes(_jpeg_bytes(w, h))


def _ask_rep(judge_env, prov):
    return anyio.run(
        lambda: service.ask_rep(
            "demo-bicep-0001",
            EXERCISE,
            2,
            judge_env.frame_ids(2),
            settings=judge_env.settings(),
            provider=prov,
        )
    )


def test_ask_rep_with_openrouter_end_to_end(judge_env, tmp_path):
    _real_keyframes(judge_env)
    api = FakeAPI(_body())
    results = _ask_rep(judge_env, _provider(api, tmp_path))
    assert len(api.requests) == 1
    by_q = {r["question_id"]: r for r in results}
    assert all(r["judgeable"] for r in results), results
    assert by_q["trunk_swing"]["verdict"] == "false"
    assert by_q["control"]["choice"] == "fully controlled"
    assert by_q["control"]["verdict"] == "fully controlled"
    assert all(r["model"] == "cloudflare/clef-flash" for r in results)
    (line,) = judge_env.log_lines()
    row = json.loads(line)
    assert (row["provider"], row["upstream"], row["outcome"]) == ("openrouter", "Cloudflare", "ok")
    assert row["cost_usd"] == 0.00004
    assert KEY not in line and "data:image" not in line


def test_ask_rep_small_frames_are_not_judgeable_with_reason_in_log(judge_env, tmp_path):
    _real_keyframes(judge_env, 200, 200)
    api = FakeAPI(_body())
    results = _ask_rep(judge_env, _provider(api, tmp_path))
    assert api.requests == []  # 送 OpenRouter 之前就擋下
    assert all(not r["judgeable"] and r["reason"] == "provider_error" for r in results)
    row = json.loads(judge_env.log_lines()[0])
    assert (row["outcome"], row["error_type"]) == ("provider_error", "ImageTooSmall")


def test_ask_rep_timeout_maps_to_timeout(judge_env, tmp_path):
    _real_keyframes(judge_env)
    api = FakeAPI(httpx.ReadTimeout("slow"))
    results = _ask_rep(judge_env, _provider(api, tmp_path))
    assert all(r["reason"] == "timeout" for r in results)


class SlowAPI:
    def __init__(self, delay_s: float):
        self.delay_s = delay_s
        self.requests: list[httpx.Request] = []

    async def __call__(self, request):
        self.requests.append(request)
        await asyncio.sleep(self.delay_s)
        return httpx.Response(200, json=_body())


def test_slow_model_through_service_ends_before_the_outer_timeout(judge_env, tmp_path):
    """provider 從 JudgeSettings 拿時限（2 秒），比 service 的 wait_for 早結束：重試過、留了紀錄。"""
    _real_keyframes(judge_env)
    api = SlowAPI(5)
    settings = judge_env.settings(provider="openrouter", timeout_s=2.0)
    prov = OpenRouterProvider.from_settings(settings)
    prov.judge._transport = httpx.MockTransport(api)
    prov.judge._api_key = lambda: KEY
    results = anyio.run(
        lambda: service.ask_rep(
            "demo-bicep-0001", EXERCISE, 2, judge_env.frame_ids(2), settings=settings, provider=prov
        )
    )
    assert all(r["reason"] == "timeout" for r in results)
    assert len(api.requests) == 2  # 主用逾時後重試 1 次，時間就用完了
    assert all(r["latency_ms"] < 2000 for r in results)
    assert list((judge_env.runs_dir / "judge_cache").rglob("*.json"))  # 逾時也有紀錄


def test_fallback_and_cache_are_marked_in_the_call_log(judge_env, tmp_path):
    _real_keyframes(judge_env)
    err = httpx.Response(429, json={"error": {"code": 429, "message": "slow down"}})

    class Api(FakeAPI):
        def __call__(self, request):
            self.requests.append(request)
            if json.loads(request.content)["model"] == "google/gemini-decision-1":
                return err
            return httpx.Response(200, json=_body())

    api = Api()
    prov = _provider(api, tmp_path, fallback="jev")
    results = _ask_rep(judge_env, prov)
    assert all(r["judgeable"] for r in results)
    _ask_rep(judge_env, prov)  # 同一下再問：jev 的回答從快取來；gemini 照樣先試
    rows = [json.loads(line) for line in judge_env.log_lines()]
    assert rows[0]["upstream"] == "Cloudflare [fallback from gemini]"
    assert rows[1]["upstream"] == "Cloudflare [cache] [fallback from gemini]"
    assert rows[1]["cost_usd"] == 0.0


def test_mcp_judge_ask_rep_selects_openrouter_by_env(judge_env, ask, monkeypatch):
    """GC_JUDGE_PROVIDER=openrouter 經主 MCP server；拿掉金鑰，所以不會連網、回不可判。"""
    _real_keyframes(judge_env)
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    results = ask(judge_env.args())
    assert results and all(r["reason"] == "provider_error" for r in results)
    row = json.loads(judge_env.log_lines()[0])
    assert (row["provider"], row["error_type"]) == ("openrouter", "NoApiKey")
