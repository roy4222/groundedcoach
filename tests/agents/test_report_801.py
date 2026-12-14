"""ROY-801：判斷不了的規則不管嚴重度，都進「判斷不了」（cannot_judge），不會被記成小提醒（omitted）。

ROY-776 讓不能講的要改候選不算名額、一律交給查核擋（擋下的進 removed 與 cannot_judge）。但名額迴圈先看
嚴重度：嚴重度不到 policy 門檻（新手 medium）的不能講候選，先被記成 omitted 的 below_min_severity，
前端把 omitted 畫成「小提醒」。結果決策模型說沒有、或根本看不到的問題，報告卻呈現成要注意的小問題。

下一組照舊（審查第 1 輪 P1）：嚴重度不到門檻的規則就算能講，也只記 below_min_severity、下一組是
「維持一樣的動作」。所以嚴重度不到的不能講候選放進要改的，只是為了交給查核擋，不當下一組的重點：
不會讓下一組改講一條被擠掉的建議，也不會讓查核把「維持一樣的動作」換成「判斷不了」的固定句。

12/13 側面片（tests/fixtures/coach/side_curl_1213.json）：身體擺動第 4、9 下規則觸發、決策模型說沒有
（rule_model_disagree，不能講）。規則檔的身體擺動沒寫 severity（表單規則預設 medium）；這裡在規則複本上
改成 low（不改 repo 的 rules.json），policy 是夾具的新手（report_min_severity＝medium、最多 2 個）。
能講的低嚴重度規則（下放太快，節奏規則預設 low）照舊記 below_min_severity。

報告走真的 50 Coach → 60 Verify → 62 逐下檢查三站（test_report_1213.run_report）。
"""

from __future__ import annotations

import copy
import json
import re

import pytest

from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.coach import _check_outcomes
from tests.agents import test_report_1213 as r1213
from tests.agents.coach_data import RULES, load
from tests.agents.test_report_776 import LARGE, _torso, blocked, claims_digest, kept_fixes
from tests.agents.test_report_1213 import cited_cannot_say, fx, judge_by_rep, run_report
from tests.api.conftest import needs_zod, zod_errors

# 下一組「維持一樣的動作」的固定句（測試自己的寫法，不拿程式的）
KEEP_SAME = {
    "zh": r"下一組：維持一樣的動作。先休息 \d+ 秒。",
    "en": r"Next set: keep the same form\. Rest \d+ seconds first\.",
}


def low_trunk_rules() -> dict:
    """規則檔的複本：身體擺動的 severity 改成 low。"""
    rules = load(RULES)
    fc = next(fc for fc in rules["form_checks"] if fc["id"] == "trunk_swing")
    fc["severity"] = "low"
    return rules


def only_trunk(f: dict) -> dict:
    """同一場，下放太快每下都沒觸發（下放 1.2 秒，門檻 < 0.8）：要改的候選只剩身體擺動。"""
    f = copy.deepcopy(f)
    for r in f["session"]["reps"]:
        r["flags"] = [x for x in r.get("flags") or [] if x != "eccentric_fast"]
        if "eccentric_sec" in r:
            r["eccentric_sec"] = 1.2
        for rc in r.get("rule_checks") or []:
            if rc["rule_id"] == "eccentric_fast":
                rc.update(status="ok", value=1.2, triggered_by=None)
    return f


