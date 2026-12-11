"""tests/llm 共用：假的 HTTP 傳輸（httpx.MockTransport），攔下 openai SDK 真的送出去的請求 body。

只換掉最底層的網路傳輸；openai SDK 與我們的 client 都照常執行，所以驗的是「真的送出去的參數」。
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from typing import Any

import httpx

QWEN = "qwen/qwen4-35b-a3b"
DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"
TEST_KEY = "sk-or-TEST-1234"  # 短於 scan_public 的金鑰樣式門檻
KEY_PART = TEST_KEY.removeprefix("sk-or-")  # 金鑰的一段：連部分外洩也要抓到

REPORT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["overview", "tips"],
    "properties": {
        "overview": {"type": "string"},
        "tips": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["rule_id", "text"],
                "properties": {"rule_id": {"type": ["string", "null"]}, "text": {"type": "string"}},
            },
        },
    },
}
VALID_REPORT = {"overview": "Four clean reps.", "tips": [{"rule_id": None, "text": "Keep going."}]}
MSGS = [
    {"role": "system", "content": "You write short fitness reports as JSON."},
    {"role": "user", "content": "reps_counted=4"},
]


def completion(
    content: str,
    *,
    model: str,
    provider: str | None = "TestProvider",
    reasoning_tokens: int | None = 0,
    finish_reason: str = "stop",
    cost: float = 0.0001,
) -> httpx.Response:
    """OpenRouter chat completions 的回應長相（含 provider、usage.cost、reasoning_tokens）。"""
    usage: dict[str, Any] = {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "cost": cost,
    }
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    body: dict[str, Any] = {
        "id": "gen-test-0001",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": usage,
    }
    if provider is not None:
        body["provider"] = provider
    return httpx.Response(200, json=body)


def server_error(status: int = 500, message: str = "upstream down") -> httpx.Response:
    # x-should-retry: false → openai SDK 自己不重試；重試次數只看我們的 client
    return httpx.Response(
        status, json={"error": {"message": message}}, headers={"x-should-retry": "false"}
    )


class Wire:
    """假的 HTTP 傳輸：記下每個請求的 JSON body，用 handler(body) 決定回應（可以是 async）。"""

    def __init__(self, handler: Callable[[dict], Any]):
        self.handler = handler
        self.requests: list[dict] = []
        self.urls: list[str] = []

    def _record(self, request: httpx.Request) -> dict:
        body = json.loads(request.content)
        self.requests.append(body)
        self.urls.append(str(request.url))
        return body

    def async_client(self) -> httpx.AsyncClient:
        async def handle(request: httpx.Request) -> httpx.Response:
            resp = self.handler(self._record(request))
            if inspect.isawaitable(resp):
                resp = await resp
            return resp

        return httpx.AsyncClient(transport=httpx.MockTransport(handle))

    def sync_client(self) -> httpx.Client:
        def handle(request: httpx.Request) -> httpx.Response:
            return self.handler(self._record(request))

        return httpx.Client(transport=httpx.MockTransport(handle))

    @property
    def models(self) -> list[str]:
        return [b["model"] for b in self.requests]
