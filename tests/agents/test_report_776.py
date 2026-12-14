"""ROY-776：彎舉的報告要留得住該講的建議；更正句不能被當成鼓勵。

(a) 查核只擋引用「不能講的檢查」的句子（擋句的單位是句子引用的檢查，和 ROY-759 的 cited_checks 同一套）。
    某一項是 rule_model_disagree、model_uncertain、view_unobservable 時：
    - 引用它的句子被擋（undecidable），其他能講的建議留下（verified 或 rewritten）；
    - 同一條規則有的下能講、有的下不能講：句子只引用能講的那幾下；
    - 不能講的規則不佔「要改的」名額，也不當下一組的重點。
    12/13 側面片（tests/fixtures/coach/side_curl_1213.json）：身體擺動第 4、9 下規則觸發、決策模型說沒有
    （rule_model_disagree），以前要改的與下一組都被拿掉，報告只剩概況和次數句。
(b) emily 正面片（tests/fixtures/coach/front_curl_emily.json）：「做得好」與「下一組」是鼓勵句，
    語言模型照提示詞（certainty＝suggestion 時寫「可以試著…」）寫成更正句也照收，更正句就被當成鼓勵。

報告走真的 50 Coach → 60 Verify → 62 逐下檢查三站（test_report_1213.run_report）。
"""

from __future__ import annotations

import copy
import re

import pytest

from groundedcoach.agents.claims import build_candidates
from groundedcoach.agents.coach import check_text, correction_cue, llm_payload
from tests.agents.coach_data import FIX, RULES, load
from tests.agents.test_report_1213 import cited_cannot_say, fx, judge_by_rep, run_report
from tests.api.conftest import needs_zod, zod_errors

EMILY = FIX / "front_curl_emily.json"
KEPT = ("verified", "rewritten")
# 「有」的機率 0.9（裁定表：large 算有）、0.5（落在 0.3 和 0.7 之間＝沒把握）
LARGE = {"none": 0.05, "slight": 0.03, "large": 0.9, "cannot_tell": 0.02}
UNSURE = {"none": 0.3, "slight": 0.15, "large": 0.5, "cannot_tell": 0.05}
# 更正句的說法（測試自己的清單，不拿程式的）
_CORRECTION = re.compile(r"可以試著|試著|不要|避免|\btry\b|\bdon't\b|\bavoid\b", re.IGNORECASE)


def section_claim(report: dict, section: str) -> dict | None:
    ref = report["sections"][section]
    sid = ref["sentence_id"] if isinstance(ref, dict) else ref
    return next((c for c in report["claims"] if c["id"] == sid), None)


def kept_fixes(report: dict) -> list[dict]:
    return [
        c for c in report["claims"] if c["section"] == "to_fix" and c["verifier"]["status"] in KEPT
    ]


def blocked(report: dict) -> list[dict]:
    """查核擋下的句子（Coach 丟掉的 x 句不算）。"""
    return [c for c in report["removed"] if c["verifier"]["check"] != "coach_ids"]


def rows(report: dict) -> dict[str, dict]:
    return {c["check_id"]: c for r in report["reps"] for c in r["checks"]}


def claims_digest(report: dict) -> list[tuple]:
    return [
        (c["id"], c["section"], c["type"], c["verifier"]["status"], c["check_ids"], c["text"])
        for c in report["claims"] + report["removed"]
    ]


def _torso(f: dict, rep: int, probs: dict) -> dict:
    """第 rep 下決策模型的身體擺動題換成 probs（選機率最高的選項）。"""
    f = copy.deepcopy(f)
    choice = max(probs, key=probs.__getitem__)
    for r in f["judge_results"][str(rep)]:
        if r["question_id"] == "torso_swing":
            r.update(choice=choice, probabilities=dict(probs), confidence=probs[choice])
            r["verdict"] = choice
    return f


