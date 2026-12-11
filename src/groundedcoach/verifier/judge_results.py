"""讀 CheckContext.judge_results（決策模型每一下、每一題的結果）。C5、C8 共用，不依賴任何查核項。

接受三種形狀：judge_result 的清單、{"results": [...], "questions": [...]}，或 40 站（D1f）放進
ctx.data 的 {第幾下: [judge_result]}（60 站原樣傳進來；某一下呼叫失敗時是 None）。
不認得的形狀當成沒有結果（空清單）。
"""

from __future__ import annotations

from typing import Any


def _rep_key(key: Any) -> int | None:
    if isinstance(key, int) and not isinstance(key, bool):
        return key
    return int(key) if isinstance(key, str) and key.isdigit() else None  # 存成 JSON 後鍵是字串


def judge_rows(judge_results: Any) -> list[dict]:
    """judge_results → judge_result 清單（不認得的形狀回空清單＝沒有模型結果）。"""
    if isinstance(judge_results, dict) and judge_results:
        reps = {k: _rep_key(k) for k in judge_results}
        if None not in reps.values():  # {第幾下: [judge_result]}：沒帶 rep 的補上鍵
            return [
                r if "rep" in r else {**r, "rep": reps[k]}
                for k, items in judge_results.items()
                if isinstance(items, list | tuple)
                for r in items
                if isinstance(r, dict)
            ]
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
