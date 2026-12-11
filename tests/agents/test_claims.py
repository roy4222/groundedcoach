"""D6a 步驟 1（ROY-654）：報告四段的事實骨架。純函式，不叫 MCP、不叫語言模型。

session 用合約範例（contracts/fixtures/session/bicep_curl.json），judge 結果用合約範例，
policy、休息建議用 tests/fixtures/coach/（照 C1c 票面欄位）。
"""

from __future__ import annotations

import copy
import json
import re

import pytest

from groundedcoach import contracts
from groundedcoach.agents.claims import (
    PENDING_VERIFIER,
    SCHEMA_VERSION,
    ClaimsError,
    CoachDraft,
    build_candidates,
    main,
    numbers_in,
)
from groundedcoach.counting.rep_table import OPS
from groundedcoach.judge.models import JudgeResult
from groundedcoach.schema.coach import CANNOT_JUDGE_CODES, SENTENCE_FIELDS, SEVERITIES
from groundedcoach.verifier.checks.c4_rule_exists import REJECT_REASONS
from groundedcoach.verifier.checks.c6_praise import PRAISE_WORDS
from tests.agents.coach_data import (
    FIX,
    JUDGE_DIR,
    RULES,
    SESSION,
    contract_session,
    judge_results,
    load,
    policy,
    rest,
)


@pytest.fixture
def rules() -> dict:
    return load(RULES)


@pytest.fixture
def judge() -> list[dict]:
    return judge_results()


def flags_only_session() -> dict:
    """合約範例拿掉 rule_checks：D2d 之前的數據列，只能退回 flags（數字要真的過門檻）。"""
    s = contract_session()
    for row in s["reps"]:
        row.pop("rule_checks")
    return s


def legacy_row(rep: int, **kw) -> dict:
    """D2d 之前的數據列：沒有 rule_checks，只有 flags。"""
    row = {
        "rep": rep, "exercise": "bicep_curl", "side": "right", "t_start": rep * 3.0,
        "t_end": rep * 3.0 + 2.5, "counted": True, "reject_reason": None, "min_elbow": 48.0,
        "max_elbow": 165.0, "shoulder_rise": 0.02, "trunk_swing_deg": 4.0, "body_line_deg": None,
        "min_knee": None, "keypoint_conf": 0.8, "view": "34", "view_confidence": 0.86,
        "visible_joints": ["right_shoulder", "right_elbow", "right_wrist", "right_hip"],
        "flags": [],
    }  # fmt: skip
    row.update(kw)
    return row


def legacy_session(rows: list[dict]) -> dict:
    counted = sum(1 for r in rows if r["counted"])
    return {
        "session_id": "legacy-0001",
        "user_id": "demo-user",
        "exercise": "bicep_curl",
        "summary": {
            "reps_counted": counted,
            "reps_rejected": len(rows) - counted,
            "duration_sec": 20.0,
            "dominant_view": "34",
        },
        "reps": rows,
    }


def all_candidates(d: CoachDraft) -> list:
    return [*d.to_fix, *d.omitted_sentences, *([d.did_well] if d.did_well else [])]


def assert_report_ok(report: dict, draft: CoachDraft) -> None:
    """合約的 JSON Schema（D1c contract_check 同一套）＋ JSON Schema 驗不到的幾條（report.ts superRefine）。"""
    assert contracts.validate("report", report) == []
    ids = [c["id"] for c in report["claims"]]
    assert len(ids) == len(set(ids))
    assert not {r["id"] for r in report["removed"]} & set(ids)
    by_id = {c["id"]: c for c in report["claims"]}
    sec = report["sections"]
    assert by_id[sec["overview"]["sentence_id"]]["section"] == "overview"
    assert all(by_id[i]["section"] == "to_fix" for i in sec["to_fix"])
    assert len(sec["to_fix"]) <= report["policy"]["max_to_fix"]
    if sec["did_well"]:
        assert by_id[sec["did_well"]]["section"] == "did_well"
    assert by_id[sec["next_set"]["sentence_id"]]["section"] == "next_set"
    for c in report["claims"]:
        assert tuple(c) == SENTENCE_FIELDS
        if c["type"] == "form":
            assert c["basis"]["rule"] or c["basis"]["model"]
    # check_ids 對得上 D6b5 會產生的列：計入的每一下 × 規則檔每一條
    counted = {r["rep"] for r in draft_session_reps(draft) if r["counted"]}
    rule_ids = {fc["id"] for fc in load(RULES)["form_checks"]}
    valid = {f"r{n}:{rid}" for n in counted for rid in rule_ids}
    for key in ("claims", "removed", "omitted"):
        for item in report[key]:
            for cid in item["check_ids"]:
                assert re.fullmatch(r"r[1-9]\d*:[a-z0-9_]+", cid)
                assert cid in valid, cid


_SESSIONS: dict[str, dict] = {}


def draft_session_reps(draft: CoachDraft) -> list[dict]:
    return _SESSIONS[draft.session_id]["reps"]


def build(session: dict, *args, **kw) -> CoachDraft:
    _SESSIONS[session["session_id"]] = session
    return build_candidates(session, *args, **kw)


