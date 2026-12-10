"""Prompt（D1、D2）。System 1 刻意是簡單 prompt：不要求證據格式、不給規則庫、不提 cannot_judge。"""

from __future__ import annotations

import base64
import json

from groundedcoach.errors import GCError

PROMPT_REFS = {"system1_naive_v1", "baseline_v1"}

LANG_NAME = {"en": "English", "zh": "繁體中文"}


def _reply_in(lang: str) -> str:
    if lang not in LANG_NAME:
        raise GCError(f"unknown lang {lang!r}; use one of {sorted(LANG_NAME)}")
    return f"Reply in {LANG_NAME[lang]}."


def system1_naive_messages(session: dict, lang: str) -> list[dict]:
    data = {k: v for k, v in session.items() if k != "perf"}
    exercise = session.get("exercise", "exercise")
    user = (
        json.dumps(data, ensure_ascii=False, indent=1)
        + f"\n\nGive feedback on this set of {exercise}. {_reply_in(lang)}"
    )
    return [
        {"role": "system", "content": "You are a friendly fitness coach."},
        {"role": "user", "content": user},
    ]


def baseline_messages(frames_jpeg: list[bytes], exercise: str, lang: str) -> list[dict]:
    parts: list[dict] = [
        {
            "type": "text",
            "text": f"These are frames from a {exercise} video. "
            f"Count the reps and critique the form. {_reply_in(lang)}",
        }
    ]
    for jpg in frames_jpeg:
        b64 = base64.b64encode(jpg).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})
    return [
        {"role": "system", "content": "You are a friendly fitness coach."},
        {"role": "user", "content": parts},
    ]
