"""System 1 原文切成句子，補上句子類型與句中的數字（X11b，ROY-686）。

只用固定規則，不用語言模型，同一段文字切幾次都一樣（句子、編號、類型、數字都相同）：

1. 先照換行切。每行去掉 Markdown 標題（#）、引用（>）、清單符號（-、*、+、•、1.、1)、1、），
   再去掉粗體／斜體／程式碼記號（* 和 _ 連在字的頭尾才算，例 **好**、*好*、__好__；`）。
   字中間的 _（snake_case）、算式的 *（3 * 4、2*3）不動。
2. 一行再照句號切：英文 . ! ? 後面接空白才切（小數點 7.2、縮寫 e.g.、(e.g. 不切）；
   中文 。！？ 一律切；英文 ! ? 後面直接接中文也切。分號不切。
3. 丟掉沒有字母、數字、中文的片段（例：---）；丟掉標題（Markdown 標題行，或以冒號結尾、
   不超過 6 個英文字或 12 個中文字的片段，例「Form:」）。
4. 其餘每段是一句，依出現順序編號 s1、s2…
5. 類型照 TYPE_RULES 的順序找關鍵字，第一個中的就是：稱讚字（encouragement，和 C6 同一張表）→
   count → safety → tempo → form → encouragement；都沒中是 other（查核不要求證據，只跑看不到的項目）。
6. 數字：句中所有阿拉伯數字（含小數；負號只認前面不是字母數字的 -），照出現順序。
   中文緊接的數字也算（你做了6下 → 6）；3x10 → 3、10；3-5 → 3、5。

類型規則會直接影響攔截率（查核項依類型決定要不要證據），所以結果頁要把 `describe_rules()` 印出來。
"""

from __future__ import annotations

import re
from typing import Any

from groundedcoach.verifier.checks.c6_praise import PRAISE_WORDS

_CJK = r"㐀-鿿豈-﫿"
_HEADING_LINE = re.compile(r"^\s*#{1,6}\s+")
_QUOTE = re.compile(r"^\s*>+\s*")
_LIST_MARK = re.compile(r"^\s*(?:[-*+•·●▪]\s+|\d{1,3}[.)]\s+|\d{1,3}、\s*|[(（]\d{1,3}[)）]\s*)")
# * 和 _：前面不是英數字、後面接字（開頭）；或前面是字、後面不是英數字（結尾）。
_EMPHASIS = re.compile(r"(?<![A-Za-z0-9])[*_]+(?=\S)|(?<=\S)[*_]+(?![A-Za-z0-9])|`")
# 英文句尾：. ! ? （可帶引號或括號）後面接空白；或 ! ? 後面直接接中文。中文句尾一律切。
_EN_END = re.compile(rf"[.!?]+[\"'”’)\]]*(?=\s)|[!?]+(?=[{_CJK}])")
_ZH_END = re.compile(r"[。！？]+[」』”’）)]*")
_ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "approx.", "etc.", "mr.", "ms.", "dr.")
_ABBREV_END = re.compile(
    r"(?<![A-Za-z])(?:" + "|".join(re.escape(a[:-1]) for a in _ABBREVIATIONS) + r")\.$",
    re.IGNORECASE,
)
_HAS_CONTENT = re.compile(rf"[A-Za-z0-9{_CJK}]")
# 前面不是數字或小數點（中文、x、- 後面的數字都算）；負號前面要不是英數字（3-5 不是 -5）。
_NUMBER = re.compile(r"(?<![0-9.])(?:(?<![A-Za-z0-9])-)?\d+(?:\.\d+)?")
HEADING_MAX_WORDS = 6
HEADING_MAX_CJK = 12

_EN_NUM_WORDS = (
    "one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
    "fifteen|sixteen|seventeen|eighteen|nineteen|twenty"
)