def _front_session(f: dict) -> dict:
    """同一場改成主要視角是正面：第 4、9 下（斜側面）身體擺動照樣觸發、決策模型沒問這題
    （檢查列能講，但查核 C3 照主要視角擋：view_unobservable）；第 2、6 下（正面）手肘外飄觸發、
    模型也說有（能講）。兩條都是 2 下、medium，照規則檔順序身體擺動排前面。"""
    f = copy.deepcopy(f)
    s = f["session"]
    s["summary"]["dominant_view"] = "front"
    for r in s["reps"]:
        rep = r["rep"]
        if rep in (4, 9):
            continue
        flare = rep in (2, 6)
        r["view"] = "front"
        r["elbow_hip_dx_norm_max"] = 0.4 if flare else 0.2
        r["flags"] = [*(["elbow_flare"] if flare else []), "eccentric_fast"]
        for rc in r["rule_checks"]:
            if rc["rule_id"] in ("upper_arm_swing", "trunk_swing"):
                rc.update(status="unobservable", reason="view_not_supported", value=None)
                rc["triggered_by"] = None
            elif rc["rule_id"] == "elbow_flare":
                rc.update(status="flagged" if flare else "ok", reason=None, value=r[rc["feature"]])
                rc["triggered_by"] = "primary" if flare else None
    for key, results in f["judge_results"].items():
        rep = int(key)
        if rep in (4, 9):
            results[:] = [r for r in results if r["question_id"] != "torso_swing"]
            continue
        for r in results:
            if r["question_id"] == "elbow_flare":
                probs = LARGE if rep in (2, 6) else {**LARGE, "none": 0.9, "large": 0.05}
                choice = max(probs, key=probs.__getitem__)
                r.update(choice=choice, probabilities=dict(probs), judgeable=True)
                r.update(confidence=probs[choice], verdict=choice)
    return f


def _one_slot(f: dict) -> dict:
    """同一場，policy 改成只報 1 個、報到 low：下放太快（low、能講）和身體擺動（medium、不能講）搶 1 個名額。"""
    f = copy.deepcopy(f)
    f["policy"] = {**f["policy"], "level": "intermediate", "max_to_fix": 1}
    f["policy"]["report_min_severity"] = "low"
    return f


# ---- (a) 1. 整條規則都不能講：只擋引用它的句子，下一組換成能講的那條 ------------------------


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_1213_disagree_blocks_only_trunk_swing_and_keeps_the_next_set(tmp_path, monkeypatch, lang):
    report = run_report(tmp_path, monkeypatch, fx(), lang, None)
    print("claims", claims_digest(report))
    out = blocked(report)
    assert out and {c["rule_id"] for c in out} == {"trunk_swing"}
    assert {c["verifier"]["reason_code"] for c in out} == {"rule_model_disagree"}
    ns = section_claim(report, "next_set")
    assert ns is not None, report["next_set_tip"]
    assert ns["verifier"]["status"] in KEPT
    assert ns["rule_id"] == report["sections"]["next_set"]["focus_rule_id"] == "eccentric_fast"
    assert ns["check_ids"] and all(rows(report)[c]["outcome"] == "fix" for c in ns["check_ids"])
    assert cited_cannot_say(report) == []


# ---- (a) 2. 同一條規則有的下能講、有的下不能講：句子只引用能講的那幾下 ---------------------


@pytest.mark.parametrize(
    ("reason", "rep4"), [("rule_model_disagree", None), ("model_uncertain", UNSURE)]
)
def test_trunk_swing_keeps_the_rep_that_can_be_said(tmp_path, monkeypatch, reason, rep4):
    f = _torso(fx(), 9, LARGE)  # 第 9 下模型也說有：一致、能講
    if rep4 is not None:
        f = _torso(f, 4, rep4)
    report = run_report(tmp_path, monkeypatch, f, "zh", None)
    print("claims", claims_digest(report))
    by_id = rows(report)
    assert by_id["r4:trunk_swing"]["cross_check"]["reason_code"] == reason
    assert by_id["r9:trunk_swing"]["outcome"] == "fix"
    fix = [c for c in kept_fixes(report) if c["rule_id"] == "trunk_swing"]
    assert len(fix) == 1, claims_digest(report)
    assert fix[0]["check_ids"] == ["r9:trunk_swing"]
    assert [e["rep"] for e in fix[0]["evidence"]] == [9]
    # 「或」條件觸發的那一列記主條件（合約 CheckRow），句子的 basis.rule 對得上那一列
    r9, basis = by_id["r9:trunk_swing"]["rule"], fix[0]["basis"]["rule"]
    assert (r9["feature"], r9["value"], r9["triggered_by"]) == (
        basis["feature"], basis["value"], basis["triggered_by"]
    ) == ("trunk_swing_deg", 3.365, "or:shoulder_shift_norm")  # fmt: skip
    ns = section_claim(report, "next_set")
    assert ns is not None and ns["verifier"]["status"] in KEPT
    assert ns["rule_id"] == "trunk_swing"
    assert blocked(report) == []
    assert cited_cannot_say(report) == []


