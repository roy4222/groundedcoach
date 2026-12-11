"""Coach 子 server（D6a，ROY-654）：只放 Prompt，沒有工具、沒有 resource。

正本：contracts/mcp/coach.json。掛載後的名字（D1a 的 namespace 規則）：

    report    → coach_report     寫報告四段的句子
    next_tip  → coach_next_tip   下一組的一句建議

參數照命名表：session_id、user_id（必填）、lang（選填，en｜zh，預設 en）。
提示詞不讀任何資料：數字、規則代號、休息秒數都由程式放進給語言模型的事實清單（agents/claims.py），
語言模型只寫句子。所以 session_id、user_id 只照命名表收下，不放進提示詞。

每個 prompt 用 `version=` 標版本；回傳的 meta 帶 `prompt_ref`（`<掛載後名字>_v<版本>`），
Coach 照抄進報告的 meta.prompt_ref。改提示詞內容就把版本加一。
"""

from __future__ import annotations

from fastmcp import FastMCP
from fastmcp.exceptions import PromptError
from fastmcp.prompts.base import Message, PromptResult

NAMESPACE = "coach"
REPORT_VERSION = 1
NEXT_TIP_VERSION = 1
LANG_NAME = {"en": "English", "zh": "Traditional Chinese as used in Taiwan (繁體中文)"}

server = FastMCP(NAMESPACE)

_RULES = """\
Hard rules:
1. Write exactly one sentence for each item you are given. Do not add items or merge items.
2. Copy each item's id, rule_id and reps exactly as given.
3. Use only numbers that appear in that item's facts. Do not add angles, tempos, weights,
   rep counts or rest times of your own.
4. Never write a code: no word that contains an underscore (rule ids, measurement names,
   or reasons such as low_confidence). Say it in plain words instead.
5. When certainty is "suggestion", the limit is a proposed value: suggest ("try to ..."),
   do not state it as a rule.
6. If facts.caution is given, keep its meaning in the sentence.
7. Do not use generic praise words such as perfect or excellent.
8. Keep each sentence under 30 words. Follow the tone given in the input.
"""


def _lang(lang: str | None) -> str:
    lang = lang or "en"
    if lang not in LANG_NAME:
        raise PromptError(f"lang must be one of {sorted(LANG_NAME)}")
    return lang


@server.prompt(
    name="report",
    version=REPORT_VERSION,
    description=(
        "System prompt for the four-part set report (overview, up to 3 fixes, 1 did-well, "
        "next set). The program supplies every fact; the model writes sentences only."
    ),
)
def report(session_id: str, user_id: str, lang: str = "en") -> PromptResult:
    text = f"""\
Write the sentences of one workout-set report for a person training at home.
The program has already decided every fact: what to fix, what went well, every number,
and the rest time. Your job is only to turn each item's facts into one clear sentence.

Input: a JSON object with
- overview: the set summary (facts, default_text)
- sentences: the items to fix and the item done well (id, section, rule_id, reps, facts,
  default_text)
- next_set: advice for the next set (rule_id, facts, default_text); facts.rest_sec is the
  rest time in seconds, or null
- tone: how to speak to this person

{_RULES}9. In next_set, the only number you may write is facts.rest_sec.
10. Write in {LANG_NAME[_lang(lang)]}.

If you cannot improve an item, return its default_text unchanged.
Reply with JSON only, in this shape:
{{"overview": "...",
  "sentences": [{{"id": "...", "rule_id": "... or null", "reps": [..], "text": "..."}}],
  "next_set": {{"rule_id": "... or null", "text": "..."}}}}
"""
    return PromptResult(
        [Message(text)], meta={"prompt_ref": f"{NAMESPACE}_report_v{REPORT_VERSION}"}
    )


@server.prompt(
    name="next_tip",
    version=NEXT_TIP_VERSION,
    description=(
        "System prompt for one next-set tip. The rest seconds come from the program; "
        "the model writes the sentence only."
    ),
)
def next_tip(session_id: str, user_id: str, lang: str = "en") -> PromptResult:
    text = f"""\
Write one short tip for the person's next set.
Input: a JSON object with rule_id, facts (focus_cue, rest_sec) and default_text.

{_RULES}9. The only number you may write is facts.rest_sec.
10. Write in {LANG_NAME[_lang(lang)]}.

If you cannot improve it, return default_text unchanged.
Reply with JSON only: {{"rule_id": "... or null", "text": "..."}}
"""
    return PromptResult(
        [Message(text)], meta={"prompt_ref": f"{NAMESPACE}_next_tip_v{NEXT_TIP_VERSION}"}
    )