# (類型, 關鍵字)。英文是不分大小寫的 regex（前後是字邊界）；中文是子字串（re.escape 過）。
TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 稱讚字最先：「6 下都很完美」這種句子要交給 C6 對旗標（期中 F6）；次數 System 1 是照抄 reps_counted
    ("encouragement", tuple(re.escape(w) for w in PRAISE_WORDS)),
    (
        "count",
        (
            r"\d+\s*(?:reps?|repetitions?|times)",
            rf"(?:{_EN_NUM_WORDS})\s+(?:reps?|repetitions?)",
            r"rep count",
            r"\d+\s*(?:下|次)",
            r"[一二兩三四五六七八九十]+\s*(?:下|次)",
        ),
    ),
    (
        "safety",
        (
            r"injur(?:y|ies|e|ed|ing)",
            r"pain(?:ful)?",
            r"hurt(?:s|ing)?",
            r"safe(?:ly|ty)?",
            r"strain(?:s|ed)?",
            r"warm[- ]?up",
            r"doctor",
            r"physician",
            r"consult",
            "受傷",
            "疼痛",
            "痛",
            "安全",
            "拉傷",
            "熱身",
            "醫生",
            "醫師",
        ),
    ),
    (
        "tempo",
        (
            r"tempo",
            r"slow(?:ly|er)?",
            r"fast(?:er)?",
            r"quick(?:ly|er)?",
            r"speed",
            r"pace",
            r"rush(?:ed|ing)?",
            r"seconds?",
            r"pause[sd]?",
            r"eccentric",
            "速度",
            "節奏",
            "太快",
            "太慢",
            "慢慢",
            "放慢",
            "加快",
            "秒",
            "停頓",
            "離心",
        ),
    ),
    (
        "form",
        (
            r"elbows?",
            r"knees?",
            r"hips?",
            r"shoulders?",
            r"wrists?",
            r"torso",
            r"trunk",
            r"spin(?:e|al)",
            r"core",
            r"chest",
            r"arms?",
            r"(?:lower|upper|your)\s+back",
            r"back\s+(?:straight|flat|neutral)",
            r"posture",
            r"form",
            r"range of motion",
            r"swing(?:s|ing)?",
            r"sway(?:s|ing)?",
            r"lean(?:s|ing)?",
            r"straight",
            r"angles?",
            r"degrees?",
            r"depth",
            r"squeeze",
            r"extend(?:ed)?",
            r"extension",
            r"lock(?:ed|ing)?",
            r"brace",
            r"grip",
            r"heels?",
            r"toes?",
            r"feet|foot",
            r"neck",
            r"momentum",
            r"flar(?:e|es|ed|ing)",
            r"tuck(?:ed)?",
            "手肘",
            "膝",
            "背",
            "脊",
            "軀幹",
            "肩",
            "髖",
            "手腕",
            "姿勢",
            "幅度",
            "擺動",
            "晃",
            "角度",
            "度",
            "深度",
            "核心",
            "握",
            "腳跟",
            "腳尖",
            "胸",
            "手臂",
            "上臂",
            "身體",
            "夾緊",
        ),
    ),
    (
        "encouragement",
        (
            r"great",
            r"good job",
            r"well done",
            r"nice",
            r"keep (?:it )?up",
            r"awesome",
            r"fantastic",
            r"proud",
            r"impressive",
            r"amazing",
            r"solid",
            r"congrat\w*",
            "很好",
            "做得好",
            "棒",
            "加油",
            "不錯",
            "繼續保持",
            "厲害",
        ),
    ),
)
OTHER = "other"


def _compile(pattern: str) -> re.Pattern[str]:
    if pattern.isascii():
        return re.compile(rf"(?<![A-Za-z])(?:{pattern})(?![A-Za-z])", re.IGNORECASE)
    return re.compile(pattern)


_TYPE_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (t, tuple(_compile(p) for p in pats)) for t, pats in TYPE_RULES
)


def _clean_line(line: str) -> tuple[str, bool]:
    """回 (去掉記號的那一行, 是不是 Markdown 標題行)。"""
    heading = _HEADING_LINE.match(line) is not None
    line = _HEADING_LINE.sub("", line)
    line = _QUOTE.sub("", line)
    line = _LIST_MARK.sub("", line)
    line = _EMPHASIS.sub("", line)
    return line.strip(), heading


def _ends_with_abbreviation(piece: str) -> bool:
    return _ABBREV_END.search(piece) is not None