# ---- (a) 3. 視角判斷不了（view_unobservable）的規則不佔下一組 ------------------------------


def test_view_unobservable_rule_does_not_take_the_next_set(tmp_path, monkeypatch):
    report = run_report(tmp_path, monkeypatch, _front_session(fx()), "zh", None)
    print("claims", claims_digest(report))
    out = blocked(report)
    assert out and {c["rule_id"] for c in out} == {"trunk_swing"}
    assert {c["verifier"]["reason_code"] for c in out} == {"view_unobservable"}
    assert [c["rule_id"] for c in kept_fixes(report)] == ["elbow_flare"]
    ns = section_claim(report, "next_set")
    assert ns is not None and ns["verifier"]["status"] in KEPT
    assert ns["rule_id"] == "elbow_flare"
    assert cited_cannot_say(report) == []


# ---- (a) 4. 不能講的規則不佔「要改的」名額，也不會被當成名額滿而擠掉 ---------------------------


def test_rule_that_cannot_be_said_does_not_take_the_only_slot(tmp_path, monkeypatch):
    """名額只有 1 個：能講的下放太快拿到名額；不能講的身體擺動照樣交給查核擋，寫進 cannot_judge，
    不會變成 omitted 的 over_quota（前端會把 omitted 畫成「要改的名額滿了」的確定問題）。"""
    report = run_report(tmp_path, monkeypatch, _one_slot(fx()), "zh", None)
    print("claims", claims_digest(report))
    assert [c["rule_id"] for c in kept_fixes(report)] == ["eccentric_fast"]
    assert report["sections"]["to_fix"] == [kept_fixes(report)[0]["id"]]
    assert len(report["sections"]["to_fix"]) <= report["policy"]["max_to_fix"] == 1
    out = blocked(report)
    assert [(c["rule_id"], c["verifier"]["reason_code"]) for c in out] == [
        ("trunk_swing", "rule_model_disagree")
    ]
    assert "trunk_swing" in [c["topic"] for c in report["cannot_judge"]]
    assert "trunk_swing" not in [o["rule_id"] for o in report["omitted"]]
    ns = section_claim(report, "next_set")
    assert ns is not None and ns["rule_id"] == "eccentric_fast"
    assert cited_cannot_say(report) == []


def test_rule_that_cannot_be_said_goes_to_the_verifier_when_slots_are_full():
    """草稿層：名額滿了（能講的佔滿）時，不能講的候選不算名額、照樣放進要改的（排在最後），
    交給查核擋下、寫進 cannot_judge；不能出現在 omitted。"""
    from groundedcoach.agents.coach import _check_outcomes

    f = _one_slot(fx())
    outcomes = _check_outcomes(f["session"], load(RULES), judge_by_rep(f), None)
    assert outcomes is not None
    fixable = {cid for cid, o in outcomes.items() if o == "fix"}
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"],
        lang="zh", fixable=fixable,
    )  # fmt: skip
    assert [(s.rule_id, s.sayable) for s in draft.to_fix] == [
        ("eccentric_fast", True),
        ("trunk_swing", False),
    ]
    assert draft.omitted == []
    assert draft.next_set["focus_rule_id"] == "eccentric_fast"


VARIANTS = {
    "1213": fx,
    "partial_disagree": lambda: _torso(fx(), 9, LARGE),
    "partial_uncertain": lambda: _torso(_torso(fx(), 9, LARGE), 4, UNSURE),
    "front_view": lambda: _front_session(fx()),
    "one_slot": lambda: _one_slot(fx()),
}


@needs_zod
@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_reports_that_keep_advice_pass_the_contract(tmp_path, monkeypatch, name):
    report = run_report(tmp_path, monkeypatch, VARIANTS[name](), "zh", None)
    assert zod_errors("Report", report, tmp_path / "zod") == []


# ---- (b) emily：更正句不會被當成鼓勵 ------------------------------------------------------


def emily() -> dict:
    return load(EMILY)


