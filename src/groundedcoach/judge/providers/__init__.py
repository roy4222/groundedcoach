"""JudgeProvider 介面（ROY-606 定，之後的 provider 只實作、不改這裡）。

一個 provider 一個檔：providers/<名>.py，模組層要有 `PROVIDER = <JudgeProvider 子類別>`。
這個資料夾裡的檔會自動載入（底線開頭的不算）；用哪個由 GC_JUDGE_PROVIDER 決定（預設 fake）。

    class MyProvider(JudgeProvider):
        name = "mine"                       # GC_JUDGE_PROVIDER=mine 時用它；不能和別的檔重複

        @classmethod
        def from_settings(cls, settings):   # 選配：要讀設定（金鑰、模型名…）時覆寫
            return cls()

        async def ask(self, frames, context, questions) -> ProviderReply:
            ...                             # 一次問完全部題目；逾時由呼叫端處理，不用自己等

    PROVIDER = MyProvider

ask 的輸入：
  frames     關鍵幀（FrameRef：id、role、本機路徑）；provider 自己讀檔，不要把路徑或影像寫進回答
  context    情境文字，例「第 2 下彎舉的 3 張關鍵幀：最低點、上升中段、最高點」
  questions  D4 的 Question；每題的選項代號用 judge.models.options(q)
輸出：ProviderReply，answers[題號] 是各選項的機率（是非題給 {"true": p, "false": 1 - p}）。
丟任何例外都算這次呼叫失敗（整下不可判，reason=provider_error）。
"""

from __future__ import annotations

import importlib
import pkgutil
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import TYPE_CHECKING, ClassVar

from groundedcoach.errors import GCError
from groundedcoach.judge.models import FrameRef, ProviderReply
from groundedcoach.standards.models import Question

if TYPE_CHECKING:
    from groundedcoach.judge.settings import JudgeSettings


class JudgeProvider(ABC):
    name: ClassVar[str]

    @classmethod
    def from_settings(cls, settings: JudgeSettings) -> JudgeProvider:
        return cls()

    @abstractmethod
    async def ask(
        self, frames: Sequence[FrameRef], context: str, questions: Sequence[Question]
    ) -> ProviderReply: ...


def available() -> dict[str, type[JudgeProvider]]:
    """載入這個資料夾裡每個 provider 檔，回 {name: 類別}。檔案不合規則就丟 GCError，指出檔名。"""
    found: dict[str, type[JudgeProvider]] = {}
    where: dict[str, str] = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if info.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"{__name__}.{info.name}")
        except Exception as e:  # noqa: BLE001 — 壞檔一律指出檔名，MCP 層才轉得成 ToolError
            raise GCError(
                f"judge provider {info.name}.py: 載入失敗：{type(e).__name__}: {e}"
            ) from e
        cls = getattr(module, "PROVIDER", None)
        if not (isinstance(cls, type) and issubclass(cls, JudgeProvider)):
            raise GCError(f"judge provider {info.name}.py: 缺 PROVIDER（JudgeProvider 子類別）")
        name = getattr(cls, "name", None)
        if not isinstance(name, str) or not name:
            raise GCError(f"judge provider {info.name}.py: {cls.__name__}.name 要是非空字串")
        if name in found:
            raise GCError(f"judge provider 名稱 {name!r} 重複：{where[name]} 和 {info.name}.py")
        found[name] = cls
        where[name] = f"{info.name}.py"
    return found


def get_provider(settings: JudgeSettings) -> JudgeProvider:
    providers = available()
    cls = providers.get(settings.provider)
    if cls is None:
        raise GCError(
            f"GC_JUDGE_PROVIDER={settings.provider!r} 不存在；可用：{', '.join(sorted(providers))}"
        )
    return cls.from_settings(settings)


__all__ = ["JudgeProvider", "available", "get_provider"]
