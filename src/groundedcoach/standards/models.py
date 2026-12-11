"""D4 標準資料的型別：規則、題目、出處，以及經 MCP 輸出的三種文件。

檔案格式（rules.json、questions.json）見 docs/standards/README.md；檢查在 validate.py。
這裡的物件只由 loader.py 在檢查通過後建立，所以不再重複檢查。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Source:
    """一個出處：網址＋讀取日期（YYYY-MM-DD）。"""

    url: str
    read_at: str

    def to_dict(self) -> dict[str, str]:
        return {"url": self.url, "read_at": self.read_at}


@dataclass(frozen=True)
class Rule:
    """rules.json 的一條 form_check。檔案裡的 `id` 在這裡叫 `rule_id`。"""

    rule_id: str
    feature: str
    op: str
    value: int | float
    value_status: str  # source／proposed／calibrated
    source: Source
    applicable_views: tuple[str, ...]
    required_joints: tuple[str, ...]
    message: dict[str, str]  # {"zh": …, "en": …}
    # 檔案裡其他欄位原樣保留，例如 trunk_swing 的 or、hip_rise_first 的 min_duration_sec
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "feature": self.feature,
            "op": self.op,
            "value": self.value,
            "value_status": self.value_status,
            "source": self.source.to_dict(),
            "applicable_views": list(self.applicable_views),
            "required_joints": list(self.required_joints),
            "message": dict(self.message),
            "extra": dict(self.extra),
        }


@dataclass(frozen=True)
class Question:
    """questions.json 的一題。檔案裡的 `id` 在這裡叫 `question_id`。

    criteria 依 type：noul 是 null 或 {"true": …, "false": …}；choice 是 {選項代號: 說明或 null}；
    score 是由低到高的等級清單。和 OpenRouter Decisions API 的題型一致。
    """

    question_id: str
    type: str  # noul／choice／score
    instructions: str
    criteria: Any
    maps_to_rule: str | None
    source: Source
    applicable_views: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "type": self.type,
            "instructions": self.instructions,
            "criteria": self.criteria,
            "maps_to_rule": self.maps_to_rule,
            "source": self.source.to_dict(),
            "applicable_views": list(self.applicable_views),
        }


@dataclass(frozen=True)
class ExerciseStandards:
    """一個動作資料夾的全部標準：規則、題目，以及由兩者整理出的出處總表。"""

    exercise: str
    rules_version: str
    rules: tuple[Rule, ...]
    unobservable: tuple[str, ...] = ()
    questions_version: str | None = None  # 沒有 questions.json 時是 None
    questions: tuple[Question, ...] = ()

    def rules_doc(self) -> dict[str, Any]:
        """gc://standards/rules/{exercise} 的內容。"""
        return {
            "exercise": self.exercise,
            "rules_version": self.rules_version,
            "rules": [r.to_dict() for r in self.rules],
            "unobservable": list(self.unobservable),
        }

    def questions_doc(self) -> dict[str, Any]:
        """gc://standards/questions/{exercise} 的內容。"""
        return {
            "exercise": self.exercise,
            "questions_version": self.questions_version,
            "questions": [q.to_dict() for q in self.questions],
        }

    def sources_doc(self) -> dict[str, Any]:
        """gc://standards/sources/{exercise} 的內容：每個出處被哪些規則、題目引用。

        同一個網址、不同讀取日期算兩筆，照（網址, 日期）排序。
        """
        table: dict[tuple[str, str], dict[str, list[str]]] = {}
        for r in self.rules:
            entry = table.setdefault((r.source.url, r.source.read_at), _empty_entry())
            entry["rule_ids"].append(r.rule_id)
        for q in self.questions:
            entry = table.setdefault((q.source.url, q.source.read_at), _empty_entry())
            entry["question_ids"].append(q.question_id)
        return {
            "exercise": self.exercise,
            "sources": [
                {"url": url, "read_at": read_at, **ids}
                for (url, read_at), ids in sorted(table.items())
            ],
        }


def _empty_entry() -> dict[str, list[str]]:
    return {"rule_ids": [], "question_ids": []}
