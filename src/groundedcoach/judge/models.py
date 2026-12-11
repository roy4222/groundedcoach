"""Form Judge 的資料型別：送給 provider 的關鍵幀、provider 的回答、每題的判斷結果。

題目本身用 D4 的 standards.Question（questions.json 的一題），這裡不另定。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from groundedcoach.standards.models import Question

NOUL_OPTIONS = ("true", "false")
CANNOT_TELL = "cannot_tell"  # 機率落在門檻中間：看了，但不確定

# judgeable=false 時的 reason（固定代碼，給 Verifier、前端對字串）
NOT_VISIBLE = "not_visible"  # 可見性題低於門檻，整下不可判
TIMEOUT = "timeout"  # 模型逾時
PROVIDER_ERROR = "provider_error"  # 模型丟錯
BAD_RESPONSE = "bad_response"  # 模型回了，但缺題或機率不合格式
VIEW_NOT_SUPPORTED = "view_not_supported"  # 這題不適用這一下的拍攝角度，沒問（同 C1 的代碼）


def options(q: Question) -> tuple[str, ...]:
    """一題的選項代號：是非題 true／false；單選題是 criteria 的鍵；等級題是 criteria 的等級（低到高）。"""
    if q.type == "noul":
        return NOUL_OPTIONS
    if q.type == "choice":
        return tuple(q.criteria)
    return tuple(str(level) for level in q.criteria)


def is_visibility(q: Question) -> bool:
    """可見性題：是非題、不對到任何規則（ROY-599：每個動作 1 題可見性＋3–5 題判斷）。

    2026-12-11 PM 代 Boss 定（ROY-606 留言）：就用這兩個條件認，questions.json 不另加欄位。
    """
    return q.type == "noul" and q.maps_to_rule is None


@dataclass(frozen=True)
class FrameRef:
    """送給 provider 的一張關鍵幀。path 是本機檔案，provider 自己讀；不會出現在回傳和紀錄裡。"""

    id: str  # session.keyframes[].id，例 rep2_bottom
    role: str  # bottom／mid／top
    path: Path


@dataclass(frozen=True)
class ProviderAnswer:
    """provider 對一題的回答。

    probabilities：每個選項代號（options(q)）的機率；是非題給 {"true": p, "false": 1 - p}。
    raw_confidence：模型自己回的信心（Decisions API 的 confidence）；沒有就 None。只寫進呼叫紀錄。
    """

    probabilities: dict[str, float]
    raw_confidence: float | None = None


@dataclass(frozen=True)
class ProviderReply:
    """provider 一次呼叫的結果。answers 以題號為鍵；缺題算 bad_response。"""

    answers: dict[str, ProviderAnswer]
    model: str  # 實際回答的模型，例 google/gemini-decision-1
    cost_usd: float | None = None  # 這次呼叫的費用；不知道就 None
    upstream: str | None = None  # 實際回應的供應商（OpenRouter 的 provider 欄）


@dataclass(frozen=True)
class JudgeResult:
    """judge_ask_rep 回傳的一題。

    judgeable=false 時 choice、confidence、verdict 是 None、probabilities 是空的，reason 寫原因。
    verdict：機率夠高時等於 choice；落在門檻中間是 "cannot_tell"。
    """

    rep: int
    question_id: str
    kind: str  # visibility／form
    choice: str | None
    probabilities: dict[str, float]
    confidence: float | None  # 選中的選項的機率
    verdict: str | None
    judgeable: bool
    reason: str | None
    used_frames: list[str]
    latency_ms: float
    model: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