@pytest.fixture
def low_trunk(tmp_path, monkeypatch) -> None:
    """run_report 讀的規則檔（standards resource 與 ctx.data["rules"]）換成 low_trunk_rules 的複本。"""
    path = tmp_path / "rules_low_trunk.json"
    path.write_text(json.dumps(low_trunk_rules(), ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(r1213, "RULES", path)


def draft_for(f: dict):
    rules = low_trunk_rules()
    outcomes = _check_outcomes(f["session"], rules, judge_by_rep(f), None)
    assert outcomes is not None
    fixable = {cid for cid, o in outcomes.items() if o == "fix"}
    return build_candidates(
        f["session"], rules, judge_by_rep(f), f["policy"], f["rest_advice"],
        lang="zh", fixable=fixable,
    )  # fmt: skip


def omitted_reasons(omitted: list[dict]) -> list[tuple[str, str]]:
    return [(o["rule_id"], o["reason"]) for o in omitted]


def assert_keeps_the_next_set(report: dict, lang: str) -> None:
    ns = report["sections"]["next_set"]
    assert ns["sentence_id"] is not None, report["next_set_tip"]
    assert ns["focus_rule_id"] is None
    assert re.fullmatch(KEEP_SAME[lang], report["next_set_tip"]), report["next_set_tip"]


# ---- 1. 不能講的低嚴重度規則：進 removed 與 cannot_judge，不寫 omitted -----------------------


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_low_severity_rule_that_cannot_be_said_goes_to_cannot_judge(
    tmp_path, monkeypatch, low_trunk, lang
):
    f = fx()
    assert f["policy"]["level"] == "beginner" and f["policy"]["report_min_severity"] == "medium"
    report = run_report(tmp_path, monkeypatch, f, lang, None)
    print("claims", claims_digest(report))
    print("omitted", report["omitted"])
    print("cannot_judge", report["cannot_judge"])
    assert "trunk_swing" in [c["topic"] for c in report["cannot_judge"]]
    assert "trunk_swing" not in [o["rule_id"] for o in report["omitted"]]
    assert [(c["rule_id"], c["verifier"]["reason_code"]) for c in blocked(report)] == [
        ("trunk_swing", "rule_model_disagree")
    ]
    # 能講的低嚴重度規則照舊：下放太快記 below_min_severity，也不當下一組的重點
    assert omitted_reasons(report["omitted"]) == [("eccentric_fast", "below_min_severity")]
    assert kept_fixes(report) == [] and report["sections"]["to_fix"] == []
    assert_keeps_the_next_set(report, lang)
    assert cited_cannot_say(report) == []


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_only_low_severity_rule_that_cannot_be_said_keeps_the_next_set(
    tmp_path, monkeypatch, low_trunk, lang
):
    """要改的候選只剩不能講、嚴重度不到的身體擺動：它照樣交給查核擋、寫進 cannot_judge，
    但下一組不引用它（查核不會擋），照舊是「維持一樣的動作」。"""
    report = run_report(tmp_path, monkeypatch, only_trunk(fx()), lang, None)
    print("claims", claims_digest(report))
    print("next_set", report["sections"]["next_set"], report["next_set_tip"])
    assert "trunk_swing" in [c["topic"] for c in report["cannot_judge"]]
    assert report["omitted"] == []
    assert [(c["rule_id"], c["verifier"]["reason_code"]) for c in blocked(report)] == [
        ("trunk_swing", "rule_model_disagree")
    ]
    assert_keeps_the_next_set(report, lang)
    assert cited_cannot_say(report) == []


@needs_zod
@pytest.mark.parametrize("make", [fx, lambda: only_trunk(fx())], ids=["1213", "only_trunk"])
def test_low_severity_rule_that_cannot_be_said_passes_the_contract(
    tmp_path, monkeypatch, low_trunk, make
):
    report = run_report(tmp_path, monkeypatch, make(), "zh", None)
    assert zod_errors("Report", report, tmp_path / "zod") == []


def test_draft_puts_low_severity_rule_that_cannot_be_said_into_to_fix():
    """草稿層：不能講的候選先處理，不管嚴重度一律放進要改的（交給查核擋），不寫 omitted。
    下一組的重點不是它：嚴重度不到的規則就算能講也只記 below_min_severity，下一組是 None
    （維持一樣的動作）；所以也不換成被擠掉、能講的下放太快。"""
    draft = draft_for(fx())
    assert [(s.rule_id, s.sayable) for s in draft.to_fix] == [("trunk_swing", False)]
    assert draft.to_fix[0].rank_reason["severity"] == "low"
    assert omitted_reasons(draft.omitted) == [("eccentric_fast", "below_min_severity")]
    assert draft.next_set["focus_rule_id"] is None


# ---- 2. 能講的照舊：嚴重度不到記 below_min_severity ---------------------------------------


def test_low_severity_rule_that_can_be_said_is_still_below_min_severity():
    """同一場，第 4、9 下決策模型也說有（一致、能講）：低嚴重度的身體擺動照舊記 below_min_severity，
    不放進要改的，下一組是 None。"""
    f = _torso(_torso(fx(), 4, LARGE), 9, LARGE)
    draft = draft_for(f)
    assert draft.to_fix == []
    assert sorted(omitted_reasons(draft.omitted)) == [
        ("eccentric_fast", "below_min_severity"),
        ("trunk_swing", "below_min_severity"),
    ]
    assert all(s.sayable for s in draft.omitted_sentences)
    assert draft.next_set["focus_rule_id"] is None
