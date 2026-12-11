"""讀 CheckContext.judge_results（決策模型每一下、每一題的結果）。C5、C8 共用，不依賴任何查核項。

接受兩種形狀：judge_result 的清單，或 {"results": [...], "questions": [...]}。
不認得的形狀當成沒有結果（空清單）。
"""

from __future__ import annotations

from typing import Any


def judge_rows(judge_results: Any) -> list[dict]:
    """judge_results → judge_result 清單（不認得的形狀回空清單＝沒有模型結果）。"""
    items = judge_results.get("results") if isinstance(judge_results, dict) else judge_results
    if not isinstance(items, list | tuple):
        return []
    return [r for r in items if isinstance(r, dict)]


def find_result(judge_results: Any, rep: Any, question_id: str) -> dict | None:
    """那一下、那一題的結果；沒有回 None。"""
    return next(
        (
            r
            for r in judge_rows(judge_results)
            if r.get("rep") == rep and r.get("question_id") == question_id
        ),
        None,
    )
