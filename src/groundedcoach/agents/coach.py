"""D6a 步驟 2：Coach。事實由 claims.build_candidates 決定，語言模型只寫句子。

流程（一律經 MCP 的唯讀呼叫器，一次報告裡 tool、resource、prompt 三種都有呼叫紀錄）：

    session_get_session（tool）          這一組的數據
    profile_get_policy（tool）           個人化策略（名額、口吻、要優先報的關節、提醒句；帶報告的 lang）
    gc://standards/rules/{exercise}      規則（resource）
    coach_report（prompt）               給語言模型的 system 訊息；meta.prompt_ref 寫進報告

休息建議與決策模型結果由前面的站放在 ctx.data（45 站、40 站），這裡只讀。

給語言模型的是候選清單（id、rule_id、下、事實、內建訊息、口吻），回來的只有句子。
每句都要過檢查，沒過就退回內建訊息並在 errors 記 text_rejected：
- id 不在候選裡（或重複）→ 整句丟掉，放進報告的 removed[]
- rule_id 或下（reps）和程式給的不同
- 句子裡的數字不在那一句的事實裡（容許四捨五入到整數；寫成文字的 sixty、六十也算數字）；
  下一組建議裡緊接秒、分鐘的數字一定要等於程式給的休息秒數（分＋秒合起來算），沒綁數字的時間字
  （a minute、幾秒、半分鐘）也擋
- 出現規則代號、特徵名、旗標、退件原因（清單由規則檔與退件原因組成），或其他底線代號
- 有旗標或被退的下時，用了「完美」這類泛稱讚
- 中文報告（lang=zh）的句子帶英文字；做得好的句子用了規則「要改」的訊息（ROY-759）
- 鼓勵句（做得好、沒有重點的下一組）寫成叫人改的更正句（「可以試著…」「不要…」、try to …；ROY-776）
「做得好」只能指到每一下都通過的規則：通過的檢查列（D6b5 outcome＝ok）由這裡先算好交給
claims.build_candidates（和 62 站寫報告 reps[] 用同一個函式）。
規則讀進來後經 verifier.rep_checks.report_rules 換成 session 姿勢後端那組的門檻（calibration.json 的
by_backend），挑句子、算檢查列都用這份，和 60 Verifier、62 逐下檢查同一份（ROY-790／773）。
有傷病的提醒句（policy 的 cautions）由程式保證：模型寫的句子裡沒有，就補在句尾。
語言模型壞掉（逾時、格式錯、沒金鑰）也有報告：全部用內建訊息，meta.llm_fallback 是 true、meta.model 是 null。
語言模型有回答時，meta.model 記實際回答的那顆（主用或備援的 id）。

不放進給語言模型的訊息：使用者背景（身高、體重…）、user_id、session_id。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from groundedcoach.agents.base import ReadOnlyMcpCaller, StationError
from groundedcoach.agents.claims import (
    ClaimsError,
    CoachDraft,
    CoachSentence,
    NumberHit,
    build_candidates,
    numbers_in,
)
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.verifier.checks.c6_praise import PRAISE_WORDS
from groundedcoach.verifier.rep_checks import build_rep_checks, report_rules
from groundedcoach.verifier.templates import latin_words

if TYPE_CHECKING:
    from groundedcoach.llm.client import LLMClient

SESSION_TOOL = "session_get_session"
POLICY_TOOL = "profile_get_policy"
RULES_URI = "gc://standards/rules/{exercise}"
REPORT_PROMPT = "coach_report"
# ctx.data 的兩個鍵：前面的站放、Coach 只讀。格式（審查第 1 輪必修 2）：
#
# DATA_JUDGE（40 站，決策模型）：{第幾下: judge_result[]}（D1f 定；那一下呼叫失敗是 None），
#   或 judge_result 的 list。每筆＝合約 judge_result（contracts/src/judge.ts；
#   judge/models.py 的 JudgeResult.to_dict() 也可以；沒帶 rep 時用鍵補）再加：
#   - maps_to_rule：從 exercises/<動作>/questions.json 那一題照抄（null＝只有模型的題，例 whole_body_in_frame）。
#     一定要帶：真的題號是題庫原名（torso_swing 對到 trunk_swing），沒帶就對不到規則。
#     沒帶時只認「題號＝規則代號」或「q_<規則代號>」；其他對不到的題記 errors 的 judge_unmapped。
#   - provider、model、question_text：選填，沒帶時報告的 basis.model 寫 unknown（question_text 寫題號）。
#   鍵沒有（或是空的）：候選只有規則那一欄，報告照樣產生。
# DATA_REST（45 站，休息建議）：dict，照 C1c 的 RestAdvice：seconds、basis、reason{en,zh}
#   （範例 tests/fixtures/coach/rest_advice.json）。
#   鍵沒有、或 seconds 不是 ≥0 的數字：報告的 rest_sec 是 null，rest_basis 寫原因。
DATA_JUDGE = "judge_results"
DATA_REST = "rest_advice"
LLM_ROLE = "coach"
MAX_TEXT = 400  # 一句話的字數上限（合約 Str 是 2000；超過 400 一定不是一句）
DEFAULT_BUDGET_SEC = 90.0  # 語言模型這一步最多等多久（含備援）；GC_COACH_LLM_BUDGET_SEC

# 語言模型的輸出格式（strict json_schema：每個物件都 additionalProperties false、鍵全必填）
LLM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["overview", "sentences", "next_set"],
    "properties": {
        "overview": {"type": "string"},
        "sentences": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "rule_id", "reps", "text"],
                "properties": {
                    "id": {"type": "string"},
                    "rule_id": {"type": ["string", "null"]},
                    "reps": {"type": "array", "items": {"type": "integer"}},
                    "text": {"type": "string"},
                },
            },
        },
        "next_set": {
            "type": "object",
            "additionalProperties": False,
            "required": ["rule_id", "text"],
            "properties": {
                "rule_id": {"type": ["string", "null"]},
                "text": {"type": "string"},
            },
        },
    },
}

# 代號只認帶底線的字（low_confidence、trunk_swing）：清單裡沒底線的代號（例 paused）是一般英文字，
# 擋了會誤殺正常句子（"you paused at the top"）。清單外的底線字也擋（code_like：模型自編的代號）。
_CODE_TOKEN = re.compile(r"[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+")
_IMAGE = re.compile(r"base64,|^\s*(?:/9j/|iVBOR)")
# 鼓勵句（做得好、沒有重點的下一組）不能寫成更正句（ROY-776，emily 片）：要改的只放在要改的那一段，
# 鼓勵句的事實是「這項檢查通過了」，叫人改的話沒有根據。只收叫人改的說法；「維持」「保持」照常收。
# ROY-800：看上下文，不看單字。同一個詞有「叫人做」和「已經做到」兩種寫法：「要注意」是更正，
# 「很注意」是誇獎；「避免擺動」是更正，「成功避免了」是誇獎。誤擋只是退回內建句（安全），
# 漏擋才會把更正句當成鼓勵（ROY-776 的錯），所以動詞類只排除「已經做到」的寫法，其他都算更正。
# ROY-802（第 2 輪）：再收窄會誤擋鼓勵句的樣式、補上漏擋的更正說法。休息不是動作更正：
# 「沒有重點的下一組」那句（claims.py，type encouragement）本來就要講先休息幾秒。
_ZH_CLAUSE = r"[^，。！？；,.!?;]"  # 同一個分句裡的字
_ZH_SENT = r"[^。！？；.!?;]"  # 同一句裡的字（可以跨逗號）
# 「手肘要貼緊」：要＋動詞是叫人做。不算的：只要、重要、需要、主要、想要、快要、將要、必要、
# 不要（另一條管）；「要繼續／保持／維持／加油」「也要這樣／一樣」是叫人照這樣做；
# 「要是」＝如果；要求、要領、要點、要素是名詞；「要（先、多）休息」是休息建議
_ZH_YAO = r"(?<![只重需主想快將必不])要(?!繼續|保持|維持|加油|這樣|一樣|是|求|領|點|素|[先多]?休息)"
# 「記得把手肘收好」：叫人做；「記得繼續保持」「記得先休息」照上一條的理由不算
_ZH_JIDE = r"記得(?!繼續|保持|維持|[先多]?休息)"
# 「手肘別往外張」「別借力」：叫人別做。特別、分別、個別、差別、區別、類別裡的「別」不是；
# 「別擔心」「別怕」「別緊張」是安撫，「別停」「別放棄」和「不要停」一樣是繼續保持；別人、別的＝其他
_ZH_BIE = r"(?<![特分個差區類])別(?!擔心|怕|緊張|放棄|停|人|的)"
# 「手肘不能往前跑」：叫人別做；「好得不能再好」「不能更好」是誇獎的固定說法
_ZH_BUNENG = r"不能(?!再好|更好)"
# 「再…」：叫人多做一些；「再接再厲」是加油的固定說法（兩個「再」都不算）
_ZH_ZAI = r"(?<!再接)再(?!接再厲)"
# 前面同一個分句裡（往前 10 個字內）有「比」：「比上一組慢一點」是在說和上一組比的結果，不是叫人慢一點。
# Python 的 lookbehind 要固定長度，所以每個長度各寫一個。「比」在後面（「慢一點比較好」）照擋。
_NOT_AFTER_BI = "".join(f"(?<!比{_ZH_CLAUSE}{{{n}}})" for n in range(11))
_CORRECTION_ZH = re.compile(
    "|".join(
        (
            # 提示詞第 5 條的建議寫法「可以試著…」、「試試…」
            r"(?:可以)?試著|試試",
            # 「可以再貼近」「可以把手肘…」「可以讓…」：叫人怎麼做；「可以看出」這類不算；
            # 「可以多休息一下」是休息建議（ROY-802），不算
            r"可以(?:再|把|讓|多(?!休息)|少|更|稍微)",
            # 「再收一點」「再貼近一些」：叫人多做一些（同一個分句內）
            r"再[^，。！？；,.!?;]{0,8}?(?:一點|一些)",
            # 「快一點」「慢一點」：叫人改節奏；「收緊一點」「夾緊一些」「貼緊身體一點」：叫人改位置
            # （ROY-802）。中間有「了」（「收緊了一點」）是做到了；前面有「比」是比較句，都不算
            _NOT_AFTER_BI + r"(?:[快慢]|[收夾貼]緊[^，。！？；,.!?;了]{0,4}?)(?:一點|一些)",
            # 「下次…」（ROY-802 收窄）：後面 10 個字內接叫人改的說法才算（「下次可以…」「下次把手肘…」）；
            # 「下次也這樣做」「下次一樣穩」「下次繼續保持」是叫人照這樣做，不算
            r"下次(?!也|一樣|繼續|照樣|同樣|保持|維持)(?="
            + _ZH_SENT
            + r"{0,10}?(?:可以|試|把|讓|注意|不要|"
            + "|".join((_ZH_YAO, _ZH_ZAI, _ZH_JIDE, _ZH_BIE, _ZH_BUNENG))
            + "))",
            # 叫人別做：「不要讓手肘外飄」「身體不要擺」；「不要停」「不要放棄」是繼續保持的意思，不算
            r"不要(?!停|放棄)",
            # ROY-802 補擋：要＋動詞、記得、別、不能（理由在上面各自的定義）
            _ZH_YAO,
            _ZH_JIDE,
            _ZH_BIE,
            _ZH_BUNENG,
            # 「應該…」＝英文 should。ROY-802：後面接很、會、是、感覺、看起來（＝should be／feel／look）
            # 是在說應該會怎樣（「應該很輕鬆」），不算；同一個分句後面又有「更」（「應該會更穩」）是建議，照擋
            r"應該(?!(?:很|會|是|感覺|覺得|看起來)(?!" + _ZH_CLAUSE + r"*更))",
            # 「要注意」「注意手肘」；「很注意」「有注意到」「注意得很好」是誇做到了，不算；
            # 「注意力」是名詞（ROY-802），不算
            r"(?<![很有都])注意(?![到了得力])",
            # 「要避免」「避免擺動」；「成功避免了」「有避免」「避免得很好」是做到了，不算
            r"(?<!成功)(?<![有都已經])避免(?![了得])",
            # 叫人改：「要調整」「放慢下放」；「調整得很到位」「有放慢」「改善了」是做到了，不算。
            # 「放慢後」「放慢之後」「放慢以後」說的是放慢以後看到的結果（ROY-802 補「之後」「以後」），不算；
            # 同一句後面有「會」（「放慢之後會更穩」）是還沒發生的事，是建議，照擋
            r"(?<![有都已經])(?:調整|改善|修正|放慢|加快)(?![了得好過到])"
            r"(?![之以]?後(?!" + _ZH_SENT + r"*會))",
        )
    )
)
_EN_CLAUSE = r"[^.!?;,]"  # 同一個分句裡的字
# 比現在多做一些的比較級
_EN_MORE = r"(?:tighter|closer|slower|faster|steadier|stiller|straighter|more|less)"
# 不是繼續保持的 keep（keep it up、keep this up、keep up、keep going、keep doing、keep the same 不算）
_EN_KEEP = r"\bkeep\b(?!\s+(?:(?:(?:it|this|that)\s+)?up|going|doing|the\s+same)\b)"
# 英文：和中文同一套想法。單獨的 try、keep 不算（「Try this:」「Keep it up!」）。
_CORRECTION_EN = re.compile(
    "|".join(
        (
            # 提示詞第 5 條的「try to …」「try not to …」
            r"\btry(?:ing)?\s+(?:to|not)\b",
            # 「try keeping …」「try tucking …」
            r"\btry\s+\w+ing\b",
            # 「you could keep …」：叫人怎麼做；couldn't 不算（\b 擋掉）。
            # ROY-802：could see／tell／notice 是在說看得出來（「You could see the control」），不算
            r"\bcould\b(?!\s+(?:see|tell|notice)\b)",
            # 「you should …」：叫人怎麼做。ROY-802：should feel／look／be 是在說應該會怎樣
            # （「This should feel easy」「how a curl should look」），不算；同一個分句後面接比較級
            # （「should be closer」）是叫人改，照擋
            r"\bshould\b(?!\s+(?:feel|look|be)\b(?!" + _EN_CLAUSE + r"*\b" + _EN_MORE + r"\b))",
            # ROY-802 補擋：「You shouldn't swing」＝叫人別做（should 的 \b 擋掉了 shouldn't）；
            # shouldn't worry／need 是安撫，和 don't 一樣不算
            r"\bshouldn['’]t\b(?!\s+(?:worry|need)\b)",
            # 「next time …」（ROY-802 收窄）：同一句後面 20 個字內接叫人做動作的動詞才算
            # （和這裡其他樣式用的動詞同一組）；「Next time, keep the same form」「Keep it up next time」
            # 是叫人照這樣做，不算
            r"\bnext\s+time\b(?=[^.!?;]{0,20}?(?:\b(?:try|remember|focus|watch|tuck|pull|squeeze"
            r"|pin|brace|bring|lower|control)\b|" + _EN_KEEP + r"))",
            r"\bmake\s+sure\b",
            # 叫人別做；「don't stop」「don't change a thing」「don't give up」是繼續保持的意思，不算；
            # ROY-802：「Don't worry」是安撫，「You don't need to change anything」是說不用改，不算
            r"\b(?:don['’]t|do\s+not)\b(?!\s+(?:stop|change|give\s+up|quit|worry|need)\b)",
            # 祈使的 avoid；avoided、avoiding 是做到了，不算（和中文「避免了」一樣）
            r"\bavoid\b",
            r"\b(?:slow\s+down|speed\s+up)\b",
            # 祈使句開頭（句首、標點後）叫人做動作：「Tuck your elbows」「…, pull them in」。
            # ROY-802：pull off（做到）、brace yourself（準備好）是固定說法，不算；補 focus on、watch、
            # control the／your。focus、control 單獨常是名詞（「Great focus」「Control was great」），
            # 所以只認句首的祈使寫法
            r"(?:^|(?<=[.!?;:,])|(?<=[.!?;:,]\s))(?:tuck|pull(?!\s+(?:(?:it|this|that)\s+)?off\b)"
            r"|squeeze|pin|brace(?!\s+yourself\b)|focus\s+on|watch|control\s+(?:the|your))\b",
            # 「keep … tighter」「keep … more still」：叫人比現在多做一些；ROY-802 補「keep … from
            # drifting」（叫人別讓它跑掉）。中間不跨逗號（「Keep it up, … much more stable」是兩件事），
            # keep it up／going／doing／the same 是繼續保持，不算
            _EN_KEEP + _EN_CLAUSE + r"*?\b(?:" + _EN_MORE + r"|from)\b",
            # ROY-802 補擋：「Keep your elbows tucked」：指定身體部位放哪裡＝動作指示（＝中文「手肘要…」）。
            # 「Keep your elbows like that」也會被擋，那只是退回內建句（安全）
            r"\bkeep\s+(?:your|the|those|both)\s+(?:elbows?|upper\s+arms?|arms?|wrists?|shoulders?"
            r"|back|torso|body|core|hips?)\b",
            # ROY-802 補擋：「Remember to keep …」＝中文「記得…」；remember to rest 是休息建議，不算
            r"\bremember\s+to\b(?!\s+rest\b)",
            # ROY-802 補擋：「Stop swinging」；never stop、don't stop、do not stop 是繼續保持，不算；
            # stopped 是做到了（\b 擋掉）
            r"(?<!never\s)(?<!not\s)(?<!n['’]t\s)\bstop\b",
            # ROY-802 補擋：「Lower the weight more slowly」；lowered 是做到了（\s 擋掉），lower back 沒有 the
            r"\blower\s+(?:the|your)\b",
            # ROY-802 補擋：「Bring your elbows closer」；bring 單獨（「Bring that energy」）不算
            r"\bbring\b" + _EN_CLAUSE + r"*?\b(?:closer|tighter)\b",
        )
    ),
    re.IGNORECASE,
)


def correction_cue(text: str) -> str | None:
    """句子裡叫人改的說法（中文、英文各一組有上下文的樣式）；沒有回 None。"""
    m = _CORRECTION_ZH.search(text) or _CORRECTION_EN.search(text)
    return m.group(0) if m else None


@dataclass
class Rejection:
    """一句被退回內建訊息（或被丟掉）的紀錄：證據用的前後對照。"""

    sentence_id: str
    reason: str
    llm_text: str
    final_text: str | None  # 被丟掉的是 None


@dataclass
class CoachResult:
    report: dict[str, Any]
    draft: CoachDraft
    messages: list[dict[str, Any]] | None = None  # 送給語言模型的訊息
    prompt_ref: str | None = None
    llm_fallback: bool = True
    model: str | None = None  # 實際回答的語言模型 id（主用或備援）；llm_fallback 時 None
    rejections: list[Rejection] = field(default_factory=list)


# ---- 讀 MCP ---------------------------------------------------------------------------


def _data(result: Any, what: str) -> Any:
    data = getattr(result, "data", None)
    if data is None:
        data = getattr(result, "structured_content", None)
    if data is None:
        raise StationError("coach_input_missing", f"{what} returned no data")
    return data


async def _read_json_resource(mcp: ReadOnlyMcpCaller, uri: str, what: str) -> Any:
    contents = await mcp.read_resource(uri)
    text = next((getattr(c, "text", None) for c in contents if getattr(c, "text", None)), None)
    if text is None:
        raise StationError("coach_input_missing", f"{what} has no text content")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise StationError("coach_input_invalid", f"{what} is not JSON") from None


async def _system_prompt(
    mcp: ReadOnlyMcpCaller, session_id: str, user_id: str, lang: str
) -> tuple[str, str]:
    result = await mcp.get_prompt(
        REPORT_PROMPT, {"session_id": session_id, "user_id": user_id, "lang": lang}
    )
    parts = [getattr(m.content, "text", "") for m in result.messages]
    text = "\n".join(p for p in parts if p)
    if not text.strip():
        raise StationError("coach_prompt_empty", f"{REPORT_PROMPT} returned no text")
    meta = getattr(result, "meta", None) or {}
    return text, str(meta.get("prompt_ref") or REPORT_PROMPT)


# ---- 給語言模型的內容 -------------------------------------------------------------------


def _item(s: CoachSentence) -> dict[str, Any]:
    return {
        "id": s.id,
        "section": s.section,
        "rule_id": s.rule_id,
        "reps": list(s.reps),
        # 「做得好」是鼓勵句：不帶 suggestion，不然提示詞第 5 條（suggestion 就寫「try to …」、
        # 中文「可以試著…」）會讓語言模型把它寫成更正句（ROY-776，emily 片）。報告的 certainty 不變。
        "certainty": None if s.section == "did_well" else s.certainty,
        "facts": s.facts,
        "default_text": s.default_text,
    }


# 中文報告另外寫明：提示詞的建議口吻例句是英文的（"try to ..."，mcp/servers/coach.py 規則 5），
# 12/13 實測模型照抄成「第 4、9 下Try to …」（ROY-759）。檢查仍會擋下帶英文的句子（check_text）。
LANGUAGE_NOTE = {
    "zh": (
        "Write every sentence in Traditional Chinese as used in Taiwan, with no English words. "
        "For a suggestion write 「可以試著…」 instead of “try to …”."
    ),
}


def llm_payload(draft: CoachDraft) -> dict[str, Any]:
    """候選清單：只有句子要用的事實。不放 user_id、session_id、使用者背景。"""
    middle = [*draft.to_fix, *([draft.did_well] if draft.did_well else [])]
    ns = draft.next_set_sentence
    return {
        "lang": draft.lang,
        **({"language_note": LANGUAGE_NOTE[draft.lang]} if draft.lang in LANGUAGE_NOTE else {}),
        "tone": draft.policy.tone,
        "overview": {
            "facts": draft.overview_sentence.facts,
            "default_text": draft.overview_sentence.default_text,
        },
        "sentences": [_item(s) for s in middle],
        "next_set": {"rule_id": ns.rule_id, "facts": ns.facts, "default_text": ns.default_text},
    }


def llm_messages(system_text: str, draft: CoachDraft) -> list[dict[str, Any]]:
    user = json.dumps(llm_payload(draft), ensure_ascii=False, indent=1)
    return [{"role": "system", "content": system_text}, {"role": "user", "content": user}]


# ---- 檢查一句話 ---------------------------------------------------------------------------


def _round_half_up(a: float) -> int:
    return int(math.copysign(math.floor(abs(a) + 0.5), a))


def _allowed(x: float, allowed: Sequence[float]) -> bool:
    """等於事實裡的數字；或是它四捨五入到整數（事實 ≥ 1 才算，免得機率 0.3 放行「0」）。"""
    for a in allowed:
        if abs(x - a) < 1e-9:
            return True
        if x.is_integer() and abs(a) >= 1 and x == _round_half_up(a):
            return True
    return False


# 下一組建議裡的時間字：一定要綁著數字（「Rest a minute」「休息幾秒」「半分鐘」沒有數字，不能繞過休息秒數）。
# 單數的 second 不算（a second set 是「第二組」）。
_TIME_WORD = re.compile(r"\b(?:minutes?|mins?|seconds|secs?)\b|分鐘|秒", re.IGNORECASE)
# 分＋秒合起來算（1 minute 30 seconds、1 minute and 30 seconds、1分30秒）
_MIN_SEC_JOIN = re.compile(r"\s*(?:,\s*)?(?:and\s+)?", re.IGNORECASE)


def _rest_ok(seconds: float, rest: float | None) -> bool:
    """等於程式給的休息秒數；或是它四捨五入到整數。"""
    if rest is None:
        return False
    if abs(seconds - rest) < 1e-9:
        return True
    return seconds.is_integer() and rest >= 1 and seconds == _round_half_up(rest)


def _rest_problem(text: str, hits: Sequence[NumberHit], rest: float | None) -> str | None:
    times = [h for h in hits if h.seconds is not None]
    for m in _TIME_WORD.finditer(text):
        if not any(h.start <= m.start() < h.end for h in times):
            return f"rest_sec_mismatch:{m.group(0)}"
    i = 0
    while i < len(times):
        h, seconds = times[i], times[i].seconds or 0.0
        nxt = times[i + 1] if i + 1 < len(times) else None
        if (
            h.unit == "min"
            and nxt is not None
            and nxt.unit == "sec"
            and _MIN_SEC_JOIN.fullmatch(text, h.end, nxt.start)
        ):
            seconds += nxt.seconds or 0.0
            i += 1
        if not _rest_ok(seconds, rest):
            return f"rest_sec_mismatch:{h.text}"
        i += 1
    return None


def check_text(s: CoachSentence, text: Any, draft: CoachDraft) -> str | None:
    """沒問題回 None，有問題回原因（給 errors 與證據看）。"""
    if not isinstance(text, str) or not text.strip():
        return "empty_text"
    if len(text) > MAX_TEXT:
        return "too_long"
    if _IMAGE.search(text):
        return "image_data"
    if draft.lang == "zh":
        # 提醒句由程式照 policy 帶（語言跟著使用者背景），不算模型寫的
        caution = s.facts.get("caution")
        probe = text.replace(caution, "") if isinstance(caution, str) and caution else text
        if foreign := latin_words(probe):
            return f"not_in_report_language:{foreign[0]}"
    low = text.casefold()
    if cue := next((b for b in s.banned if b.casefold() in low), None):
        return f"fix_cue_in_did_well:{cue}"
    if (s.section == "did_well" or s.type == "encouragement") and (cue := correction_cue(text)):
        return f"correction_in_encouragement:{cue}"
    for tok in _CODE_TOKEN.findall(text):
        kind = "code_word" if tok.lower() in draft.forbidden_codes else "code_like"
        return f"{kind}:{tok}"
    hits = numbers_in(text)  # 數字寫成文字（sixty、六十）也算
    if s.section == "next_set":
        # 下一組建議裡的時間（分鐘換算成秒）只能是程式給的休息秒數；規則訊息裡的數字不能拿來當秒數
        problem = _rest_problem(text, hits, draft.next_set["rest_sec"])
        if problem:
            return problem
    for h in hits:
        if s.section == "next_set" and h.seconds is not None:
            continue
        if not _allowed(h.value, s.allowed_numbers):
            return f"number_not_in_facts:{h.text}"
    if draft.has_flags:
        low = text.lower()
        word = next((w for w in PRAISE_WORDS if w.lower() in low), None)
        if word:
            return f"generic_praise:{word}"
    return None


def _bare(text: str) -> str:
    """比對提醒句用：去掉標點、空白，不分大小寫。"""
    return re.sub(r"[\W_]+", "", text).casefold()


def _echo_problem(s: CoachSentence, item: Mapping[str, Any]) -> str | None:
    if item.get("rule_id") != s.rule_id:
        return "changed_rule_id"
    reps = item.get("reps")
    if reps is None:
        return None
    ints = isinstance(reps, list) and all(
        isinstance(r, int) and not isinstance(r, bool) for r in reps
    )
    if not ints or sorted(reps) != sorted(s.reps):
        return "changed_reps"
    return None


# ---- 套用語言模型的輸出 -----------------------------------------------------------------


def _removed_sentence(n: int, item: Any) -> dict[str, Any]:
    raw = item.get("text") if isinstance(item, Mapping) else item
    text = str(raw or "")[:MAX_TEXT]
    if _IMAGE.search(text):
        text = "[removed: image data]"
    return {
        "id": f"x{n}",
        "text": text,
        "type": "encouragement",
        "evidence": [],
        "rule_id": None,
        "joint": None,
        "required_view": None,
        "section": "to_fix",
        "check_ids": [],
        "basis": {"kind": "none", "rule": None, "model": None},
        "keyframes": [],
        "certainty": "firm",
        "rank_reason": None,
        "verifier": {
            "status": "undecidable",
            "inner_verdict": "unsupported",
            "check": "coach_ids",
            "reason": "The sentence id is not one of the program's candidates; dropped.",
            "reason_code": "not_in_candidates",
            "original_text": None,
        },
    }


@dataclass
class _Applied:
    errors: list[dict[str, Any]] = field(default_factory=list)
    removed: list[dict[str, Any]] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)


def apply_llm_output(draft: CoachDraft, data: Any) -> _Applied:
    """把語言模型的句子放進草稿（就地改 text）；沒過檢查的退回內建訊息。

    整份輸出形狀不對（不是物件、sentences 不是陣列…）丟 ValueError，呼叫端整份退回內建訊息。
    """
    if not isinstance(data, Mapping) or not isinstance(data.get("sentences") or [], list):
        raise ValueError("model output is not an object with a sentences list")
    out = _Applied()

    def reject(s: CoachSentence, reason: str, llm_text: Any) -> None:
        s.text = s.default_text
        out.errors.append(
            {"code": "text_rejected", "message": f"{s.id}: {reason}", "rule_id": s.rule_id}
        )
        out.rejections.append(Rejection(s.id, reason, str(llm_text), s.text))

    def accept(s: CoachSentence, text: Any, echo: str | None = None) -> None:
        reason = echo or check_text(s, text, draft)
        if reason:
            reject(s, reason, text)
            return
        s.text = text.strip()
        caution = s.facts.get("caution")
        if caution and _bare(caution) not in _bare(s.text):  # 提醒句由程式保證：模型漏掉就補在句尾
            s.text = f"{s.text} {caution}"

    accept(draft.overview_sentence, data.get("overview"))

    middle = {s.id: s for s in [*draft.to_fix, *([draft.did_well] if draft.did_well else [])]}
    seen: set[str] = set()
    for item in data.get("sentences") or []:
        sid = item.get("id") if isinstance(item, Mapping) else None
        s = middle.get(sid) if isinstance(sid, str) else None
        if s is None or not isinstance(sid, str) or sid in seen:
            n = len(out.removed) + 1
            out.removed.append(_removed_sentence(n, item))
            text = item.get("text") if isinstance(item, Mapping) else item
            out.rejections.append(Rejection(str(sid), "not_in_candidates", str(text), None))
            continue
        seen.add(sid)
        accept(s, item.get("text"), _echo_problem(s, item))
    for sid, s in middle.items():
        if sid not in seen:
            out.errors.append(
                {
                    "code": "text_missing",
                    "message": f"{sid}: no sentence from the model",
                    "rule_id": s.rule_id,
                }
            )

    ns = draft.next_set_sentence
    nxt = data.get("next_set")
    if isinstance(nxt, Mapping):
        echo = "changed_rule_id" if nxt.get("rule_id") != ns.rule_id else None
        accept(ns, nxt.get("text"), echo)
    else:
        out.errors.append(
            {
                "code": "text_missing",
                "message": f"{ns.id}: no next_set from the model",
                "rule_id": ns.rule_id,
            }
        )
    return out


# ---- 對外 -----------------------------------------------------------------------------


def _llm_budget() -> float:
    raw = os.environ.get("GC_COACH_LLM_BUDGET_SEC")
    if not raw:
        return DEFAULT_BUDGET_SEC
    try:
        value = float(raw)
    except ValueError:
        raise GCError(f"GC_COACH_LLM_BUDGET_SEC 要是秒數，收到 {raw!r}") from None
    if value <= 0:
        raise GCError(f"GC_COACH_LLM_BUDGET_SEC 要大於 0，收到 {raw!r}")
    return value


def _one_line(e: BaseException) -> str:
    return f"{type(e).__name__}: {' '.join(str(e).split())}"[:300]


async def write_report(
    mcp: ReadOnlyMcpCaller,
    client: LLMClient | None,
    *,
    session_id: str,
    user_id: str,
    exercise: str | None = None,
    lang: str = "en",
    judge_results: Sequence[Mapping[str, Any]] | Mapping[Any, Any] | None = None,
    rest_advice: Mapping[str, Any] | None = None,
    job_id: str = "local",
    questions: Any = None,
) -> CoachResult:
    """經 MCP 取數據、policy、規則、提示詞，寫一份合約格式的報告。client 是 None＝不叫語言模型。

    questions：10 站放的題目（gc://standards/questions/{exercise}）；沒給時逐下檢查自己讀動作資料夾。
    """
    if not isinstance(mcp, ReadOnlyMcpCaller):
        raise StationError("coach_needs_readonly", "Coach must use the read-only MCP caller")
    session = _data(await mcp.call_tool(SESSION_TOOL, {"session_id": session_id}), SESSION_TOOL)
    exercise = exercise or (session.get("exercise") if isinstance(session, Mapping) else None)
    if not exercise:
        raise StationError("coach_input_invalid", "no exercise in the job or the session")
    # 提醒句照報告的語言（ROY-759 P1-2）；不帶 lang 時 policy 照使用者背景的語言
    policy = _data(
        await mcp.call_tool(POLICY_TOOL, {"user_id": user_id, "exercise": exercise, "lang": lang}),
        POLICY_TOOL,
    )
    raw_rules = await _read_json_resource(mcp, RULES_URI.format(exercise=exercise), "rules")
    try:  # 門檻換成這份 session 姿勢後端那組，和 60、62 同一個函式（ROY-790／773）
        calibrated = report_rules(raw_rules, session)
    except (GCError, LookupError, TypeError, ValueError) as e:  # 規則格式不對、校正紀錄不合格
        raise StationError("coach_input_invalid", f"rules: {_one_line(e)}") from None
    rules = asdict(calibrated)  # claims 收 rules.json 形狀的 dict
    system_text, prompt_ref = await _system_prompt(mcp, session_id, user_id, lang)
    outcomes = _check_outcomes(session, calibrated, judge_results, questions)
    passing = fixable = None
    if outcomes is not None:
        passing = {cid for cid, o in outcomes.items() if o == "ok"}
        fixable = {cid for cid, o in outcomes.items() if o == "fix"}
    try:
        draft = build_candidates(
            session,
            rules,
            judge_results,
            policy,
            rest_advice,
            lang,
            passing=passing,
            fixable=fixable,
        )
    except ClaimsError as e:
        raise StationError("coach_input_invalid", str(e)) from None

    result = CoachResult(report={}, draft=draft, prompt_ref=prompt_ref)
    errors: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    if client is None:
        errors.append(
            {
                "code": "llm_failed",
                "message": "no LLM client (GC_COACH_LLM=off or no key)",
                "rule_id": None,
            }
        )
    else:
        budget = _llm_budget()  # 設定錯直接報錯（不算語言模型壞掉，不退回內建訊息）
        result.messages = llm_messages(system_text, draft)
        try:
            reply = await asyncio.wait_for(
                client.achat_json(
                    result.messages,
                    role=LLM_ROLE,
                    schema=LLM_SCHEMA,
                    session_id=session_id,
                    prompt_ref=prompt_ref,
                    lang=lang,
                ),
                timeout=budget,
            )
            applied = apply_llm_output(draft, reply.data)
        except Exception as e:  # 語言模型壞掉（逾時、格式、輸出形狀不對）也要有報告；取消照樣往上丟
            for s in draft.sentences():
                s.text = s.default_text
            errors.append({"code": "llm_failed", "message": _one_line(e), "rule_id": None})
        else:
            errors += applied.errors
            removed = applied.removed
            result.rejections = applied.rejections
            result.llm_fallback = False
            result.model = reply.model

    result.report = draft.to_report(
        removed=removed,
        extra_errors=errors,
        meta={
            "source": "coach",
            "verified_by": None,
            "prompt_ref": prompt_ref,
            "llm_fallback": result.llm_fallback,
            "model": result.model,
        },
        job_id=job_id,
    )
    return result


def _check_outcomes(
    session: Any, rules: Any, judge_results: Any, questions: Any
) -> dict[str, str] | None:
    """檢查列 id → outcome（D6b5 的 reps[].checks[]：ok、fix、undecidable）。outcome＝ok 的給「做得好」挑，
    fix 的給要改的、下一組挑（ROY-776）。算不出來（例：session 沒有 reps）回 None：claims 只看規則，
    查核（60 站）照樣擋下引用不能講的檢查的句子。"""
    try:
        rows = build_rep_checks(session, rules, judge_results, questions=questions)
    except (GCError, LookupError, TypeError, ValueError):  # 格式不對：claims 自己會報清楚的錯
        return None
    return {c["check_id"]: c["outcome"] for r in rows for c in r["checks"]}


def load_client() -> LLMClient | None:
    """GC_COACH_LLM=off 回 None（全部用內建訊息）；其他情況用 X16 的 client（金鑰由 .env 載入）。

    沒金鑰回 None；其他設定錯（GCError）照樣往上丟，不默默用預設（agents/settings.py）。
    """
    mode = (os.environ.get("GC_COACH_LLM") or "on").strip().lower()
    if mode not in ("on", "off"):
        raise GCError(f"GC_COACH_LLM 只能是 on 或 off，收到 {mode!r}")
    if mode == "off":
        return None
    from groundedcoach.config import load_settings
    from groundedcoach.llm.client import make_client

    try:
        return make_client(load_settings(), fake=False)
    except MissingAPIKey:  # 只有沒金鑰才退回內建訊息；其他設定錯照樣往上丟
        return None