def _split_line(line: str) -> list[str]:
    cuts: list[int] = []
    for m in _ZH_END.finditer(line):
        cuts.append(m.end())
    for m in _EN_END.finditer(line):
        if not _ends_with_abbreviation(line[: m.end()].rstrip()):
            cuts.append(m.end())
    pieces, start = [], 0
    for cut in sorted(set(cuts)):
        pieces.append(line[start:cut])
        start = cut
    pieces.append(line[start:])
    return [p.strip() for p in pieces if p.strip()]


def _is_heading(piece: str) -> bool:
    if not piece.endswith((":", "：")):
        return False
    n_words = len(re.findall(r"[A-Za-z0-9]+", piece))
    n_cjk = len(re.findall(rf"[{_CJK}]", piece))
    return n_words <= HEADING_MAX_WORDS and n_cjk <= HEADING_MAX_CJK


def sentence_type(text: str) -> tuple[str, str | None]:
    """回 (類型, 中的關鍵字)；都沒中是 ("other", None)。"""
    for ctype, patterns in _TYPE_PATTERNS:
        for p in patterns:
            m = p.search(text)
            if m:
                return ctype, m.group(0)
    return OTHER, None


def numbers(text: str) -> list[int | float]:
    out: list[int | float] = []
    for m in _NUMBER.finditer(text):
        s = m.group(0)
        out.append(float(s) if "." in s else int(s))
    return out


def split(text: str) -> list[dict[str, Any]]:
    """System 1 原文 → 句子清單：{id, index, text, type, type_by, numbers}。"""
    sentences: list[dict[str, Any]] = []
    for raw_line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line, heading_line = _clean_line(raw_line)
        if not line or heading_line:
            continue
        for piece in _split_line(line):
            if not _HAS_CONTENT.search(piece) or _is_heading(piece):
                continue
            ctype, hit = sentence_type(piece)
            n = len(sentences) + 1
            sentences.append(
                {
                    "id": f"s{n}",
                    "index": n,
                    "text": piece,
                    "type": ctype,
                    "type_by": hit,
                    "numbers": numbers(piece),
                }
            )
    return sentences


def to_claim(sentence: dict[str, Any]) -> dict[str, Any]:
    """切出來的句子 → 查核用的 claim（期中 7 鍵）。System 1 不帶證據、規則代號、關節、視角。"""
    return {
        "id": sentence["id"],
        "text": sentence["text"],
        "type": sentence["type"],
        "evidence": [],
        "rule_id": None,
        "joint": None,
        "required_view": None,
    }


def describe_rules() -> str:
    """切句與類型規則（Markdown），結果頁照印。"""
    lines = [
        "Sentence split (fixed rules, no language model):",
        "",
        "1. Split on line breaks. Drop Markdown headings (`#`), quotes (`>`), list markers "
        "(`-`, `*`, `+`, `•`, `1.`, `1)`, `1、`) and emphasis (`*`/`_` at the start or end of a "
        "word, e.g. `**good**`, `*good*`; backticks). `_` inside a word and `*` in `3 * 4` stay.",
        "2. Split each line after `.`, `!`, `?` followed by a space (not decimals like 7.2, "
        f"not {', '.join(_ABBREVIATIONS)}), after `。！？`, and after `!`/`?` followed by Chinese. "
        "Semicolons do not split.",
        "3. Drop pieces with no letter, digit or Chinese character, and headings "
        f"(ending with a colon, at most {HEADING_MAX_WORDS} English words or {HEADING_MAX_CJK} "
        "Chinese characters).",
        "4. Number the rest s1, s2, … in order. Numbers = every Arabic number in the sentence, "
        "also right after Chinese (`做了6下` → 6); `3x10` → 3, 10; `3-5` → 3, 5.",
        "",
        "Sentence type = the first rule below whose keyword matches (English: case-insensitive, "
        "whole word; Chinese: substring). No match = `other` (the verifier asks no evidence, "
        "only the unobservable-topic check runs). System 1 sentences carry no rule_id, "
        "evidence, joint or required view.",
        "",
        "| Order | Type | Keywords |",
        "|---:|---|---|",
    ]
    for i, (ctype, pats) in enumerate(TYPE_RULES, 1):
        shown = ", ".join(f"`{p}`" for p in pats).replace("|", "\\|")
        lines.append(f"| {i} | {ctype} | {shown} |")
    return "\n".join(lines)
