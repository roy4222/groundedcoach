"""「無法判斷」的固定句（D6b3）：改寫一次還不過的句子，換成這裡的句子（照報告的 lang：en、zh）。

一個原因代碼一句，靠 reason_code 選（原因代碼見 verifier/outcome.py 的 REASON_CODES）。
固定句不帶數字、不下結論，只說「這點我判斷不了」和為什麼；{topic} 是規則代號或關節（英文：底線換空白；
中文：TOPIC_NAMES_ZH 的名字加「」，表上沒有就寫「這一項」，不放英文），{view} 是這一組的視角。
新增原因代碼時，兩種語言各加一句（tests/verifier/test_rewrite.py、tests/agents/test_report_1213.py 會檢查）。
"""

from __future__ import annotations

import re
from typing import Any

from groundedcoach.verifier.arbitration import reason_codes

# D6b4（交叉查核，C8）的原因代碼：直接讀裁定表，C8 加代碼時 tests/verifier/test_rewrite.py 會提醒補句
CROSS_CHECK_CODES = tuple(reason_codes())

TEMPLATES: dict[str, str] = {
    "count_contradicted": "I couldn't confirm the rep count for this set from the video.",
    "unobservable_topic_unobservable": "I can't judge {topic} from this video.",
    "view_unobservable": "I can't judge {topic} from a {view} view.",
    "rule_exists_unsupported": "I can't judge {topic}: it is not one of this exercise's rules.",
    "evidence_contradicted": "I can't judge {topic}: the measured values don't back it up.",
    "evidence_unsupported": "I can't judge {topic}: there isn't enough evidence in the video.",
    "praise_contradicted": "I can't call this set perfect: some reps were flagged or not counted.",
    "reject_reason_as_rule": (
        "I can't judge {topic}: it is why a rep was not counted, not a form rule."
    ),
    "evidence_below_threshold": (
        "I can't judge {topic}: the measured values did not cross the rule's threshold."
    ),
    "evidence_crosses_threshold": (
        "I can't count {topic} as done well: the measured values crossed the rule's threshold."
    ),
    "rule_model_disagree": "I can't judge {topic}: the rule and the decision model disagree.",
    "model_uncertain": "I can't judge {topic}: the decision model was not sure.",
    "model_cannot_see": "I can't judge {topic}: the decision model could not see it in the frames.",
    "rule_cannot_see": "I can't judge {topic}: the rule could not measure it on this rep.",
    "claim_against_sources": "I can't say that about {topic}: the measurements point the other way.",
}
DEFAULT_TEMPLATE = "I can't judge {topic} from this video."

TEMPLATES_ZH: dict[str, str] = {
    "count_contradicted": "這組的次數沒辦法從影片確認。",
    "unobservable_topic_unobservable": "{topic}從這支影片判斷不了。",
    "view_unobservable": "{topic}從{view}判斷不了。",
    "rule_exists_unsupported": "{topic}判斷不了：它不是這個動作的規則。",
    "evidence_contradicted": "{topic}判斷不了：量到的數值不支持這句話。",
    "evidence_unsupported": "{topic}判斷不了：影片裡的證據不夠。",
    "praise_contradicted": "這組不能整組稱讚：有幾下被標出問題，或沒有算進去。",
    "reject_reason_as_rule": "{topic}判斷不了：那是某一下沒算進去的原因，不是動作規則。",
    "evidence_below_threshold": "{topic}判斷不了：量到的數值沒有超過規則的門檻。",
    "evidence_crosses_threshold": "{topic}不能算做得好：量到的數值超過了規則的門檻。",
    "rule_model_disagree": "{topic}判斷不了：規則和決策模型的結果不一致。",
    "model_uncertain": "{topic}判斷不了：決策模型沒有把握。",
    "model_cannot_see": "{topic}判斷不了：決策模型在畫面裡看不到。",
    "rule_cannot_see": "{topic}判斷不了：規則在這一下量不到。",
    "claim_against_sources": "{topic}不能這樣說：量測結果指向相反的方向。",
}
DEFAULT_TEMPLATE_ZH = "{topic}從這支影片判斷不了。"

VIEW_LABELS = {"side": "side", "front": "front", "back": "back", "34": "three-quarter"}
VIEW_LABELS_ZH = {"side": "側面", "front": "正面", "back": "背面", "34": "斜側面"}

