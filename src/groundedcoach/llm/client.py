"""LLM client：OpenRouter（openai SDK）與 FakeClient，兩者都寫同一份 call log（docs/spec.md §6.3）。

api key 只從 Settings.api_key 讀，只交給 openai.OpenAI；不印、不寫 log。
"""

from __future__ import annotations

import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

import openai

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.cost import cost_usd

RETRY_DELAYS_SEC = (1.0, 2.0)  # 失敗後重試 2 次（§9）


@dataclass
class Usage:
    prompt_tokens: int
    completion_tokens: int
    cost_reported: float | None


@dataclass
class LLMResult:
    text: str
    usage: Usage
    cost_usd: float
    latency_ms: float
    model: str
    call_id: str


class LLMClient(Protocol):
    def chat(
        self,
        messages: list[dict],
        *,
        mode: str,
        lang: str,
        session_id: str | None,
        prompt_ref: str,
        n_images: int = 0,
    ) -> LLMResult: ...


def _new_call_id() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _LoggingClient:
    """共用：算成本、組 LLMResult、寫一列 log。"""

    settings: Settings
    logger: CallLogger

    def _finish(
        self,
        *,
        text: str,
        usage: Usage,
        latency_ms: float,
        model: str,
        mode: str,
        lang: str,
        session_id: str | None,
        prompt_ref: str,
        n_images: int,
    ) -> LLMResult:
        cost = cost_usd(
            usage.prompt_tokens,
            usage.completion_tokens,
            self.settings.price_in_per_m,
            self.settings.price_out_per_m,
        )
        result = LLMResult(
            text=text,
            usage=usage,
            cost_usd=cost,
            latency_ms=latency_ms,
            model=model,
            call_id=_new_call_id(),
        )
        self.logger.append(
            {
                "call_id": result.call_id,
                "ts": _now(),
                "model": model,
                "mode": mode,
                "lang": lang,
                "session_id": session_id,
                "prompt_ref": prompt_ref,
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "cost_usd": cost,
                "cost_usd_reported": usage.cost_reported,
                "latency_ms": round(latency_ms, 3),
                "n_images": n_images,
                "text": text,
            }
        )
        return result


def _default_logger(settings: Settings) -> CallLogger:
    return CallLogger(settings.runs_dir / "llm_calls.jsonl", settings)


class OpenRouterClient(_LoggingClient):
    def __init__(self, settings: Settings, logger: CallLogger | None = None):
        key = settings.api_key
        if not key:
            raise MissingAPIKey("OPENROUTER_API_KEY not set; put it in .env or env")
        self.settings = settings
        self.logger = logger or _default_logger(settings)
        self.model = settings.llm_model
        self._client = openai.OpenAI(base_url=settings.llm_base_url, api_key=key)
        self._sleep: Callable[[float], None] = time.sleep
        self._warned_no_usage = False

    def _usage(self, resp: Any) -> Usage:
        u = getattr(resp, "usage", None)
        if u is None:
            if not self._warned_no_usage:
                print(
                    "warning: LLM response has no usage; tokens and cost logged as 0",
                    file=sys.stderr,
                )
                self._warned_no_usage = True
            return Usage(0, 0, None)
        reported = getattr(u, "cost", None)
        if reported is None:
            reported = (getattr(u, "model_extra", None) or {}).get("cost")
        return Usage(
            int(getattr(u, "prompt_tokens", 0) or 0),
            int(getattr(u, "completion_tokens", 0) or 0),
            float(reported) if reported is not None else None,
        )

    def _scrub(self, msg: str) -> str:
        key = self.settings.api_key
        return msg.replace(key, "***") if key else msg

    def chat(
        self,
        messages: list[dict],
        *,
        mode: str,
        lang: str,
        session_id: str | None,
        prompt_ref: str,
        n_images: int = 0,
    ) -> LLMResult:
        log_args = dict(
            model=self.model,
            mode=mode,
            lang=lang,
            session_id=session_id,
            prompt_ref=prompt_ref,
            n_images=n_images,
        )
        t0 = time.perf_counter()
        last_err: Exception | None = None
        for attempt in range(len(RETRY_DELAYS_SEC) + 1):
            try:
                resp = self._client.chat.completions.create(model=self.model, messages=messages)
            except openai.APIError as e:
                last_err = e
                if attempt < len(RETRY_DELAYS_SEC):
                    self._sleep(RETRY_DELAYS_SEC[attempt])
                continue
            latency_ms = (time.perf_counter() - t0) * 1000
            text = (resp.choices[0].message.content or "") if resp.choices else ""
            return self._finish(
                text=text, usage=self._usage(resp), latency_ms=latency_ms, **log_args
            )
        latency_ms = (time.perf_counter() - t0) * 1000
        self._finish(text="", usage=Usage(0, 0, None), latency_ms=latency_ms, **log_args)
        status = getattr(last_err, "status_code", None) or type(last_err).__name__
        raise GCError(self._scrub(f"llm call failed: {status} {last_err}")) from None


class FakeClient(_LoggingClient):
    """不打網路；回固定字串（或 callable(messages)），用設定的 tokens／延遲算成本並寫 log。"""

    def __init__(
        self,
        reply: str | Callable[[list[dict]], str] = "FAKE",
        *,
        prompt_tokens: int = 100,
        completion_tokens: int = 50,
        latency_ms: float = 1.0,
        settings: Settings | None = None,
        logger: CallLogger | None = None,
    ):
        self.settings = settings or load_settings()
        self.logger = logger or _default_logger(self.settings)
        self.reply = reply
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.latency_ms = latency_ms
        self.model = "fake"
        self.calls: list[list[dict]] = []

    def chat(
        self,
        messages: list[dict],
        *,
        mode: str,
        lang: str,
        session_id: str | None,
        prompt_ref: str,
        n_images: int = 0,
    ) -> LLMResult:
        self.calls.append(messages)
        text = self.reply(messages) if callable(self.reply) else self.reply
        return self._finish(
            text=text,
            usage=Usage(self.prompt_tokens, self.completion_tokens, None),
            latency_ms=self.latency_ms,
            model=self.model,
            mode=mode,
            lang=lang,
            session_id=session_id,
            prompt_ref=prompt_ref,
            n_images=n_images,
        )


def make_client(settings: Settings, *, fake: bool, logger: CallLogger | None = None) -> LLMClient:
    if fake:
        return FakeClient(settings=settings, logger=logger)
    return OpenRouterClient(settings, logger)
