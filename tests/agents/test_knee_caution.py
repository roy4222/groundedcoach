"""ROY-785 PR5b-1：膝蓋舊傷的提醒句不能被查核 C2 擋掉。

有傷病時，相關關節的「要改」句子句尾會接 policy 的提醒句（claims._cautions_for）。改前膝蓋那句是
「膝蓋對準腳尖、不要內夾」／"in line with your toes"：「腳尖」「toes」是看不到的 toe_alignment，
「內夾」是弓箭步看不到的 knee_valgus_from_side。深蹲、高腳杯深蹲、弓箭步的報告裡，接了提醒的那句
整句被 C2 判成 unobservable（沒有改寫時換成「無法判斷」並移到 removed），使用者連提醒一起看不到。

報告走 Coach 挑句子（build_candidates，內建訊息）→ 60 Verifier 的 verify_report（程序內查核，不改寫）；
policy 用真的 policy_table（build_policy），背景是有膝蓋舊傷的中階使用者（中階沒有程度提醒，只測膝蓋這句）。
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import asdict

import pytest

from groundedcoach import contracts
from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.verifier_agent import verify_report
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import list_exercises, load_exercise
from groundedcoach.store.policy import build_policy
from groundedcoach.verifier.checks import CheckContext
from groundedcoach.verifier.checks.c2_unobservable import run as c2
from groundedcoach.verifier.rep_checks import report_rules

BASE = contracts.load_example("contracts/fixtures/session/bicep_curl.json")
KNEE = {"level": "intermediate", "injuries": [{"area": "knee"}]}

# 動作 → 要膝蓋的那條規則、越過門檻的值（每一下都標這條）
KNEE_RULES = {
    "squat": ("depth_shallow", 120.0),
    "goblet_squat": ("depth_shallow", 30.0),
    "lunge": ("lunge_depth", 30.0),
}


def _session(exercise: str, rule_id: str, value: float) -> dict:
    """合約的 session 範例改成這個動作、側拍：計入的每一下這條規則都越過門檻，其他規則都過。"""
    rules = load_exercise(exercise, EXERCISES_DIR)
    s = copy.deepcopy(BASE)
    s.update(exercise=exercise, session_id=f"s_{exercise}", unobservable=list(rules.unobservable))
    s["summary"]["dominant_view"] = "side"
    for row in s["reps"]:
        row.update(exercise=exercise, view="side", flags=[])
        row["rule_checks"] = []
        for fc in rules.form_checks:
            hit = fc["id"] == rule_id
            row["rule_checks"].append(
                {
                    "rule_id": fc["id"],
                    "status": "flagged" if hit else "ok",
                    "reason": None,
                    "feature": fc["feature"],
                    "op": fc["op"],
                    "threshold": fc["value"],
                    "value": value if hit else None,
                    "triggered_by": None,
                }
            )
            if hit:
                row["flags"].append(fc["id"])
                row[fc["feature"]] = value
    return s


def _caution(exercise: str, lang: str) -> str:
    (c,) = build_policy("u", exercise, KNEE, lang=lang)["cautions"]
    return c["text"]


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("exercise", sorted(KNEE_RULES))
def test_knee_caution_survives_the_verifier(exercise, lang):
    rule_id, value = KNEE_RULES[exercise]
    session = _session(exercise, rule_id, value)
    rules = report_rules(load_exercise(exercise, EXERCISES_DIR), session)
    policy = build_policy("u", exercise, KNEE, lang=lang)
    draft = build_candidates(session, asdict(rules), None, policy, None, lang=lang)
    caution = _caution(exercise, lang)
    (fix,) = [s for s in draft.to_fix if s.rule_id == rule_id]
    assert fix.text.endswith(caution)  # 前提：提醒句接在這條「要改」的句尾

    out = asyncio.run(verify_report(draft.to_report(), session, rules, rewriter=None)).report
    kept = [c for c in out["claims"] if c["rule_id"] == rule_id and c["section"] == "to_fix"]
    assert [c["verifier"]["status"] for c in kept] == ["verified"], [
        (c["verifier"], c["text"]) for c in out["claims"] + out["removed"]
    ]
    assert kept[0]["text"].endswith(caution)
    assert out["removed"] == []


@pytest.mark.parametrize("exercise", list_exercises(EXERCISES_DIR))
def test_knee_caution_avoids_every_exercises_unobservable_keywords(exercise):
    """提醒句適用所有動作（exercises "*"）：哪個動作的 C2 都不能擋。"""
    rules = load_exercise(exercise, EXERCISES_DIR)
    for lang in ("zh", "en"):
        text = _caution(exercise, lang)
        claim = {"type": "form", "rule_id": rules.form_checks[0]["id"], "text": text}
        assert c2(claim, CheckContext({}, rules)) is None, (lang, text)