def test_emily_correction_is_not_kept_as_encouragement(tmp_path, monkeypatch):
    f = emily()
    report = run_report(tmp_path, monkeypatch, f, "zh", f["coach_reply"])
    print("claims", claims_digest(report))
    bad = [
        (c["id"], c["section"], c["type"], c["text"])
        for c in report["claims"]
        if (c["type"] == "encouragement" or c["section"] == "did_well")
        and _CORRECTION.search(c["text"])
    ]
    assert bad == []
    good = section_claim(report, "did_well")
    assert good is not None and good["type"] == "encouragement"
    assert good["text"] == "2 下都通過「手肘位置」這項檢查。"
    assert section_claim(report, "next_set")["text"] == "下一組：維持一樣的動作。"
    rejected = [e["message"] for e in report["errors"] if e["code"] == "text_rejected"]
    assert any(m.startswith(f"{good['id']}: correction_in_encouragement:") for m in rejected)


@needs_zod
def test_emily_report_passes_the_contract(tmp_path, monkeypatch):
    f = emily()
    report = run_report(tmp_path, monkeypatch, f, "zh", f["coach_reply"])
    assert zod_errors("Report", report, tmp_path / "zod") == []


def test_emily_did_well_is_not_sent_to_the_llm_as_a_suggestion():
    """提示詞第 5 條：certainty 是 suggestion 就寫成建議（「try to …」、中文「可以試著…」）。
    「做得好」是鼓勵句，不能帶 suggestion 給語言模型，不然它就照規定寫成更正句。"""
    f = emily()
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], None, lang="zh"
    )
    assert draft.did_well is not None and draft.did_well.certainty == "suggestion"
    item = next(i for i in llm_payload(draft)["sentences"] if i["section"] == "did_well")
    assert item["certainty"] != "suggestion"


def test_to_fix_is_still_sent_with_its_certainty():
    f = fx()
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"], lang="zh"
    )
    items = [i for i in llm_payload(draft)["sentences"] if i["section"] == "to_fix"]
    assert [i["certainty"] for i in items] == [s.certainty for s in draft.to_fix] == ["suggestion"]


def _emily_did_well(lang: str):
    f = emily()
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], None, lang=lang
    )
    assert draft.did_well is not None
    return draft.did_well, draft


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("zh", "2 下都通過「手肘位置」這項檢查。"),
        ("zh", "兩下手肘位置都很穩。"),
        ("zh", "第 3、4 下的手肘位置都通過檢查，維持得不錯。"),
        ("en", "All 2 counted reps passed the elbow position check."),
        ("en", "Keep it up!"),
        # ROY-800：以前用子字串比對會誤擋的鼓勵句（說的是做到了，不是叫人改）
        ("zh", "不要停，繼續保持！"),  # 「不要停」＝繼續保持
        ("zh", "你很注意手肘位置，維持得很好。"),  # 「很注意」＝有做到
        ("zh", "成功避免了身體擺動，很棒。"),  # 「避免了」＝做到了
        ("zh", "手肘位置調整得很到位。"),  # 「調整得」＝做到了
        ("en", "Don't change a thing, great elbow position."),  # 「don't change」＝繼續保持
        ("en", "You avoided swinging, nice."),  # 和中文「避免了」一樣放行
    ],
)
def test_encouragement_without_a_correction_is_kept(lang, text):
    s, draft = _emily_did_well(lang)
    assert check_text(s, text, draft) is None


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        # ROY-800：以前漏擋的更正句（叫人下次怎麼做、再多做一些）
        ("zh", "下次可以把手肘再收一點。"),
        ("zh", "手肘可以再貼近身體。"),
        ("en", "Try keeping your elbows tucked."),
        ("en", "You could keep the elbows a bit tighter."),
        ("en", "Next time, tuck your elbows more."),
    ],
)
def test_correction_written_as_encouragement_is_rejected(lang, text):
    s, draft = _emily_did_well(lang)
    reason = check_text(s, text, draft)
    assert reason is not None and reason.startswith("correction_in_encouragement:"), reason