# ---- 1. 四段＋看不到的項目；每個候選都有根據 -------------------------------------------------


def test_contract_sample_has_four_sections_and_every_candidate_is_grounded(rules, judge):
    s = contract_session()
    d = build(s, rules, judge, policy("beginner"), rest())
    assert d.overview_sentence.section == "overview"
    assert d.to_fix and all(c.section == "to_fix" for c in d.to_fix)
    assert d.did_well is not None and d.did_well.section == "did_well"
    assert d.next_set_sentence.section == "next_set"
    assert d.cannot_judge  # 看不到的項目另一欄

    rows = {r["rep"]: r for r in s["reps"]}
    cands = all_candidates(d)
    for c in cands:
        assert c.basis["kind"] in ("rule", "model", "both", "count")
        if c.basis["kind"] != "count":
            assert c.basis["rule"] and c.basis["rule"]["rule_id"] == c.rule_id or c.basis["model"]
        assert c.evidence, c.id  # 次數事實也要有 evidence（審查第 1 輪必修 1）
        for ev in c.evidence:
            assert set(ev) == {"rep", "field", "value"}
            real = rows[ev["rep"]][ev["field"]]  # 證據就是數據列頂層欄位的值（flags 是清單）
            assert ev["value"] in real if isinstance(real, list) else real == ev["value"]
    n_ok, n_all = d.grounded_count()
    assert n_all == len(cands) and n_ok == n_all  # 100%


