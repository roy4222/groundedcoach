"""tests/llm 共用 fixture：清掉主機的 GC_LLM_*、用假金鑰、重試不真的睡。"""

from __future__ import annotations

import os

import pytest

from tests.llm.wire import TEST_KEY


@pytest.fixture(autouse=True)
def clean_llm_env(monkeypatch):
    """主機環境的 GC_LLM_* 不可以影響測試；金鑰一律用假的。"""
    for name in list(os.environ):
        if name.startswith("GC_LLM_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", TEST_KEY)


@pytest.fixture
def no_sleep():
    """取代重試的 asyncio.sleep：記下秒數、不真的等。"""
    slept: list[float] = []

    async def _asleep(sec: float) -> None:
        slept.append(sec)

    _asleep.slept = slept  # type: ignore[attr-defined]
    return _asleep