# ROY-802：ROY-800 審查者用 61 句鼓勵句、30 句更正句測出來判錯的句子，加上這次放行、補擋的邊界。
# 直接測 correction_cue：check_text 還有數字、外文、規則訊息這些檢查，會把「下一組」這類句子另外擋掉。
@pytest.mark.parametrize(
    "text",
    [
        # 「下次／next time」後面接「也、一樣」「keep the same」：叫人照這樣做，不是更正
        "下次也這樣做就對了！",
        "繼續保持，下次一樣穩。",
        "Next time, keep the same form.",
        "Keep it up next time.",
        "下次也要這樣做。",  # 「也要這樣」＝照這樣做
        "下次再接再厲！",
        # 「沒有重點的下一組」那句（claims.py，type encouragement）和它可能被改寫的樣子：休息不是動作更正
        "下一組：維持一樣的動作。先休息 60 秒。",
        "Next set: keep the same form. Rest 60 seconds first.",
        "下次維持一樣的動作，記得先休息 60 秒。",
        "Remember to rest 60 seconds first.",
        "做得好，可以多休息一下再開始下一組。",
        # could see、brace yourself、pull off：不是叫人做動作
        "You could see the control on every rep.",
        "Brace yourself for an even better next set!",
        "Pull off another set like that and you're golden.",
        # keep…more 不跨逗號；keep it up／going／doing 是繼續保持
        "Keep it up, your elbows are much more stable now.",
        "Keep doing what you're doing, more of the same!",
        # should、應該後面接 feel、look、be（很、會、是）：在說應該會怎樣，不是叫人怎麼做
        "這樣的強度對你來說應該很輕鬆。",
        "That's exactly how a curl should look.",
        "This should feel easy now.",
        # don't 後面接 worry、need
        "You don't need to change anything.",
        "Don't worry, this was a strong set.",
        # 「注意力」是名詞
        "注意力很集中，動作很穩。",
        # 比較句：說的是放慢以後、和上一組比的結果
        "放慢之後動作更穩了。",
        "比上一組慢一點，控制更好了。",
        # 新補擋的字在別的詞裡、或是鼓勵的固定說法
        "第 3 下特別穩。",  # 特別
        "兩下分別都通過檢查。",  # 分別
        "別擔心，這組很穩。",
        "別放棄，繼續保持！",
        "只要維持這樣就好。",  # 只要
        "最重要的是動作很穩。",  # 重要
        "不需要改什麼。",  # 需要
        "接下來也要繼續保持！",
        "動作要領掌握得很好。",
        "記得繼續保持！",
        "好得不能再好了。",
        "Never stop improving!",
        "You stopped swinging the weight.",  # 過去式：做到了
        "Great focus on every rep.",  # 名詞 focus 不在句首
        "Control was great on every rep.",  # 名詞 control
        "You lowered the weight slowly.",  # 過去式：做到了
        "You shouldn't worry about this set.",
    ],
)
def test_roy802_encouragement_is_not_a_correction(text):
    assert correction_cue(text) is None


@pytest.mark.parametrize(
    "text",
    [
        # ROY-800 審查者列的漏擋
        "手肘別往外張。",
        "別借力甩上去。",
        "手肘要貼緊身體。",
        "記得把手肘收好。",
        "手肘收緊一點。",
        "手肘不能往前跑。",
        "Remember to keep your elbows in.",
        "Stop swinging the weight.",
        "Focus on keeping still.",
        "Watch your elbows on the way up.",
        "Lower the weight more slowly.",
        "Keep your elbows tucked.",
        "Keep your elbows from drifting forward.",
        "Bring your elbows closer to your body.",
        "You shouldn't swing.",
        # 「下次／next time」後面接叫人改的動詞，照擋
        "下次把手肘收好。",
        "下次要把手肘收好。",
        "下次也要把手肘收好。",
        "Next time keep them in.",
        # 收窄之後還是要擋的
        "Brace your core before each rep.",
        "Pull your elbows in.",
        "Your elbows should be closer to your body.",  # should be＋比較級
        "手肘應該貼緊身體。",
        "放慢之後會更穩。",  # 「會」：還沒發生
        "慢一點比較好。",  # 「比」在後面：不是在跟上一組比
        "手肘一定要貼緊。",
        "Don't swing the weight.",
        "Control the weight on the way down.",
        "Keep the elbows tighter, more like the first rep.",  # keep…tighter 在同一個分句
    ],
)
def test_roy802_correction_is_caught(text):
    assert correction_cue(text) is not None


def test_suggestion_in_to_fix_is_still_kept():
    """要改的句子本來就該是建議：「可以試著…」照收（12/13 語言模型寫的那句）。"""
    f = fx()
    draft = build_candidates(
        f["session"], load(RULES), judge_by_rep(f), f["policy"], f["rest_advice"], lang="zh"
    )
    fix = draft.to_fix[0]
    assert check_text(fix, "第 4、9 下可以試著讓身體不要擺動，只動手肘。", draft) is None