# 中文報告裡怎麼稱呼一個項目：各動作規則檔的規則代號、unobservable、不對到規則的題號，加上關節。
# 動作資料夾加了新代號，tests/agents/test_report_1213.py 會提醒在這裡補名字。
TOPIC_NAMES_ZH: dict[str, str] = {
    # 規則（rules.json 的 form_checks[].id）
    "upper_arm_swing": "上臂晃動",
    "trunk_swing": "身體擺動",
    "elbow_flare": "手肘外飄",
    "eccentric_fast": "下放太快",
    "torso_upright": "上身太直",
    "short_pull": "拉得不夠高",
    "shrug": "聳肩",
    "depth_shallow": "蹲得不夠深",
    "trunk_lean": "上身前傾",
    "hip_rise_first": "臀部先抬",
    "trunk_shin_parallel": "軀幹和小腿平行",
    "knee_valgus": "膝蓋內夾",
    "raise_too_high": "舉過肩",
    "momentum": "晃身體借力",
    "elbow_bend_changes": "手肘彎度改變",
    "no_lockout": "手臂沒推直",
    "uneven_arms": "左右手不一致",
    "lean_back": "上身後仰",
    "drift_forward": "啞鈴往前飄",
    "shallow_bend": "手肘彎得不夠",
    "body_line_break": "身體沒成一直線",
    "lunge_depth": "弓箭步蹲得不夠低",
    "front_knee_forward": "前膝太往前",
    # 骨架點量不到的項目（rules.json 的 unobservable）
    "wrist_flexion": "手腕彎曲",
    "grip_type": "握法",
    "scapular_elevation_detail": "肩胛上提的細節",
    "load_kg": "負重",
    "spine_flexion": "脊椎彎曲",
    "lower_back_rounding": "下背拱起",
    "torso_rotation": "軀幹旋轉",
    "heel_lift": "腳跟離地",
    "toe_alignment": "腳尖方向",
    "knee_valgus_from_side": "從側面看膝蓋內夾",
    "dumbbell_rotation": "啞鈴轉動",
    "elbow_flare_from_side": "從側面看手肘外張",
    # 決策模型不對到規則的題（questions.json）
    "whole_body_in_frame": "全身入鏡",
    "arm_visible": "手臂看得到",
    "top_range": "舉到頂",
    "row_side_visible": "側面看得到划船動作",
    "lower_body_visible": "下半身看得到",
    "raise_visible": "側平舉看得到",
    "press_visible": "肩推看得到",
    # 關節（句子的 joint）
    "shoulder": "肩膀",
    "elbow": "手肘",
    "wrist": "手腕",
    "hip": "髖部",
    "knee": "膝蓋",
    "ankle": "腳踝",
}
UNNAMED_TOPIC_ZH = "這一項"

# 「做得好」說「通過哪一項檢查」用的中性名稱（ROY-759 審查第 1 輪 P1-1）：TOPIC_NAMES_ZH 是用缺點命名的
# （蹲得不夠深、上身太直），放進「通過「X」」會自相矛盾，所以另一張表；cannot_judge 照用上面那張。
CHECK_NAMES: dict[str, dict[str, str]] = {
    "upper_arm_swing": {"en": "upper arm stability", "zh": "上臂穩定"},
    "trunk_swing": {"en": "body stability", "zh": "身體穩定"},
    "elbow_flare": {"en": "elbow position", "zh": "手肘位置"},
    "eccentric_fast": {"en": "lowering speed", "zh": "下放速度"},
    "torso_upright": {"en": "torso angle", "zh": "上身角度"},
    "short_pull": {"en": "pull height", "zh": "拉的高度"},
    "shrug": {"en": "shoulder position", "zh": "肩膀位置"},
    "depth_shallow": {"en": "squat depth", "zh": "深蹲深度"},
    "trunk_lean": {"en": "torso angle", "zh": "上身角度"},
    "hip_rise_first": {"en": "hip and chest timing", "zh": "起身順序"},
    "trunk_shin_parallel": {"en": "torso and shin angle", "zh": "軀幹和小腿角度"},
    "knee_valgus": {"en": "knee alignment", "zh": "膝蓋方向"},
    "raise_too_high": {"en": "raise height", "zh": "舉的高度"},
    "momentum": {"en": "body control", "zh": "身體控制"},
    "elbow_bend_changes": {"en": "elbow bend", "zh": "手肘彎度"},
    "no_lockout": {"en": "lockout at the top", "zh": "推到頂"},
    "uneven_arms": {"en": "left-right balance", "zh": "左右平衡"},
    "lean_back": {"en": "torso posture", "zh": "上身姿勢"},
    "drift_forward": {"en": "dumbbell position", "zh": "啞鈴位置"},
    "shallow_bend": {"en": "push-up depth", "zh": "下壓深度"},
    "body_line_break": {"en": "body line", "zh": "身體直線"},
    "lunge_depth": {"en": "lunge depth", "zh": "弓箭步深度"},
    "front_knee_forward": {"en": "front knee position", "zh": "前膝位置"},
}


def check_name(rule_id: str, lang: str) -> str | None:
    """「做得好」裡那項檢查的中性名稱；表上沒有回 None（呼叫端改說「這項檢查」，不點名）。"""
    return (CHECK_NAMES.get(rule_id) or {}).get(lang)


# 中文句子裡不該出現的英文字（2 個字母以上；2D 這種數字加單一字母不算）
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")


def latin_words(text: str) -> list[str]:
    """句子裡的英文字。中文報告的句子（Coach、改寫）有任何一個就不收。"""
    return _LATIN_WORD.findall(text)


def topic_name(topic: str, lang: str) -> str | None:
    """報告語言裡的項目名稱；中文表上沒有回 None（呼叫端改用不點名的說法，不放英文）。"""
    if lang == "zh":
        return TOPIC_NAMES_ZH.get(topic)
    return topic.replace("_", " ")


def topic_id(sentence: dict[str, Any], reason_code: str) -> str:
    """cannot_judge 的 topic：規則代號，沒有就關節，再沒有就原因代碼。"""
    for key in ("rule_id", "joint"):
        value = sentence.get(key)
        if isinstance(value, str) and value:
            return value
    return reason_code


def template_for(reason_code: str, *, topic: str, view: str | None = None, lang: str = "en") -> str:
    """依原因代碼選固定句。沒列到的代碼用 DEFAULT_TEMPLATE（仍然不帶數字）。"""
    if lang == "zh":
        name = topic_name(topic, "zh")
        label = f"「{name}」" if name else UNNAMED_TOPIC_ZH
        view_label = VIEW_LABELS_ZH.get(str(view), "這個視角")
        return TEMPLATES_ZH.get(reason_code, DEFAULT_TEMPLATE_ZH).format(
            topic=label, view=view_label
        )
    label = topic.replace("_", " ")
    view_label = VIEW_LABELS.get(str(view), "this") if view else "this"
    return TEMPLATES.get(reason_code, DEFAULT_TEMPLATE).format(topic=label, view=view_label)
