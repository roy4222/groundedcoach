"""C2 unobservable_topic：joint 或 text 提到規則檔 unobservable 清單裡的項目 ⇒ unobservable。"""

from __future__ import annotations

import re

from groundedcoach.verifier.checks import CheckContext, CheckResult

ID = "unobservable_topic"
APPLIES_TO = None

# rules.unobservable 代號 → 英中關鍵字。英文用單字邊界比對、不分大小寫；中文用子字串。
# knee_valgus_from_side 故意不給關鍵字：膝內夾交給 C3 用 required_view 判（AC-36）；深蹲正面拍判得到膝內夾。
# 只對某個動作的關鍵字：放在那個動作規則檔的選填欄 unobservable_keywords（代號 → 關鍵字），優先於這張表
# （counting/rules.py 的 load_exercise 讀進 ExerciseRules.unobservable_keywords）。
# 例：弓箭步只側拍，膝內夾一定看不到，關鍵字放在 exercises/lunge/rules.json（ROY-785 PR5a）。
UNOBSERVABLE_KEYWORDS: dict[str, list[str]] = {
    "wrist_flexion": ["wrist", "wrists", "手腕"],
    "grip_type": ["grip", "握法", "握距"],
    "scapular_elevation_detail": [
        "scapula",
        "scapular",
        "shoulder blade",
        "shoulder blades",
        "肩胛",
    ],
    "load_kg": ["load", "kg", "重量", "負重", "公斤"],
    "spine_flexion": ["spine", "spinal", "脊椎", "脊柱"],
    "lower_back_rounding": ["lower back", "lumbar", "spine", "下背", "腰"],
    "heel_lift": ["heel", "heels", "腳跟"],
    "toe_alignment": ["toe", "toes", "腳尖", "腳趾"],
    "knee_valgus_from_side": [],
    # 只影響 unobservable 有這兩個代號的動作（扶牆挺身；划船、弓箭步）：彎舉的 elbow_flare 是判得到的規則，不受影響
    "elbow_flare_from_side": [
        "flare",
        "flares",
        "flared",
        "flaring",
        "elbows out",
        "外張",
        "外開",
        "外飄",
    ],
    "torso_rotation": [
        "rotate",
        "rotates",
        "rotating",
        "rotation",
        "twist",
        "twists",
        "twisting",
        "旋轉",
        "扭轉",
        "轉身",
        "扭身",
    ],
}


def _keywords(code: str, rules) -> list[str]:
    from_rules = getattr(rules, "unobservable_keywords", None) or {}
    if code in from_rules:
        return list(from_rules[code])
    if code in UNOBSERVABLE_KEYWORDS:
        return UNOBSERVABLE_KEYWORDS[code]
    return [code.replace("_", " ")]


def _hits(text: str, kw: str) -> bool:
    if kw.isascii():
        return re.search(rf"\b{re.escape(kw)}\b", text, re.IGNORECASE) is not None
    return kw in text


def run(claim: dict, ctx: CheckContext) -> CheckResult | None:
    joint = str(claim.get("joint") or "").replace("_", " ")
    text = str(claim.get("text") or "")
    for where, s in (("joint", joint), ("text", text)):
        if not s:
            continue
        for code in ctx.rules.unobservable:
            for kw in _keywords(code, ctx.rules):
                if _hits(s, kw):
                    return "unobservable", f"{where} mentions {kw!r} ({code} is unobservable)"
    return None
