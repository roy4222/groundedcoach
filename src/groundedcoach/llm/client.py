"""LLM client：OpenRouter（openai SDK）與 FakeClient，兩者都寫同一份 call log（docs/spec.md §6.3）。

api key 只從環境變數讀（預設 Settings.api_key＝OPENROUTER_API_KEY；用途可改變數名，見
llm/settings.py），只交給 openai SDK；不印、不寫 log。

兩種呼叫：
- chat()：期中原樣（System 1、Baseline）。請求只有 model 與 messages。
- achat_json()（X16，ROY-665）：coach、rewrite 用。請求帶 json_schema（strict）、
  reasoning.enabled、provider（require_parameters、data_collection=deny、可鎖一家）。
  主用在重試後仍失敗、逾時、或格式重試 1 次仍不合格 → 備援叫一次 → 再不行丟 GCError，
  呼叫端改用內建訊息。每次真的送出的請求在紀錄裡各一列（備援那列的 fallback_from＝主用 id）。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx
import jsonschema
import openai

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.cost import cost_usd
from groundedcoach.llm.settings import JSON_ROLES, ROLES, RoleSettings, load_all_roles

RETRY_DELAYS_SEC = (1.0, 2.0)  # 失敗後重試 2 次（§9）
FORMAT_RETRIES = 1  # achat_json：主用回的 JSON 不合格時再叫 1 次，之後才換備援
ERROR_MAX_CHARS = 500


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


@dataclass
class LLMJsonResult:
    data: dict[str, Any]  # 已通過呼叫端給的 schema
    text: str  # 模型回的原文
    usage: Usage
    cost_usd: float
    latency_ms: float
    model: str  # 實際回答的那顆（備援時是備援的 id）
    call_id: str
    role: str
    provider: str | None
    reasoning_tokens: int | None
    finish_reason: str | None
    fallback_from: str | None  # 走備援時＝主用的 model id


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

    async def achat_json(
        self,
        messages: list[dict],
        *,
        role: str,
        schema: dict,
        session_id: str | None,
        prompt_ref: str,
        lang: str = "en",
    ) -> LLMJsonResult: ...


@dataclass
class _Reply:
    """一次 HTTP 呼叫拿回來的東西（還沒驗格式）。"""

    text: str
    usage: Usage
    provider: str | None = None
    reasoning_tokens: int | None = None
    finish_reason: str | None = None
    latency_ms: float | None = None  # FakeClient 用設定值；真的 client 由呼叫端量


def _extras(resp: Any) -> tuple[str | None, int | None, str | None]:
    """OpenRouter 回應裡的 provider、usage.completion_tokens_details.reasoning_tokens、finish_reason。"""
    provider = getattr(resp, "provider", None)
    if provider is None:
        provider = (getattr(resp, "model_extra", None) or {}).get("provider")
    details = getattr(getattr(resp, "usage", None), "completion_tokens_details", None)
    if isinstance(details, dict):
        reasoning = details.get("reasoning_tokens")
    else:
        reasoning = getattr(details, "reasoning_tokens", None)
    choices = getattr(resp, "choices", None) or []
    finish = getattr(choices[0], "finish_reason", None) if choices else None
    return (
        str(provider) if provider is not None else None,
        int(reasoning) if reasoning is not None else None,
        finish,
    )


def _validator(schema: dict) -> Any:
    try:
        cls = jsonschema.validators.validator_for(schema)
        cls.check_schema(schema)
    except jsonschema.SchemaError as e:
        raise GCError(f"achat_json: invalid schema: {e.message}") from None
    return cls(schema)


def _check_json(text: str, validator: Any) -> tuple[Any, str | None]:
    """(物件, None) 或 (None, 不合格原因)。不修補：包了 ```json 也算不合格。"""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, f"not valid JSON: {e.msg} at char {e.pos}"
    errors = sorted(validator.iter_errors(data), key=lambda err: list(err.absolute_path))
    if errors:
        err = errors[0]
        where = "/".join(str(p) for p in err.absolute_path) or "<root>"
        return None, f"schema mismatch at {where}: {err.message}"[:300]
    return data, None


def minimal_instance(schema: dict) -> Any:
    """依 schema 生一個最小的合格物件（FakeClient 的預設回覆）。支援常見關鍵字，不支援 $ref。"""
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            return minimal_instance(schema[key][0])
    t = schema.get("type", "object")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object":
        props = schema.get("properties", {})
        return {k: minimal_instance(props.get(k, {})) for k in schema.get("required", [])}
    if t == "array":
        return [minimal_instance(schema.get("items", {})) for _ in range(schema.get("minItems", 0))]
    if t == "string":
        return "fake".ljust(schema.get("minLength", 0), "x")
    if t == "integer":
        return int(schema.get("minimum", 0))
    if t == "number":
        return float(schema.get("minimum", 0))
    if t == "boolean":
        return False
    return None


def _new_call_id() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _LoggingClient:
    """共用：算成本、組結果、寫一列 log；achat_json 的重試與備援流程。"""

    settings: Settings
    logger: CallLogger
    role: str
    roles: dict[str, RoleSettings]

    def _init_roles(self, role: str, role_settings: dict[str, RoleSettings] | None) -> None:
        if role not in ROLES:
            raise GCError(f"unknown llm role {role!r}; use one of {list(ROLES)}")
        self.role = role
        self.roles = {**load_all_roles(self.settings), **(role_settings or {})}

    def _scrub(self, msg: str) -> str:
        return msg

    def _cost(self, usage: Usage) -> float:
        return cost_usd(
            usage.prompt_tokens,
            usage.completion_tokens,
            self.settings.price_in_per_m,
            self.settings.price_out_per_m,
        )

    def _row(
        self,
        *,
        call_id: str,
        text: str,
        usage: Usage,
        cost: float,
        latency_ms: float,
        model: str,
        mode: str,
        lang: str,
        session_id: str | None,
        prompt_ref: str,
        n_images: int,
        role: str,
        provider: str | None = None,
        reasoning_tokens: int | None = None,
        finish_reason: str | None = None,
        schema_ok: bool | None = None,
        error: str | None = None,
        fallback_from: str | None = None,
    ) -> None:
        if error is not None:
            error = self._scrub(error)[:ERROR_MAX_CHARS]
        self.logger.append(
            {
                "call_id": call_id,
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
                "role": role,
                "provider": provider,
                "reasoning_tokens": reasoning_tokens,
                "finish_reason": finish_reason,
                "schema_ok": schema_ok,
                "error": error,
                "fallback_from": fallback_from,
            }
        )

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
        provider: str | None = None,
        reasoning_tokens: int | None = None,
        finish_reason: str | None = None,
        error: str | None = None,
    ) -> LLMResult:
        cost = self._cost(usage)
        result = LLMResult(
            text=text,
            usage=usage,
            cost_usd=cost,
            latency_ms=latency_ms,
            model=model,
            call_id=_new_call_id(),
        )
        self._row(
            call_id=result.call_id,
            text=text,
            usage=usage,
            cost=cost,
            latency_ms=latency_ms,
            model=model,
            mode=mode,
            lang=lang,
            session_id=session_id,
            prompt_ref=prompt_ref,
            n_images=n_images,
            role=self.role,
            provider=provider,
            reasoning_tokens=reasoning_tokens,
            finish_reason=finish_reason,
            error=error,
        )
        return result

    # ---- achat_json（X16）----

    async def _ajson_call(
        self, model: str, provider: str | None, messages: list[dict], rs: RoleSettings, schema: dict
    ) -> _Reply:
        """送一次（含 HTTP 重試）；失敗或逾時丟 GCError。子類別實作。"""
        raise NotImplementedError

    async def achat_json(
        self,
        messages: list[dict],
        *,
        role: str,
        schema: dict,
        session_id: str | None,
        prompt_ref: str,
        lang: str = "en",
    ) -> LLMJsonResult:
        if role not in ROLES:
            raise GCError(f"unknown llm role {role!r}; use one of {list(ROLES)}")
        if role not in JSON_ROLES:
            raise GCError(f"llm role {role!r} is free text (same as midterm); use chat()")
        rs = self.roles[role]
        validator = _validator(schema)
        # (模型, 鎖定的供應商, fallback_from, 最多叫幾次)
        plan = [(rs.model, rs.provider, None, 1 + FORMAT_RETRIES)]
        if rs.fallback_model:
            plan.append((rs.fallback_model, rs.fallback_provider, rs.model, 1))
        last: GCError | None = None
        for model, provider, fallback_from, tries in plan:
            for _ in range(tries):
                t0 = time.perf_counter()
                common = dict(
                    model=model,
                    mode=role,
                    lang=lang,
                    session_id=session_id,
                    prompt_ref=prompt_ref,
                    n_images=0,
                    role=role,
                    fallback_from=fallback_from,
                )
                try:
                    reply = await self._ajson_call(model, provider, messages, rs, schema)
                except MissingAPIKey:
                    raise
                except GCError as e:  # 重試後仍失敗或逾時 → 記一列，換下一個模型
                    latency_ms = (time.perf_counter() - t0) * 1000
                    no_usage = Usage(0, 0, None)
                    self._row(
                        call_id=_new_call_id(),
                        text="",
                        usage=no_usage,
                        cost=0.0,
                        latency_ms=latency_ms,
                        error=str(e),
                        **common,
                    )
                    last = GCError(self._scrub(str(e)))
                    break
                if reply.latency_ms is not None:
                    latency_ms = reply.latency_ms
                else:
                    latency_ms = (time.perf_counter() - t0) * 1000
                data, problem = _check_json(reply.text, validator)
                call_id = _new_call_id()
                cost = self._cost(reply.usage)
                self._row(
                    call_id=call_id,
                    text=reply.text,
                    usage=reply.usage,
                    cost=cost,
                    latency_ms=latency_ms,
                    provider=reply.provider,
                    reasoning_tokens=reply.reasoning_tokens,
                    finish_reason=reply.finish_reason,
                    schema_ok=problem is None,
                    error=None if problem is None else f"format: {problem}",
                    **common,
                )
                if problem is None:
                    return LLMJsonResult(
                        data=data,
                        text=reply.text,
                        usage=reply.usage,
                        cost_usd=cost,
                        latency_ms=latency_ms,
                        model=model,
                        call_id=call_id,
                        role=role,
                        provider=reply.provider,
                        reasoning_tokens=reply.reasoning_tokens,
                        finish_reason=reply.finish_reason,
                        fallback_from=fallback_from,
                    )
                last = GCError(self._scrub(f"llm json format invalid ({model}): {problem}"))
        assert last is not None
        raise last


def _default_logger(settings: Settings) -> CallLogger:
    return CallLogger(settings.runs_dir / "llm_calls.jsonl", settings)


class OpenRouterClient(_LoggingClient):
    def __init__(
        self,
        settings: Settings,
        logger: CallLogger | None = None,
        *,
        role: str = "system1",
        role_settings: dict[str, RoleSettings] | None = None,
        http_client: httpx.Client | None = None,
        async_http_client: httpx.AsyncClient | None = None,
    ):
        """role 決定 chat() 用哪顆（預設 system1＝Settings.llm_model）；achat_json 每次指定 role。

        http_client／async_http_client 只給測試換掉網路傳輸用；正式執行不傳。
        """
        key = settings.api_key
        if not key:
            raise MissingAPIKey("OPENROUTER_API_KEY not set; put it in .env or env")
        self.settings = settings
        self.logger = logger or _default_logger(settings)
        self._init_roles(role, role_settings)
        self.model = self.roles[role].model
        extra: dict[str, Any] = {"http_client": http_client} if http_client is not None else {}
        self._client = openai.OpenAI(base_url=self.roles[role].base_url, api_key=key, **extra)
        self._sleep: Callable[[float], None] = time.sleep
        self._asleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        self._async_http_client = async_http_client
        self._aclients: dict[tuple[str, str], openai.AsyncOpenAI] = {}
        self._keys: set[str] = {key}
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
        for key in self._keys:
            msg = msg.replace(key, "***")
        return msg

    def _aclient_for(self, rs: RoleSettings) -> openai.AsyncOpenAI:
        key = os.environ.get(rs.api_key_env) or None
        if not key:
            raise MissingAPIKey(f"{rs.api_key_env} not set; put it in .env or env")
        self._keys.add(key)
        self.logger.add_secret(key)
        cache_key = (rs.base_url, rs.api_key_env)
        if cache_key not in self._aclients:
            extra: dict[str, Any] = {}
            if self._async_http_client is not None:
                extra["http_client"] = self._async_http_client
            # max_retries=0：重試只走我們自己的 1 秒、2 秒（SDK 內建重試會讓延遲說不清）
            self._aclients[cache_key] = openai.AsyncOpenAI(
                base_url=rs.base_url, api_key=key, max_retries=0, **extra
            )
        return self._aclients[cache_key]

    async def _ajson_call(
        self, model: str, provider: str | None, messages: list[dict], rs: RoleSettings, schema: dict
    ) -> _Reply:
        aclient = self._aclient_for(rs)
        prefs: dict[str, Any] = {"require_parameters": True, "data_collection": "deny"}
        if provider:
            prefs |= {"order": [provider], "allow_fallbacks": False}
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": rs.role, "strict": True, "schema": schema},
            },
            "extra_body": {"reasoning": {"enabled": rs.reasoning}, "provider": prefs},
            "timeout": rs.timeout_sec,
        }
        if rs.max_tokens:
            kwargs["max_tokens"] = rs.max_tokens
        if rs.temperature is not None:
            kwargs["temperature"] = rs.temperature
        last_err: Exception | None = None
        for attempt in range(len(RETRY_DELAYS_SEC) + 1):
            try:
                resp = await asyncio.wait_for(
                    aclient.chat.completions.create(**kwargs), timeout=rs.timeout_sec
                )
            except (asyncio.TimeoutError, TimeoutError, openai.APITimeoutError):
                # 逾時不重試：已經等了 timeout 秒，直接交給備援
                raise GCError(f"llm call timed out after {rs.timeout_sec:g}s ({model})") from None
            except openai.APIError as e:
                last_err = e
                if attempt < len(RETRY_DELAYS_SEC):
                    await self._asleep(RETRY_DELAYS_SEC[attempt])
                continue
            text = (resp.choices[0].message.content or "") if resp.choices else ""
            prov, reasoning, finish = _extras(resp)
            return _Reply(text, self._usage(resp), prov, reasoning, finish)
        status = getattr(last_err, "status_code", None) or type(last_err).__name__
        raise GCError(self._scrub(f"llm call failed: {status} {last_err} ({model})")) from None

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
            prov, reasoning, finish = _extras(resp)
            return self._finish(
                text=text,
                usage=self._usage(resp),
                latency_ms=latency_ms,
                provider=prov,
                reasoning_tokens=reasoning,
                finish_reason=finish,
                **log_args,
            )
        latency_ms = (time.perf_counter() - t0) * 1000
        status = getattr(last_err, "status_code", None) or type(last_err).__name__
        message = self._scrub(f"llm call failed: {status} {last_err}")
        self._finish(
            text="", usage=Usage(0, 0, None), latency_ms=latency_ms, error=message, **log_args
        )
        raise GCError(message) from None


JsonReply = str | dict | BaseException


class FakeClient(_LoggingClient):
    """不打網路；回固定字串（或 callable(messages)），用設定的 tokens／延遲算成本並寫 log。

    achat_json：預設依 schema 生最小的合格物件；json_reply 可給字串、dict、例外，
    或 callable(messages, model) 回這三種之一（回 GCError＝模擬呼叫失敗或逾時 → 走備援）。
    重試、備援與紀錄走和真的 client 同一套流程。
    """

    def __init__(
        self,
        reply: str | Callable[[list[dict]], str] = "FAKE",
        *,
        prompt_tokens: int = 100,
        completion_tokens: int = 50,
        latency_ms: float = 1.0,
        settings: Settings | None = None,
        logger: CallLogger | None = None,
        json_reply: JsonReply | Callable[[list[dict], str], JsonReply] | None = None,
        role: str = "system1",
        role_settings: dict[str, RoleSettings] | None = None,
    ):
        self.settings = settings or load_settings()
        self.logger = logger or _default_logger(self.settings)
        self._init_roles(role, role_settings)
        self.reply = reply
        self.json_reply = json_reply
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.latency_ms = latency_ms
        self.model = "fake"
        self.calls: list[list[dict]] = []
        self.json_calls: list[tuple[str, list[dict]]] = []

    async def _ajson_call(
        self, model: str, provider: str | None, messages: list[dict], rs: RoleSettings, schema: dict
    ) -> _Reply:
        self.json_calls.append((model, messages))
        if self.json_reply is None:
            out: Any = minimal_instance(schema)
        elif callable(self.json_reply) and not isinstance(self.json_reply, BaseException):
            out = self.json_reply(messages, model)
        else:
            out = self.json_reply
        if isinstance(out, BaseException):
            raise out
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return _Reply(
            text,
            Usage(self.prompt_tokens, self.completion_tokens, None),
            provider="fake",
            finish_reason="stop",
            latency_ms=self.latency_ms,
        )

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


def make_client(
    settings: Settings, *, fake: bool, logger: CallLogger | None = None, role: str = "system1"
) -> LLMClient:
    """role 決定 chat() 用哪顆；achat_json 每次自己指定 role。"""
    if fake:
        return FakeClient(settings=settings, logger=logger, role=role)
    return OpenRouterClient(settings, logger, role=role)