def test_model_answer_is_attached_next_to_the_rule_not_judged(rules, judge):
    d = build(contract_session(), rules, judge, policy("beginner"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert trunk.basis["kind"] == "both"
    m = trunk.basis["model"]
    assert (m["question_id"], m["choice"], m["probabilities"]["true"]) == (
        "q_trunk_swing",
        "true",
        0.86,
    )
    assert trunk.basis["rule"]["threshold"] == 10
    assert trunk.certainty == "suggestion"  # trunk_swing 的 value_status 是 proposed
    assert trunk.joint == "shoulder"  # 從 required_joints 帶出，不是 None
    assert trunk.check_ids == ["r4:trunk_swing", "r5:trunk_swing", "r6:trunk_swing"]


# ---- judge_results 的格式（審查第 1 輪必修 2）-----------------------------------------------

TORSO = {"none": 0.05, "slight": 0.1, "large": 0.8, "cannot_tell": 0.05}
YES = {"true": 0.9, "false": 0.1}


def real_judge(rep: int, qid: str, choice: str, probs: dict, **extra) -> dict:
    """judge/models.py 的 JudgeResult.to_dict()：題號是題庫原名，沒有 maps_to_rule、provider。"""
    jr = JudgeResult(
        rep=rep, question_id=qid, kind="form", choice=choice, probabilities=probs,
        confidence=max(probs.values()), verdict=choice, judgeable=True, reason=None,
        used_frames=[f"rep{rep}_mid"], latency_ms=1500.0, model="google/gemini-x",
    ).to_dict()  # fmt: skip
    return jr | extra


def unmapped(d: CoachDraft) -> list[dict]:
    return [e for e in d.errors if e["code"] == "judge_unmapped"]


def test_judge_result_that_maps_to_no_rule_is_an_error_not_silence(rules):
    # 40 站直接放 to_dict()：torso_swing 對不到規則（題庫的 maps_to_rule 沒帶過來）
    judge = [real_judge(r, "torso_swing", "large", TORSO) for r in (4, 5)]
    d = build(contract_session(), rules, judge, policy("advanced"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert trunk.basis["kind"] == "rule" and trunk.basis["model"] is None
    (err,) = unmapped(d)  # 同一題好幾下只記一次
    assert "torso_swing" in err["message"] and err["rule_id"] is None


def test_judge_result_with_maps_to_rule_attaches_to_that_rule(rules):
    jr = real_judge(5, "torso_swing", "large", TORSO, maps_to_rule="trunk_swing")
    d = build(contract_session(), rules, [jr], policy("advanced"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert trunk.basis["kind"] == "both"
    m = trunk.basis["model"]
    # provider、question_text 選填：沒帶時寫 unknown／題號；model 用 to_dict() 的 model
    assert (m["question_id"], m["choice"], m["provider"], m["model"], m["question_text"]) == (
        "torso_swing", "large", "unknown", "google/gemini-x", "torso_swing",
    )  # fmt: skip
    assert unmapped(d) == []
    assert_report_ok(d.to_report(), d)


def test_question_id_equal_to_a_rule_id_maps_to_that_rule(rules):
    jr = real_judge(5, "upper_arm_swing", "true", YES)
    d = build(contract_session(), rules, [jr], policy("advanced"), rest())
    upper = next(c for c in d.to_fix if c.rule_id == "upper_arm_swing")
    assert (
        upper.basis["kind"] == "both" and upper.basis["model"]["question_id"] == "upper_arm_swing"
    )
    assert unmapped(d) == []


def test_model_only_question_with_null_maps_to_rule_is_not_an_error(rules):
    seen = real_judge(2, "whole_body_in_frame", "true", YES, maps_to_rule=None)
    blind = real_judge(3, "top_range", "false", {"true": 0.5, "false": 0.5}, maps_to_rule=None)
    blind.update(judgeable=False, choice=None, verdict=None, probabilities={}, confidence=None)
    d = build(contract_session(), rules, [seen, blind], policy("advanced"), rest())
    assert unmapped(d) == []
    codes = {c["topic"]: c["reason_code"] for c in d.cannot_judge}
    assert codes["top_range"] == "model_cannot_see" and "whole_body_in_frame" not in codes


def test_judge_results_keyed_by_rep_from_station_40(rules):
    """40 站（D1f）放的是 {第幾下: judge_result[]}，那一下呼叫失敗是 None。"""
    by_rep = {
        4: [real_judge(4, "torso_swing", "large", TORSO, maps_to_rule="trunk_swing")],
        5: [real_judge(5, "upper_arm_swing", "true", YES, maps_to_rule="upper_arm_swing")],
        "6": [{k: v for k, v in real_judge(6, "torso_swing", "none", TORSO).items() if k != "rep"}
              | {"maps_to_rule": "trunk_swing"}],
        3: None,
    }  # fmt: skip
    d = build(contract_session(), rules, by_rep, policy("advanced"), rest())
    kinds = {c.rule_id: c.basis["kind"] for c in d.to_fix}
    assert kinds["trunk_swing"] == "both" and kinds["upper_arm_swing"] == "both"
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert trunk.basis["model"]["choice"] == "large"  # 第 4 下（最前面那一下）的答案
    assert unmapped(d) == []
    assert_report_ok(d.to_report(), d)


def test_judge_results_of_another_shape_is_an_input_error(rules):
    with pytest.raises(ClaimsError):
        build(contract_session(), rules, "torso_swing", policy("advanced"), rest())


def test_empty_maps_to_rule_is_an_error_not_a_model_only_question(rules):
    jr = real_judge(5, "torso_swing", "large", TORSO, maps_to_rule="")
    d = build(contract_session(), rules, [jr], policy("advanced"), rest())
    (err,) = unmapped(d)
    assert "torso_swing" in err["message"]


def test_maps_to_rule_naming_a_rule_not_in_the_file_is_an_error(rules):
    jr = real_judge(5, "elbow_drift", "true", YES, maps_to_rule="elbow_drift")
    d = build(contract_session(), rules, [jr], policy("advanced"), rest())
    (err,) = unmapped(d)
    assert "elbow_drift" in err["message"]
    assert all(c.basis["model"] is None for c in all_candidates(d))


# ---- 2. 名額 -----------------------------------------------------------------------------


def test_quota_beginner_two_others_three_and_overflow_goes_to_omitted(rules, judge):
    s = contract_session()
    beginner = build(s, rules, judge, policy("beginner"), rest())
    advanced = build(s, rules, judge, policy("advanced"), rest())
    assert [c.rule_id for c in advanced.to_fix] == [
        "trunk_swing",
        "upper_arm_swing",
        "eccentric_fast",
    ]
    assert advanced.omitted == []
    assert [c.rule_id for c in beginner.to_fix] == ["trunk_swing", "upper_arm_swing"]
    assert beginner.omitted == [
        {"rule_id": "eccentric_fast", "check_ids": ["r5:eccentric_fast"], "reason": "over_quota"}
    ]
    assert (
        beginner.grounded_count() == (4, 4) == advanced.grounded_count()
    )  # 3 個要改的＋1 個做得好的
    # 看不到的項目不佔名額
    assert len(beginner.cannot_judge) == len(advanced.cannot_judge) == 5


def test_did_well_at_most_one(rules, judge):
    d = build(contract_session(), rules, judge, policy("advanced"), rest())
    report = d.to_report()
    assert sum(1 for c in report["claims"] if c["section"] == "did_well") <= 1


# ---- 3. 排序可解釋 -------------------------------------------------------------------------


def test_ranking_is_stable_and_explained(rules, judge):
    s = contract_session()
    a = build(s, rules, judge, policy("advanced"), rest()).to_report()
    b = build(
        copy.deepcopy(s), rules, list(reversed(judge)), policy("advanced"), rest()
    ).to_report()
    assert a == b
    for c in a["claims"]:
        if c["section"] == "to_fix":
            rr = c["rank_reason"]
            assert set(rr) == {"severity", "n_reps", "priority_joint"}
            assert rr["severity"] in SEVERITIES
            assert rr["n_reps"] == len(c["evidence"])


def test_injured_joint_errors_rank_first_and_carry_the_caution(rules, judge):
    pol = policy("injured") | {
        "escalate_joints": ["wrist"],
        "cautions": [{"text": "Stop if your wrist hurts.", "basis": "profile: wrist injury"}],
    }
    d = build(contract_session(), rules, judge, pol, rest())
    first = d.to_fix[0]
    # eccentric_fast 只有 1 下、預設嚴重度最低，但它要手腕，所以排第一
    assert first.rule_id == "eccentric_fast"
    assert first.rank_reason == {"severity": "medium", "n_reps": 1, "priority_joint": True}
    assert "Stop if your wrist hurts." in first.text and first.facts["caution"]
    assert all(not c.rank_reason["priority_joint"] for c in d.to_fix[1:])
    assert all("wrist hurts" not in c.text for c in d.to_fix[1:])


# ---- 4. 無法判斷有原因 ---------------------------------------------------------------------


def test_cannot_judge_has_a_reason_code_for_each_case(rules, judge):
    s = contract_session()
    for row in s["reps"]:  # upper_arm_swing：每下都說手肘出鏡
        for rc in row["rule_checks"]:
            if rc["rule_id"] == "upper_arm_swing":
                rc.update(status="unobservable", reason="joint_out_of_frame", value=None)
    blind = {
        "rep": 2, "question_id": "q_wrist_curl_path", "type": "noul", "choice": "false",
        "probabilities": {"true": 0.5, "false": 0.5}, "confidence": 0.0, "verdict": "not_visible",
        "used_frames": ["rep2_mid"], "latency_ms": 1500, "judgeable": False, "status": "ok",
        "cost_usd": 0.0004,
    }  # fmt: skip
    d = build(s, rules, [*judge, blind], policy("beginner"), rest())
    codes = {c["topic"]: c["reason_code"] for c in d.cannot_judge}
    assert codes["elbow_flare"] == "view_not_supported"  # 規則要正面，這一場是 34
    assert codes["upper_arm_swing"] == "joint_out_of_frame"
    assert codes["q_wrist_curl_path"] == "model_cannot_see"
    for item in ("wrist_flexion", "grip_type", "scapular_elevation_detail", "load_kg"):
        assert codes[item] == "unobservable_by_design"  # 規則檔的 unobservable 清單
    for c in d.cannot_judge:
        assert c["reason_code"] in CANNOT_JUDGE_CODES and c["reason"]
    assert all(c.rule_id != "upper_arm_swing" for c in all_candidates(d))


def test_cannot_judge_view_from_flags_fallback(rules):
    rows = [legacy_row(1, view="front", trunk_swing_deg=3.0), legacy_row(2, view="front")]
    s = legacy_session(rows)
    s["summary"]["dominant_view"] = "front"
    d = build(s, rules, [], policy("beginner"))
    codes = {c["topic"]: c["reason_code"] for c in d.cannot_judge}
    assert codes["trunk_swing"] == "view_not_supported"  # trunk_swing 要 side／34


# ---- 5. 退件原因不是規則（先紅後綠）----------------------------------------------------------


def test_reject_reason_is_not_a_rule(rules):
    rows = [
        legacy_row(1),
        legacy_row(2),
        legacy_row(3, counted=False, reject_reason="low_confidence", flags=["low_confidence"]),
    ]
    d = build(legacy_session(rows), rules, [], policy("beginner"))
    assert all(c.rule_id not in REJECT_REASONS for c in all_candidates(d))
    assert not [e for e in d.errors if "low_confidence" in e["message"]]
    # 只出現在概況的「被退的下」
    assert d.overview["rejected"] == [{"rep": 3, "reason": "low_confidence"}]
    assert {
        "rep": 3,
        "field": "reject_reason",
        "value": "low_confidence",
    } in d.overview_sentence.evidence
    assert "low_confidence" not in d.overview_sentence.text


# ---- 6. 數字要真的過門檻（先紅後綠）-----------------------------------------------------------


def test_flag_without_value_over_threshold_makes_no_candidate(rules):
    """12/10：旗標是身體晃動，數字 7.2 度，門檻 10 度。"""
    rows = [legacy_row(1), legacy_row(2, trunk_swing_deg=7.2, flags=["trunk_swing"])]
    d = build(legacy_session(rows), rules, [], policy("beginner"))
    assert all(c.rule_id != "trunk_swing" for c in all_candidates(d))
    errs = [e for e in d.errors if e["rule_id"] == "trunk_swing"]
    assert [e["code"] for e in errs] == ["evidence_below_threshold"]
    assert "7.2" in errs[0]["message"]


def test_rule_checks_use_the_condition_that_actually_fired(rules):
    s = contract_session()
    d = build(s, rules, [], policy("advanced"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    # 第 4、5 下主條件觸發，trunk_swing_deg 是頂層欄位 → 引用數字，而且真的過門檻
    for ev in trunk.evidence[:2]:
        assert ev["field"] == "trunk_swing_deg" and OPS[">"](ev["value"], 10)
    # 第 6 下的 trunk_swing_deg 是 9.4（沒過 10），是「或」條件 shoulder_shift_norm 觸發的；
    # 它不是頂層欄位 → 照合約範例引用 flags，不拿 9.4 當證據
    assert {"rep": 6, "field": "flags", "value": "trunk_swing"} in trunk.evidence
    assert {"rep": 6, "field": "trunk_swing_deg", "value": 9.4} not in trunk.evidence
    assert trunk.check_ids == ["r4:trunk_swing", "r5:trunk_swing", "r6:trunk_swing"]


def test_feature_not_on_the_row_cites_flags_and_keeps_the_number_in_basis(rules):
    """數據列頂層沒有 eccentric_sec、upper_arm_range_deg（只在 rule_checks 裡）：引用 flags。"""
    d = build(contract_session(), rules, [], policy("advanced"), rest())
    ecc = next(c for c in d.to_fix if c.rule_id == "eccentric_fast")
    assert ecc.evidence == [{"rep": 5, "field": "flags", "value": "eccentric_fast"}]
    rb = ecc.basis["rule"]
    assert (rb["feature"], rb["op"], rb["threshold"], rb["value"], rb["triggered_by"]) == (
        "eccentric_sec", "<", 0.8, 0.74, "primary",
    )  # fmt: skip
    upper = next(c for c in d.to_fix if c.rule_id == "upper_arm_swing")
    assert upper.evidence == [{"rep": 5, "field": "flags", "value": "upper_arm_swing"}]
    assert upper.basis["rule"]["value"] == 38.5


def d2d_top_level_session() -> dict:
    """PM 定（ROY-687）：RepRow 頂層可多放特徵值（數字或 null）。照 D2d 的做法把觸發的值放頂層。"""
    s = contract_session()
    for row in s["reps"]:
        for rc in row["rule_checks"]:
            if rc["status"] == "flagged" and rc["triggered_by"] == "primary":
                row[rc["feature"]] = rc["value"]
    s["reps"][5]["shoulder_shift_norm"] = 0.12  # 第 6 下 trunk_swing 是「或」條件觸發
    return s


def test_top_level_feature_values_are_cited_as_numbers_not_flags(rules):
    d = build(d2d_top_level_session(), rules, [], policy("advanced"), rest())
    by_rule = {c.rule_id: c for c in d.to_fix}
    assert by_rule["eccentric_fast"].evidence == [
        {"rep": 5, "field": "eccentric_sec", "value": 0.74}
    ]
    assert by_rule["upper_arm_swing"].evidence == [
        {"rep": 5, "field": "upper_arm_range_deg", "value": 38.5}
    ]
    assert {"rep": 6, "field": "shoulder_shift_norm", "value": 0.12} in by_rule[
        "trunk_swing"
    ].evidence
    assert not [ev for c in d.to_fix for ev in c.evidence if ev["field"] == "flags"]
    assert [e for e in d.errors if e["code"].startswith("evidence_")] == []
    assert d.grounded_count() == (4, 4)
    assert_report_ok(d.to_report(), d)


def test_top_level_null_for_the_feature_that_fired_is_blocked(rules):
    """頂層有這個欄位、值卻是 null，rule_checks 又說觸發了：資料自相矛盾，不產生候選。"""
    s = d2d_top_level_session()
    s["reps"][4]["eccentric_sec"] = None
    d = build(s, rules, [], policy("advanced"), rest())
    assert all(c.rule_id != "eccentric_fast" for c in all_candidates(d))
    assert ("eccentric_fast", "evidence_field_missing") in {
        (e["rule_id"], e["code"]) for e in d.errors
    }


# ---- 7. 已知會被擋 -------------------------------------------------------------------------


def test_flag_naming_a_rule_not_in_the_file_is_blocked(rules):
    rows = [legacy_row(1, flags=["elbow_drift"]), legacy_row(2)]
    d = build(legacy_session(rows), rules, [], policy("beginner"))
    assert all(c.rule_id != "elbow_drift" for c in all_candidates(d))
    assert [e["code"] for e in d.errors] == ["unknown_rule"]
    assert "elbow_drift" in d.errors[0]["message"]


def test_rule_check_naming_a_rule_not_in_the_file_is_blocked(rules):
    s = contract_session()
    s["reps"][3]["rule_checks"].append(
        {"rule_id": "hip_hinge", "status": "flagged", "reason": None, "feature": "hip_deg",
         "op": ">", "threshold": 5, "value": 9.0, "triggered_by": "primary"}
    )  # fmt: skip
    d = build(s, rules, [], policy("advanced"))
    assert all(c.rule_id != "hip_hinge" for c in all_candidates(d))
    assert any(e["code"] == "unknown_rule" and "hip_hinge" in e["message"] for e in d.errors)


def test_evidence_field_not_in_the_row_cites_flags(rules):
    # 只有 flags（沒有 rule_checks，662 的 session 就是這樣）：upper_arm_range_deg、eccentric_sec
    # 不在數據列 → 和 rule_checks 路徑一樣引用 flags，數字照實寫 null。
    # PM 12/11 17:36（ROY-690）改的：之前這裡擋下不講，分析畫面的清單是 Fix、To fix 卻沒講。
    # 有模型題的規則（upper_arm_swing）講不講仍由 Verifier 的 C8 決定。
    d = build(flags_only_session(), rules, [], policy("advanced"))
    by_rule = {c.rule_id: c for c in d.to_fix}
    for rid in ("eccentric_fast", "upper_arm_swing"):
        assert by_rule[rid].evidence == [{"rep": 5, "field": "flags", "value": rid}]
        rb = by_rule[rid].basis["rule"]
        assert (rb["value"], rb["triggered_by"]) == (None, "primary")
    codes = {(e["rule_id"], e["code"]) for e in d.errors}
    assert not {c for c in codes if c[1] == "evidence_field_missing"}
    assert_report_ok(d.to_report(), d)
    # 第 6 下的 trunk_swing_deg 9.4 沒過 10、又沒有 shoulder_shift_norm → 只用第 4、5 下
    assert ("trunk_swing", "evidence_below_threshold") in codes
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    assert [e["rep"] for e in trunk.evidence] == [4, 5]


def test_rule_check_without_flag_or_without_crossing_value_is_blocked(rules):
    s = contract_session()
    rep5 = s["reps"][4]
    rep5["flags"] = [
        f for f in rep5["flags"] if f != "upper_arm_swing"
    ]  # rule_checks 說有，flags 沒有
    for rc in rep5["rule_checks"]:
        if rc["rule_id"] == "eccentric_fast":
            rc["value"] = 0.95  # rule_checks 說 flagged，值卻沒過 < 0.8
    d = build(s, rules, [], policy("advanced"))
    assert {c.rule_id for c in all_candidates(d)} == {"trunk_swing", None}
    codes = {(e["rule_id"], e["code"]) for e in d.errors}
    assert codes == {
        ("upper_arm_swing", "evidence_field_missing"),
        ("eccentric_fast", "evidence_below_threshold"),
    }


# ---- 8. 休息秒數 ---------------------------------------------------------------------------


def test_rest_sec_comes_from_rest_advice(rules, judge):
    d = build(contract_session(), rules, judge, policy("beginner"), rest())
    assert d.next_set["rest_sec"] == rest()["seconds"] == 90
    assert d.next_set["rest_basis"] == rest()["reason"]["en"]
    assert d.next_set["focus_rule_id"] == d.to_fix[0].rule_id
    assert d.next_set_sentence.allowed_numbers == (90.0,)


def test_rest_sec_is_null_with_a_reason_without_rest_advice(rules, judge):
    d = build(contract_session(), rules, judge, policy("beginner"), None)
    assert d.next_set["rest_sec"] is None
    assert "No rest advice" in d.next_set["rest_basis"]
    assert not re.search(r"\d", d.next_set_sentence.text)
    assert_report_ok(d.to_report(), d)


# ---- 9. 不叫語言模型也有一份合法的報告 --------------------------------------------------------


@pytest.mark.parametrize("pol", ["beginner", "injured", "advanced"])
@pytest.mark.parametrize("make", [contract_session, flags_only_session])
def test_report_without_llm_passes_the_contract(rules, judge, pol, make):
    d = build(make(), rules, judge, policy(pol), rest())
    report = d.to_report()
    assert_report_ok(report, d)
    assert report["meta"] == {
        "source": "coach", "verified_by": None, "prompt_ref": None, "llm_fallback": True,
        "model": None,
    }  # fmt: skip
    assert report["policy"] == {
        "level": policy(pol)["level"],
        "max_to_fix": policy(pol)["max_to_fix"],
    }
    assert all(c["verifier"] == PENDING_VERIFIER for c in report["claims"])
    # 要改的句子先填規則檔內建的訊息
    msgs = {fc["id"]: fc["message"]["en"] for fc in rules["form_checks"]}
    for c in report["claims"]:
        if c["section"] == "to_fix":
            assert c["text"].startswith(msgs[c["rule_id"]])


def test_did_well_never_generic_praise_when_there_are_flags(rules, judge):
    d = build(contract_session(), rules, judge, policy("beginner"), rest())
    assert d.has_flags
    good = d.did_well
    assert good is not None
    # 合約範例沒有一條規則全程沒觸發又看得到 → 只能是次數的事實
    assert good.type == "count" and good.basis["kind"] == "count" and good.rule_id is None
    assert not any(w.lower() in good.text.lower() for w in PRAISE_WORDS)
    # 次數事實的證據：每個計入的下都沒有退件原因（值是 null，合約與查核 C5 都認）
    counted = [r["rep"] for r in contract_session()["reps"] if r["counted"]]
    assert good.evidence == [{"rep": r, "field": "reject_reason", "value": None} for r in counted]
    assert good.grounded


def test_candidate_without_evidence_is_not_grounded(rules, judge):
    d = build(contract_session(), rules, judge, policy("beginner"), rest())
    for c in all_candidates(d):
        c.evidence = []
        assert not c.grounded, (c.id, c.basis["kind"])  # 次數事實也一樣：沒 evidence 不算有根據


def test_did_well_points_to_a_rule_never_triggered_and_visible(rules):
    rows = [legacy_row(i, trunk_swing_deg=v) for i, v in ((1, 3.0), (2, 8.5), (3, 6.0))]
    d = build(legacy_session(rows), rules, [], policy("beginner"))
    good = d.did_well
    assert good is not None and good.rule_id == "trunk_swing"
    assert [e["rep"] for e in good.evidence] == [1, 2, 3]
    assert all(e["field"] == "trunk_swing_deg" and e["value"] < 10 for e in good.evidence)
    assert good.text.startswith("All 3 counted reps met this cue")
    assert_report_ok(d.to_report(), d)


def test_zh_keeps_facts_and_only_changes_sentences(rules, judge):
    en = build(contract_session(), rules, judge, policy("beginner"), rest(), lang="en")
    zh = build(contract_session(), rules, judge, policy("beginner"), rest(), lang="zh")
    re_en, re_zh = en.to_report(), zh.to_report()
    for a, b in zip(re_en["claims"], re_zh["claims"], strict=True):
        assert {k: v for k, v in a.items() if k != "text"} == {
            k: v for k, v in b.items() if k != "text"
        }
    assert re_zh["lang"] == "zh" and "下" in re_zh["claims"][0]["text"]
    assert_report_ok(re_zh, zh)


# ---- 指令 -----------------------------------------------------------------------------


def test_cli_prints_grounded_ratio(tmp_path, capsys):
    out = tmp_path / "report.json"
    rc = main(
        [
            "--session", str(SESSION), "--rules", str(RULES),
            "--policy", str(FIX / "policy_beginner.json"), "--rest", str(FIX / "rest_advice.json"),
            "--judge", *map(str, sorted(JUDGE_DIR.glob("*.json"))), "--report", str(out), "--quiet",
        ]
    )  # fmt: skip
    text = capsys.readouterr().out
    assert rc == 0
    assert "grounded candidates: 4/4 (100%)" in text
    assert contracts.validate("report", json.loads(out.read_text())) == []


# ---- 自查補的 -------------------------------------------------------------------------


def test_beginner_quota_is_capped_even_if_policy_says_more(rules, judge):
    pol = policy("beginner") | {"max_to_fix": 3}
    d = build(contract_session(), rules, judge, pol, rest())
    assert d.policy.max_to_fix == 2 and len(d.to_fix) == 2
    assert [o["reason"] for o in d.omitted] == ["over_quota"]


def test_basis_uses_the_condition_that_fired(rules):
    s = contract_session()
    for row in s["reps"]:  # 第 4、5 下改成 ok：trunk_swing 只剩第 6 下由「或」條件觸發
        if row["rep"] in (4, 5):
            for rc in row["rule_checks"]:
                if rc["rule_id"] == "trunk_swing":
                    rc.update(status="ok", triggered_by=None, value=8.0)
            row["trunk_swing_deg"] = 8.0
            row["flags"] = [f for f in row["flags"] if f != "trunk_swing"]
    d = build(s, rules, [], policy("advanced"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    # basis 照合約寫主條件與這一下的主條件值，triggered_by 寫 or:<特徵>；evidence 引用 flags
    assert trunk.evidence == [{"rep": 6, "field": "flags", "value": "trunk_swing"}]
    rb = trunk.basis["rule"]
    assert (rb["feature"], rb["op"], rb["threshold"], rb["value"], rb["triggered_by"]) == (
        "trunk_swing_deg", ">", 10, 9.4, "or:shoulder_shift_norm",
    )  # fmt: skip
    # 主條件觸發的：value 一定過門檻，triggered_by 是 primary
    upper = next(c for c in d.to_fix if c.rule_id == "upper_arm_swing")
    assert (upper.basis["rule"]["value"], upper.basis["rule"]["triggered_by"]) == (38.5, "primary")


def test_or_trigger_without_top_level_primary_value_gives_null(rules):
    """或條件觸發、數據列頂層也沒有主條件值：basis.rule.value 是 null，不拿 rule_checks 的值頂替。

    D2d（PM 12/11）：flagged 那筆記的是觸發的條件（shoulder_shift_norm 0.12），不是主條件的值。
    """
    s = contract_session()
    for row in s["reps"]:
        if row["rep"] in (4, 5):  # 同上一條：trunk_swing 只剩第 6 下由「或」條件觸發
            for rc in row["rule_checks"]:
                if rc["rule_id"] == "trunk_swing":
                    rc.update(status="ok", triggered_by=None, value=8.0)
            row["trunk_swing_deg"] = 8.0
            row["flags"] = [f for f in row["flags"] if f != "trunk_swing"]
        if row["rep"] == 6:
            row["trunk_swing_deg"] = None  # 主條件的值量不到
    d = build(s, rules, [], policy("advanced"), rest())
    trunk = next(c for c in d.to_fix if c.rule_id == "trunk_swing")
    rb = trunk.basis["rule"]
    assert (rb["feature"], rb["value"], rb["triggered_by"]) == (
        "trunk_swing_deg", None, "or:shoulder_shift_norm",
    )  # fmt: skip


def test_did_well_basis_value_is_the_rep_closest_to_the_limit(rules):
    rows = [legacy_row(i, trunk_swing_deg=v) for i, v in ((1, 3.0), (2, 8.5), (3, 6.0))]
    d = build(legacy_session(rows), rules, [], policy("beginner"))
    assert d.did_well is not None and d.did_well.basis["rule"]["value"] == 8.5
    assert d.did_well.basis["rule"]["triggered_by"] is None  # 做得好的：沒觸發


def test_null_counts_in_summary_fall_back_to_the_rows(rules):
    s = legacy_session([legacy_row(1), legacy_row(2)])
    s["summary"].update(reps_counted=None, reps_rejected=None)
    d = build(s, rules, [], policy("beginner"))
    assert (d.overview["reps_counted"], d.overview["reps_rejected"]) == (2, 0)


@pytest.mark.parametrize("lang", ["en", "zh"])
@pytest.mark.parametrize("pol", ["beginner", "injured", "advanced"])
def test_every_built_in_text_passes_the_sentence_checks(rules, judge, pol, lang):
    """內建訊息原樣照抄一定要過 Coach 的檢查（規則訊息自己帶數字也一樣）。"""
    from groundedcoach.agents.coach import check_text

    def with_message(en: str, zh: str) -> dict:
        out = copy.deepcopy(rules)
        for fc in out["form_checks"]:
            if fc["id"] == "trunk_swing":
                fc["message"] = {"en": en, "zh": zh}
        return out

    with_number = with_message("Keep your torso within 10 degrees", "軀幹晃動保持在 10 度內")
    with_words = with_message("Keep your torso within ten degrees", "軀幹晃動保持在十度內")
    for r in (rules, with_number, with_words):
        for session in (contract_session(), flags_only_session()):
            d = build(session, r, judge, policy(pol), rest(), lang=lang)
            for s in [*d.sentences(), *d.omitted_sentences]:
                assert check_text(s, s.default_text, d) is None, (s.id, s.default_text)


# ---- 句子裡的數字（審查第 1 輪建議 1：數字寫成文字也要抓到）---------------------------------


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Rest 90 seconds first.", [("90", 90, "sec")]),
        ("Keep your body still on reps 4-6.", [("4", 4, None), ("6", 6, None)]),
        ("Your torso tilted -5 degrees.", [("-5", -5, None)]),
        ("2D front view is imprecise", [("2", 2, None)]),
        ("Rest 90s, then go.", [("90", 90, "sec")]),
        ("Rest sixty seconds first.", [("sixty", 60, "sec")]),
        ("Rest 1.5 minutes.", [("1.5", 1.5, "min")]),
        ("Take a five-second pause.", [("five", 5, "sec")]),
        ("twenty-five reps", [("twenty-five", 25, None)]),
        ("ninety nine", [("ninety nine", 99, None)]),
        (
            "between one hundred seventy and one hundred eighty degrees",
            [("one hundred seventy", 170, None), ("one hundred eighty", 180, None)],
        ),
        ("one hundred and seventy degrees", [("one hundred and seventy", 170, None)]),
        ("reps four and five", [("four", 4, None), ("five", 5, None)]),
        ("one thousand two hundred", [("one thousand two hundred", 1200, None)]),
        ("Zero swings.", [("Zero", 0, None)]),
        ("the second rep, someone, often", []),
        ("先休息六十秒。", [("六十", 60, "sec")]),
        ("第四、五下軀幹晃了一百七十度", [("四", 4, None), ("一百七十", 170, None)]),
        ("休息一分半", [("一", 1.5, "min")]),
        ("休息兩分鐘", [("兩", 2, "min")]),
        ("下放零點八秒", [("零點八", 0.8, "sec")]),
        ("拿起二十公斤", [("二十", 20, None)]),
        ("一百零五", [("一百零五", 105, None)]),
        ("下一組：一下一下慢慢放，兩手一起推", []),
        ("先休息 90 秒。", [("90", 90, "sec")]),
        # 自查：慣用語不是數字（十分＝很、千萬＝務必、每一分力、一度＝曾經）；百分之八十 讀 80
        ("這組做得十分穩定，千萬不要聳肩，每一分力都用上，一度很快", []),
        ("百分之八十", [("八十", 80, None)]),
        ("休息十分鐘", [("十", 10, "min")]),
        ("先休息一分三十秒", [("一", 1, "min"), ("三十", 30, "sec")]),
        # 自查：單獨的 one 多半是代名詞；接單位或接在 rep 後面才算
        ("No one rep was perfect; focus on one cue.", [("one", 1, None)]),
        ("Focus on one cue and keep one arm still.", []),
        ("Rest one minute.", [("one", 1, "min")]),
        ("on rep one", [("one", 1, None)]),
    ],
)
def test_numbers_in_reads_digits_and_number_words(text, want):
    got = [(h.text, h.value, h.unit) for h in numbers_in(text)]
    assert got == [(t, float(v), u) for t, v, u in want]


def test_schema_version_follows_the_contract():
    """合約 C1 升版（ROY-727：1.0 → 1.1）時，D6a 寫的 schema_version 要跟著改，不然報告整份驗不過。"""
    schema = json.loads(
        (contracts.contracts_dir() / "schema/report.schema.json").read_text("utf-8")
    )
    assert SCHEMA_VERSION == schema["$defs"]["Report"]["properties"]["schema_version"]["const"]
