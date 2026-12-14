"""Form Judge：某一下的關鍵幀＋題號 → 每題的選擇、機率、能不能判（ROY-606 D3a）。

流程（票上的圖）：
  1. 讀 session，照 keyframe_ids 找這一下的關鍵幀（只收參照，路徑不出現在回傳）。
  2. 讀題庫（D4 questions.json）。可見性題（是非題、不對到規則）每次都問，結果也回傳。
  3. 一次呼叫 provider 問完全部題目（可見性和判斷題一起問，省一次延遲和費用）。
  4. 逾時、出錯 → 整下不可判；可見性「是」的機率 < visible_min → 判斷題不可判。
  5. 其他：選中的選項機率 ≥ yes_min 算確定；是非題「是」≤ no_max 算「否」；中間是 cannot_tell。
  6. 寫一列呼叫紀錄（call_log.py）。

輸入錯（session、關鍵幀、題號找不到）丟 GCError，MCP 層轉成 ToolError；模型的問題不丟錯，標不可判。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import anyio

from groundedcoach.errors import GCError
from groundedcoach.judge import call_log
from groundedcoach.judge.models import (
    BAD_RESPONSE,
    CANNOT_TELL,
    NOT_VISIBLE,
    PROVIDER_ERROR,
    TIMEOUT,
    VIEW_NOT_SUPPORTED,
    FrameRef,
    JudgeResult,
    ProviderAnswer,
    ProviderReply,
    is_visibility,
    options,
)
from groundedcoach.judge.providers import JudgeProvider, get_provider
from groundedcoach.judge.settings import JudgeSettings, load_judge_settings
from groundedcoach.standards.loader import load_standards
from groundedcoach.standards.models import Question

ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")
PROB_TOL = 0.02  # 機率加總允許的誤差（模型回兩位小數）
# 呼叫紀錄的 outcome：動作沒有題庫，沒有題目可問、不呼叫模型（只有 judge_ask_live_rep，ROY-785 PR5a）
NO_QUESTIONS = "no_questions"


# ---- 輸入：session、關鍵幀、題目 -------------------------------------------------------


def _load_session(runs_dir: Path, session_id: str) -> dict[str, Any]:
    path = runs_dir / "sessions" / f"{session_id}.json"
    if not ID_RE.match(session_id) or not path.is_file():
        raise GCError(f"session not found: {session_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        data = None
    if not isinstance(data, dict):
        raise GCError(f"session {session_id}: 不是合法的 session JSON 物件")
    return data


def _rep_view(session: dict[str, Any], rep: int) -> str | None:
    """這一下的拍攝角度（C1 reps[].view，沒有就用 summary.dominant_view）；unknown 算不知道。"""
    reps = session.get("reps") if isinstance(session.get("reps"), list) else []
    row = next((r for r in reps if isinstance(r, dict) and r.get("rep") == rep), None)
    summary = session.get("summary") if isinstance(session.get("summary"), dict) else {}
    view = row.get("view") if row is not None else summary.get("dominant_view")
    return view if isinstance(view, str) and view != "unknown" else None


def _resolve_frames(
    session: dict[str, Any], runs_dir: Path, rep: int, keyframe_ids: Sequence[str]
) -> list[FrameRef]:
    if not keyframe_ids:
        raise GCError("keyframe_ids 不能是空的")
    if len(set(keyframe_ids)) != len(keyframe_ids):
        raise GCError(f"keyframe_ids 有重複：{list(keyframe_ids)}")
    keyframes = session.get("keyframes") if isinstance(session.get("keyframes"), list) else []
    by_id = {k["id"]: k for k in keyframes if isinstance(k, dict) and isinstance(k.get("id"), str)}
    root = runs_dir.resolve()
    frames = []
    for kid in keyframe_ids:
        k = by_id.get(kid)
        if k is None:
            raise GCError(f"keyframe not found in session: {kid}")
        if k.get("rep") != rep:
            raise GCError(f"keyframe {kid} 是第 {k.get('rep')} 下，不是第 {rep} 下")
        ref = k.get("ref")
        path = (root / ref).resolve() if isinstance(ref, str) and ref else None
        if path is None or not path.is_relative_to(root):
            raise GCError(f"keyframe {kid}: ref 要是 runs 資料夾底下的相對路徑")
        if not path.is_file():
            raise GCError(f"keyframe {kid}: 圖檔不存在")
        frames.append(FrameRef(id=kid, role=str(k.get("role")), path=path))
    return frames


def _select_questions(
    bank: Sequence[Question], exercise: str, question_ids: Sequence[str] | None
) -> tuple[list[Question], list[Question]]:
    """回（可見性題, 判斷題）。可見性題一律問；question_ids 沒給就問題庫的全部判斷題。"""
    if not bank:
        raise GCError(f"exercise {exercise} 沒有題目（questions.json）")
    by_id = {q.question_id: q for q in bank}
    if question_ids is None:
        wanted = [q.question_id for q in bank]
    elif not question_ids:
        raise GCError("question_ids 不能是空的；要問全部題目就不要給")
    else:
        unknown = [qid for qid in question_ids if qid not in by_id]
        if unknown:
            raise GCError(f"unknown question_ids for {exercise}: {unknown}")
        wanted = list(dict.fromkeys(question_ids))
    visibility = [q for q in bank if is_visibility(q)]
    form = [by_id[qid] for qid in wanted if not is_visibility(by_id[qid])]
    return visibility, form


def _context(exercise: str, rep: int, frames: Sequence[FrameRef]) -> str:
    roles = ", ".join(f.role for f in frames)
    return (
        f"{len(frames)} keyframes ({roles}) of rep {rep} of a {exercise.replace('_', ' ')} set,"
        " in time order. Answer each question about this rep as a whole."
    )


# ---- 判斷 -------------------------------------------------------------------------------


def _valid_probs(q: Question, ans: ProviderAnswer | Any) -> dict[str, float] | None:
    """provider 的機率合格就回 {選項: 機率}（照 options(q) 的順序），不合格回 None。"""
    probs = getattr(ans, "probabilities", None)  # provider 回了別的型別也算不合格，不丟錯
    if not isinstance(probs, dict):
        return None
    opts = options(q)
    if set(probs) - set(opts):
        return None
    out: dict[str, float] = {}
    for o in opts:
        p = probs.get(o, 0.0)
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0.0 <= p <= 1.0:
            return None
        out[o] = float(p)
    if not math.isclose(sum(out.values()), 1.0, abs_tol=PROB_TOL):
        return None
    return out


def _decide(q: Question, probs: dict[str, float], s: JudgeSettings) -> tuple[str, float, str]:
    """回（choice, confidence, verdict）。同分時取選項順序在前的。"""
    choice = max(probs, key=lambda o: (probs[o], -list(probs).index(o)))
    confidence = probs[choice]
    if q.type == "noul":
        p_true = probs["true"]
        verdict = "true" if p_true >= s.yes_min else "false" if p_true <= s.no_max else CANNOT_TELL
    else:
        verdict = choice if confidence >= s.yes_min else CANNOT_TELL
    return choice, confidence, verdict


def _kind(q: Question) -> str:
    return "visibility" if is_visibility(q) else "form"


def _blank(rep: int, q: Question, kind: str, reason: str, frames, latency_ms, model):
    return JudgeResult(
        rep=rep,
        question_id=q.question_id,
        kind=kind,
        choice=None,
        probabilities={},
        confidence=None,
        verdict=None,
        judgeable=False,
        reason=reason,
        used_frames=frames,
        latency_ms=latency_ms,
        model=model,
    )


def _judge(
    rep: int,
    visibility: list[Question],
    form: list[Question],
    reply: ProviderReply,
    s: JudgeSettings,
    frames: list[str],
    latency_ms: float,
) -> tuple[list[JudgeResult], str]:
    """回（每題結果, outcome）。"""
    results: list[JudgeResult] = []
    rep_reason: str | None = None
    for kind, qs in (("visibility", visibility), ("form", form)):
        for q in qs:
            if rep_reason is not None:
                results.append(_blank(rep, q, kind, rep_reason, frames, latency_ms, reply.model))
                continue
            probs = _valid_probs(q, reply.answers.get(q.question_id))
            if probs is None:
                results.append(_blank(rep, q, kind, BAD_RESPONSE, frames, latency_ms, reply.model))
                continue
            choice, confidence, verdict = _decide(q, probs, s)
            results.append(
                JudgeResult(
                    rep=rep,
                    question_id=q.question_id,
                    kind=kind,
                    choice=choice,
                    probabilities=probs,
                    confidence=confidence,
                    verdict=verdict,
                    judgeable=True,
                    reason=None,
                    used_frames=frames,
                    latency_ms=latency_ms,
                    model=reply.model,
                )
            )
        if kind == "visibility":
            vis = results[: len(visibility)]
            if any(not r.judgeable for r in vis):
                rep_reason = BAD_RESPONSE  # 看不出能不能看見，就不判
            elif any(r.probabilities["true"] < s.visible_min for r in vis):
                rep_reason = NOT_VISIBLE
    if rep_reason is not None:
        outcome = rep_reason
    elif any(not r.judgeable for r in results):
        outcome = BAD_RESPONSE
    else:
        outcome = "ok"
    return results, outcome


# ---- 對外 -------------------------------------------------------------------------------


async def ask_rep(
    session_id: str,
    exercise: str,
    rep: int,
    keyframe_ids: Sequence[str],
    question_ids: Sequence[str] | None = None,
    *,
    settings: JudgeSettings | None = None,
    provider: JudgeProvider | None = None,
) -> list[dict[str, Any]]:
    """judge_ask_rep 的本體；回每題的 JudgeResult.to_dict()（可見性題在前）。"""
    s = settings or load_judge_settings()
    _check_rep(rep)
    session = _load_session(s.runs_dir, session_id)
    if session.get("exercise") not in (None, exercise):
        raise GCError(f"session {session_id} 的動作是 {session.get('exercise')}，不是 {exercise}")
    frames = _resolve_frames(session, s.runs_dir, rep, keyframe_ids)
    return await ask_frames(
        session_id,
        exercise,
        rep,
        frames,
        _rep_view(session, rep),
        question_ids,
        settings=s,
        provider=provider,
    )


def _check_rep(rep: Any) -> None:
    if not isinstance(rep, int) or isinstance(rep, bool) or rep < 1:
        raise GCError(f"rep 要是從 1 起的整數，拿到 {rep!r}")


LIVE_VIEWS = ("front", "side", "34")
LIVE_MAX_FRAMES = 3
_LIVE_KEYFRAME_RE = re.compile(r"^rep([1-9][0-9]{0,5})_(bottom|mid|top)$")


def _resolve_live_frames(
    runs_dir: Path, session_id: str, rep: int, keyframe_ids: Sequence[str]
) -> list[FrameRef]:
    """即時：沒有 session 檔，關鍵幀直接照代號找 `keyframes/<session_id>/<id>.jpg`。

    用 vision.keyframes.resolve_keyframe（擋 symlink、跳出資料夾的路徑）；找不到就丟 GCError。
    """
    from groundedcoach.vision.keyframes import resolve_keyframe  # 函式內 import：vision 載入較重

    if not isinstance(keyframe_ids, (list, tuple)) or not keyframe_ids:
        raise GCError("keyframe_ids 不能是空的")
    if len(keyframe_ids) > LIVE_MAX_FRAMES:
        raise GCError(f"keyframe_ids 最多 {LIVE_MAX_FRAMES} 個，拿到 {len(keyframe_ids)} 個")
    if len(set(keyframe_ids)) != len(keyframe_ids):
        raise GCError(f"keyframe_ids 有重複：{list(keyframe_ids)}")
    frames = []
    for kid in keyframe_ids:
        m = _LIVE_KEYFRAME_RE.match(kid) if isinstance(kid, str) else None
        if m is None:
            raise GCError(f"keyframe id 要是 rep<k>_bottom｜mid｜top，拿到 {kid!r}")
        if int(m.group(1)) != rep:
            raise GCError(f"keyframe {kid} 是第 {m.group(1)} 下，不是第 {rep} 下")
        path = resolve_keyframe(runs_dir, session_id, kid)
        if path is None:
            raise GCError(f"keyframe not found: {kid}")
        frames.append(FrameRef(id=kid, role=m.group(2), path=path))
    return frames


async def ask_live_rep(
    session_id: str,
    exercise: str,
    rep: int,
    keyframe_ids: Sequence[str],
    view: str | None = None,
    question_ids: Sequence[str] | None = None,
    *,
    settings: JudgeSettings | None = None,
    provider: JudgeProvider | None = None,
) -> list[dict[str, Any]]:
    """judge_ask_live_rep 的本體（ROY-781）：一組還沒結束、session 檔還不存在時問這一下。

    和 ask_rep 只差在找圖（不讀 session）和角度由呼叫端給（null 或 unknown＝不濾題）；
    題目篩選、門檻、judge_calls.jsonl 都走同一段 ask_frames。設定沒給就讀 GC_LIVE_JUDGE_*（judge/live.py）。
    動作沒有題庫（例：徒手深蹲）又沒指定題號：不丟錯、不呼叫模型，回空的 judge_result[]（只靠規則），
    呼叫紀錄的 outcome 是 no_questions（ROY-785 PR5a）。輸入照樣檢查。
    """
    from groundedcoach.judge.live import get_live_provider, load_live_judge_settings

    s = settings or load_live_judge_settings().judge_settings()
    _check_rep(rep)
    if not isinstance(session_id, str) or not ID_RE.match(session_id):
        raise GCError(f"session_id 只能有英數、底線、減號，拿到 {session_id!r}")
    if view is not None and view != "unknown" and view not in LIVE_VIEWS:
        raise GCError(f"view 只能是 {'｜'.join(LIVE_VIEWS)}、unknown 或 null，拿到 {view!r}")
    frames = _resolve_live_frames(s.runs_dir, session_id, rep, keyframe_ids)
    return await ask_frames(
        session_id,
        exercise,
        rep,
        frames,
        None if view in (None, "unknown") else view,
        question_ids,
        settings=s,
        provider=provider or get_live_provider(s),
        empty_bank_ok=True,
    )


async def ask_frames(
    session_id: str,
    exercise: str,
    rep: int,
    frames: list[FrameRef],
    view: str | None,
    question_ids: Sequence[str] | None,
    *,
    settings: JudgeSettings,
    provider: JudgeProvider | None = None,
    empty_bank_ok: bool = False,
) -> list[dict[str, Any]]:
    """找好關鍵幀之後共用的一段：讀題庫、照角度濾題、問模型、判斷、寫 judge_calls.jsonl。

    view：這一下的拍攝角度；None＝不知道，不濾題。
    empty_bank_ok：題庫是空的、又沒指定題號時回 []（outcome no_questions），不丟錯。
    """
    s = settings
    std = load_standards(exercise, s.exercises_dir)
    if empty_bank_ok and not std.questions and question_ids is None:
        all_visibility, all_form = [], []
    else:
        all_visibility, all_form = _select_questions(std.questions, exercise, question_ids)
    # 這個角度不適用的題目不問（例：只適用側面的題目遇到正面拍的那一下）
    off_view = [
        q.question_id
        for q in all_visibility + all_form
        if view is not None and view not in q.applicable_views
    ]
    visibility = [q for q in all_visibility if q.question_id not in off_view]
    form = [q for q in all_form if q.question_id not in off_view]
    asked = visibility + form
    provider = provider or get_provider(s)
    used = [f.id for f in frames]

    reply: ProviderReply | None = None
    # 全部題目都不適用這個角度、或根本沒有題目時不呼叫模型
    outcome: str = VIEW_NOT_SUPPORTED if all_visibility + all_form else NO_QUESTIONS
    error_type: str | None = None
    latency_ms = 0.0
    if asked:
        t0 = time.perf_counter()
        try:
            reply = await asyncio.wait_for(
                provider.ask(frames, _context(exercise, rep, frames), asked), timeout=s.timeout_s
            )
        except (asyncio.TimeoutError, TimeoutError):
            outcome, error_type = TIMEOUT, "TimeoutError"
        except Exception as e:  # noqa: BLE001 — 模型的任何錯都降級成不可判，不讓整條流程失敗
            outcome, error_type = PROVIDER_ERROR, type(e).__name__
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

    if reply is not None and not (
        isinstance(reply, ProviderReply) and isinstance(reply.answers, dict)
    ):
        reply, outcome = None, BAD_RESPONSE
    if reply is None:
        model = None
        results = [_blank(rep, q, _kind(q), outcome, used, latency_ms, model) for q in asked]
    else:
        model = reply.model
        results, outcome = _judge(rep, visibility, form, reply, s, used, latency_ms)
    by_qid = {r.question_id: r for r in results}
    results = [
        by_qid.get(q.question_id) or _blank(rep, q, _kind(q), VIEW_NOT_SUPPORTED, [], 0.0, None)
        for q in all_visibility + all_form
    ]

    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "provider": provider.name,
        "model": model,
        "upstream": reply.upstream if reply else None,
        "session_id": session_id,
        "exercise": exercise,
        "rep": rep,
        "question_ids": [q.question_id for q in asked],
        "keyframe_ids": used,
        "latency_ms": latency_ms,
        "cost_usd": reply.cost_usd if reply else None,
        "outcome": outcome,
        "error_type": error_type,
        "results": [
            {
                "question_id": r.question_id,
                "choice": r.choice,
                "probabilities": r.probabilities,
                "raw_confidence": _raw_confidence(reply, r.question_id),
                "verdict": r.verdict,
                "judgeable": r.judgeable,
            }
            for r in results
        ],
    }
    await anyio.to_thread.run_sync(call_log.append, s.runs_dir, row)  # 寫檔會等鎖，不卡事件迴圈
    return [r.to_dict() for r in results]


def _raw_confidence(reply: ProviderReply | None, qid: str) -> float | None:
    ans = reply.answers.get(qid) if reply else None
    c = getattr(ans, "raw_confidence", None)
    return c if isinstance(c, (int, float)) and not isinstance(c, bool) else None
