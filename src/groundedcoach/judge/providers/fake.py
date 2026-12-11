"""假模型：不用金鑰、不連網，回固定的機率。其他票沒有金鑰時用它跑完整條流程。

沒給腳本時每題的機率：
  是非題       {"true": 0.9, "false": 0.1}
  單選、等級題  第一個選項 0.8，其餘平分 0.2

腳本（GC_JUDGE_FAKE_SCRIPT 指到一個 JSON 檔，或測試直接傳 dict）可以改每題的機率、模擬慢和出錯：

    {
      "answers": {"arm_visible": {"true": 0.2, "false": 0.8}},   # 沒列到的題目用預設
      "delay_s": 0,          # 回答前真的 sleep 這麼久（測逾時用）
      "error": null          # 字串：回答前丟 RuntimeError(這個字串)
    }
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.judge.models import FrameRef, ProviderAnswer, ProviderReply, options
from groundedcoach.judge.providers import JudgeProvider
from groundedcoach.judge.settings import JudgeSettings
from groundedcoach.standards.models import Question

MODEL = "fake/judge-v0"
SCRIPT_KEYS = {"answers", "delay_s", "error"}


def default_probabilities(q: Question) -> dict[str, float]:
    if q.type == "noul":
        return {"true": 0.9, "false": 0.1}
    opts = options(q)
    rest = 0.2 / (len(opts) - 1)
    return {o: (0.8 if i == 0 else rest) for i, o in enumerate(opts)}


class FakeProvider(JudgeProvider):
    name = "fake"

    def __init__(self, script: dict[str, Any] | None = None):
        script = dict(script or {})
        unknown = set(script) - SCRIPT_KEYS
        if unknown:
            raise GCError(
                f"假模型腳本有不認得的鍵：{sorted(unknown)}（只收 {sorted(SCRIPT_KEYS)}）"
            )
        self.answers: dict[str, dict[str, float]] = dict(script.get("answers") or {})
        self.delay_s = float(script.get("delay_s") or 0)
        self.error: str | None = script.get("error")

    @classmethod
    def from_settings(cls, settings: JudgeSettings) -> FakeProvider:
        if settings.fake_script is None:
            return cls()
        try:
            return cls(json.loads(settings.fake_script.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as e:
            raise GCError(f"GC_JUDGE_FAKE_SCRIPT 讀不到或不是 JSON：{type(e).__name__}") from None

    async def ask(
        self, frames: Sequence[FrameRef], context: str, questions: Sequence[Question]
    ) -> ProviderReply:
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.error:
            raise RuntimeError(self.error)
        answers = {
            q.question_id: ProviderAnswer(
                probabilities=dict(self.answers.get(q.question_id) or default_probabilities(q))
            )
            for q in questions
        }
        return ProviderReply(answers=answers, model=MODEL, cost_usd=0.0)


PROVIDER = FakeProvider
