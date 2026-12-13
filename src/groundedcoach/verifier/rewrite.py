"""查核不過的句子請語言模型改寫一次（D6b3）。

- 提示詞經 MCP 取（命名表 contracts/mcp/verifier.json 的 prompt `verifier_rewrite`），程式只在後面
  接一則訊息：原句、原因代碼、可引用的事實（JSON）。改提示詞不用改程式。
- 語言模型用 X16 的 `achat_json(role="rewrite")`：主用 Qwen、備援 DeepSeek 由 client 處理。
  這裡每句只呼叫一次；逾時、出錯、client 沒有 achat_json ⇒ 回 text=None，交給固定句。
- 可引用事實＝這一組的 summary、規則門檻、句子引用的那幾下在表上的值。改寫的句子出現事實裡沒有的
  數字 ⇒ 視為沒過（unknown_numbers）。裁定仍是規則式的，語言模型不判對錯。
- 改寫照報告的語言：程式接的那則訊息寫明要用哪種語言（ROY-759）；中文報告的改寫帶英文字，
  verifier_agent 當成沒過。
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import REP_ROW_FIELDS
from groundedcoach.verifier.checks import form_check
from groundedcoach.verifier.outcome import reason_code
from groundedcoach.verifier.rules_verifier import ClaimVerdict

REWRITE_PROMPT = "verifier_rewrite"  # 掛載後的名字（contracts/mcp/verifier.json）
REWRITE_ROLE = "rewrite"  # X16 的用途名
REWRITE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text"],
    "properties": {"text": {"type": "string"}},
}
REQUEST_HEADER = (
    "Rewrite the sentence once so that it only states the facts below. "
    'Use no number that is not in the facts. Reply as JSON {"text": "..."}.'
)
# 改寫要用的語言（和 Coach 的提示詞同一種說法）；接在 REQUEST_HEADER 同一行後面
LANG_LINE = {
    "en": "Write the sentence in English.",
    "zh": "Write the sentence in Traditional Chinese as used in Taiwan (繁體中文), with no English words.",
}

# 前面只排除數字與小數點（不從數字中間起算）；不用 \w：它也吃中日文字與英文字母，
# 「擺了25度」的 25、「rep7」的 7 會漏掉
_NUM_RE = re.compile(r"(?<![0-9.])-?\d+(?:\.\d+)?")


class PromptSource(Protocol):
    async def get_prompt(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...


def build_facts(sentence: dict, session: dict, rules: ExerciseRules) -> dict[str, Any]:
    """這句可以引用的事實。表上的值用 session 的（不是句子寫的）。"""
    summary = session.get("summary") or {}
    rows = {r.get("rep"): r for r in session.get("reps") or []}
    cited: list[int] = []
    fields: list[str] = []
    for ev in sentence.get("evidence") or []:
        if not isinstance(ev, dict) or isinstance(ev.get("rep"), list | dict):
            continue  # rep 不能當表的鍵（list、dict）就不認，和 C5 一樣
        if ev.get("rep") not in rows:
            continue
        if ev["rep"] not in cited:
            cited.append(ev["rep"])
        fld = ev.get("field")
        if isinstance(fld, str) and fld in REP_ROW_FIELDS and fld not in fields:
            fields.append(fld)
    rep_rows = [
        {"rep": n, **{f: rows[n].get(f) for f in fields}, "flags": rows[n].get("flags") or []}
        for n in sorted(cited)
    ]
    fc = form_check(rules, sentence.get("rule_id"))
    rule = None
    if fc is not None:
        rule = {k: fc.get(k) for k in ("feature", "op", "value")}
        rule = {"rule_id": fc["id"], **rule}
        alts = [{k: alt.get(k) for k in ("feature", "op", "value")} for alt in fc.get("or", [])]
        if alts:
            rule["or"] = alts
    return {
        "exercise": rules.exercise,
        "reps_counted": summary.get("reps_counted"),
        "reps_rejected": summary.get("reps_rejected"),
        "view": summary.get("dominant_view"),
        "rule": rule,
        "rep_rows": rep_rows,
    }


def _numbers(obj: Any) -> list[float]:
    if isinstance(obj, bool) or obj is None:
        return []
    if isinstance(obj, int | float):
        return [float(obj)]
    if isinstance(obj, dict):
        return [n for v in obj.values() for n in _numbers(v)]
    if isinstance(obj, list | tuple):
        return [n for v in obj for n in _numbers(v)]
    return []


def unknown_numbers(text: str, facts: dict[str, Any]) -> list[str]:
    """句子裡、可引用事實找不到的數字（照句子寫的位數四捨五入後比）。"""
    known = _numbers(facts)
    bad: list[str] = []
    for tok in _NUM_RE.findall(text):
        places = len(tok.split(".", 1)[1]) if "." in tok else 0
        said = float(tok)
        if not any(round(k, places) == said for k in known):
            bad.append(tok)
    return bad


@dataclass
class RewriteAttempt:
    text: str | None  # None：沒拿到改寫（沒有 client、逾時、出錯、沒有提示詞）
    problem: (
        str | None
    )  # 沒拿到時的原因代碼：llm_unavailable｜llm_timeout｜llm_error｜prompt_unavailable
    llm_calls: int
    model: str | None = None
    call_id: str | None = None


def _messages(prompt_result: Any) -> list[dict[str, str]]:
    out = []
    for m in getattr(prompt_result, "messages", None) or []:
        content = getattr(m, "content", None)
        text = getattr(content, "text", None)
        if isinstance(text, str):
            out.append({"role": str(getattr(m, "role", "user")), "content": text})
    return out


class Rewriter:
    """一句改寫一次：MCP 取提示詞 → achat_json(role="rewrite")，有逾時。"""

    def __init__(
        self,
        prompts: PromptSource | None,
        client: Any,
        *,
        session_id: str | None,
        lang: str,
        timeout_s: float,
    ) -> None:
        self.prompts = prompts
        self.client = client
        self.session_id = session_id
        self.lang = lang
        self.timeout_s = timeout_s

    async def __call__(
        self, sentence: dict, verdict: ClaimVerdict, facts: dict[str, Any]
    ) -> RewriteAttempt:
        if self.client is None or not hasattr(self.client, "achat_json"):
            return RewriteAttempt(None, "llm_unavailable", 0)
        code = reason_code(verdict)
        original = str(sentence.get("text") or "")
        if self.prompts is None:
            return RewriteAttempt(None, "prompt_unavailable", 0)
        # timeout_s 是這一句改寫的總時間：取提示詞＋語言模型（含 X16 的主用與備援）共用一個截止時間
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout_s
        try:
            prompt = await asyncio.wait_for(
                self.prompts.get_prompt(
                    REWRITE_PROMPT,
                    {
                        "session_id": self.session_id or "",
                        "claim_text": original,
                        "reason_code": code,
                    },
                ),
                timeout=self.timeout_s,
            )
        except Exception:  # 拿不到或逾時就不改寫（CancelledError 照樣往上丟）
            return RewriteAttempt(None, "prompt_unavailable", 0)
        request = {
            "sentence": original,
            "reason_code": code,
            "reason": verdict.detail,
            "facts": facts,
        }
        header = f"{REQUEST_HEADER} {LANG_LINE.get(self.lang, LANG_LINE['en'])}"
        messages = _messages(prompt) + [
            {
                "role": "user",
                "content": header + "\n" + json.dumps(request, ensure_ascii=False),
            }
        ]
        remaining = deadline - loop.time()
        if remaining <= 0:
            return RewriteAttempt(None, "llm_timeout", 0)
        try:
            res = await asyncio.wait_for(
                self.client.achat_json(
                    messages,
                    role=REWRITE_ROLE,
                    schema=REWRITE_SCHEMA,
                    session_id=self.session_id,
                    prompt_ref=REWRITE_PROMPT,
                    lang=self.lang,
                ),
                timeout=remaining,
            )
        except (TimeoutError, asyncio.TimeoutError):  # 3.10 的 wait_for 丟後者
            return RewriteAttempt(None, "llm_timeout", 1)
        except Exception:
            return RewriteAttempt(None, "llm_error", 1)
        text = (getattr(res, "data", None) or {}).get("text")
        if not isinstance(text, str) or not text.strip():
            return RewriteAttempt(None, "llm_error", 1)
        return RewriteAttempt(
            text.strip(),
            None,
            1,
            model=getattr(res, "model", None),
            call_id=getattr(res, "call_id", None),
        )
