"""「無法判斷」的固定句（D6b3）：改寫一次還不過的句子，換成這裡的英文句。

一個原因代碼一句，靠 reason_code 選（原因代碼見 verifier/outcome.py 的 REASON_CODES）。
固定句不帶數字、不下結論，只說「這點我判斷不了」和為什麼；{topic} 是規則代號或關節（底線換空白），
{view} 是這一組的視角。新增原因代碼時，在這裡加一句（tests/verifier/test_rewrite.py 會檢查）。
"""

from __future__ import annotations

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

VIEW_LABELS = {"side": "side", "front": "front", "back": "back", "34": "three-quarter"}


def topic_id(sentence: dict[str, Any], reason_code: str) -> str:
    """cannot_judge 的 topic：規則代號，沒有就關節，再沒有就原因代碼。"""
    for key in ("rule_id", "joint"):
        value = sentence.get(key)
        if isinstance(value, str) and value:
            return value
    return reason_code


def template_for(reason_code: str, *, topic: str, view: str | None = None) -> str:
    """依原因代碼選固定句。沒列到的代碼用 DEFAULT_TEMPLATE（仍然不帶數字）。"""
    label = topic.replace("_", " ")
    view_label = VIEW_LABELS.get(str(view), "this") if view else "this"
    return TEMPLATES.get(reason_code, DEFAULT_TEMPLATE).format(topic=label, view=view_label)
