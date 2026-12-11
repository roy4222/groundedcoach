"""D14b 驗收 1、2、5：每個攔截條件各有一個會被擋下的輸入，全部經過引擎（替身見 stub_engine.py）。

預設值（一組最多 3 則、連續 2 下）用 CueSettings() 的預設，不放大上限。
"""

from __future__ import annotations

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.errors import GCError
from groundedcoach.standards.loader import load_standards
from groundedcoach.stream.engine.cue_policy import CuePolicy, CueSettings
from tests.stream_cues.stub_engine import StubEngine
from tests.stream_cues.toy import TOY_UNITS, check, row, toy_rules_doc


def run(rows, settings: CueSettings | None = None, **kw) -> StubEngine:
    policy = CuePolicy("toy", toy_rules_doc(), units=TOY_UNITS, settings=settings or CueSettings())
    return StubEngine(policy).run_rows(rows, **kw)


def cued(eng: StubEngine) -> list[tuple[str, int]]:
    return [(c["rule_id"], c["rep"]) for c in eng.cues()]


def test_defaults_are_boss_decision():
    s = CueSettings()
    assert (s.max_cues_per_set, s.min_hits) == (3, 2)


# ---- 驗收 1：七種攔截 ----


def test_set_limit_fourth_major_error_blocked():
    """8 下，A、B、C、D 各連續 2 下 → 剛好 3 則，第 4 則（D）被擋，原因 set_limit。"""
    hits = ["rule_a", "rule_a", "rule_b", "rule_b", "rule_c", "rule_c", "rule_d", "rule_d"]
    eng = run([row(i + 1, h) for i, h in enumerate(hits)])
    assert cued(eng) == [("rule_a", 2), ("rule_b", 4), ("rule_c", 6)]
    assert [c["n_in_set"] for c in eng.cues()] == [1, 2, 3]
    assert eng.suppressed() == [{"rule_id": "rule_d", "reason": "set_limit", "reps": [8]}]


def test_below_min_hits_single_rep_not_cued():
    """重大規則只觸發 1 下、下一下沒有 → 0 則，原因 below_min_hits。"""
    eng = run([row(1, "rule_a"), row(2), row(3)])
    assert eng.cues() == []
    assert eng.suppressed() == [{"rule_id": "rule_a", "reason": "below_min_hits", "reps": [1]}]


def test_below_min_hits_streak_resets_after_gap():
    """隔一下沒觸發就重新算：A 在第 1、3、5 下 → 從沒連續 2 下 → 0 則。"""
    eng = run([row(1, "rule_a"), row(2), row(3, "rule_a"), row(4), row(5, "rule_a")])
    assert eng.cues() == []
    assert eng.suppressed() == [
        {"rule_id": "rule_a", "reason": "below_min_hits", "reps": [1, 3, 5]}
    ]


def test_not_major_never_cued():
    """只觸發非重大規則（連續 4 下）→ 0 則，原因 not_major。"""
    eng = run([row(i, "rule_minor") for i in range(1, 5)])
    assert eng.cues() == []
    assert eng.suppressed() == [
        {"rule_id": "rule_minor", "reason": "not_major", "reps": [1, 2, 3, 4]}
    ]


def test_duplicate_same_rule_cued_once_per_set():
    """同一條連續觸發 6 下 → 只在第 2 下提示 1 次，之後 duplicate。"""
    eng = run([row(i, "rule_a") for i in range(1, 7)])
    assert cued(eng) == [("rule_a", 2)]
    assert eng.suppressed() == [{"rule_id": "rule_a", "reason": "duplicate", "reps": [3, 4, 5, 6]}]


def test_duplicate_even_after_streak_restarts():
    eng = run([row(1, "rule_a"), row(2, "rule_a"), row(3), row(4, "rule_a"), row(5, "rule_a")])
    assert cued(eng) == [("rule_a", 2)]
    assert eng.suppressed() == [{"rule_id": "rule_a", "reason": "duplicate", "reps": [5]}]


def test_unknown_rule_id_not_cued():
    """旗標裡有標準查不到的規則編號 → 0 則，原因 unknown_rule。"""
    eng = run([row(i, "no_such_rule") for i in range(1, 4)])
    assert eng.cues() == []
    assert eng.suppressed() == [
        {"rule_id": "no_such_rule", "reason": "unknown_rule", "reps": [1, 2, 3]}
    ]


def test_view_mismatch_side_rule_on_front_view():
    """規則要側面（side／34），這一下判定是正面 → 0 則，原因 view_mismatch。"""
    eng = run([row(i, "rule_a", view="front") for i in range(1, 4)])
    assert eng.cues() == []
    assert eng.suppressed() == [{"rule_id": "rule_a", "reason": "view_mismatch", "reps": [1, 2, 3]}]


def test_view_mismatch_from_rule_checks():
    chk = [check("rule_a", "unobservable", value=None, reason="view_not_supported")]
    eng = run([row(i, "rule_a", checks=chk) for i in range(1, 4)])
    assert eng.cues() == []
    assert {s["reason"] for s in eng.suppressed()} == {"view_mismatch"}


def test_unobservable_rule_check_respected():
    """期中旗標觸發了身體晃動，但每下資料標成無法判斷（髖部沒入鏡）→ 0 則，原因 unobservable。

    這是固定測試片的情況：髖部點亂跳、信心卻高；判定由 B 區塊做，這裡尊重它。
    """
    chk = [check("rule_a", "unobservable", value=None, reason="joint_out_of_frame")]
    eng = run([row(i, "rule_a", checks=chk) for i in range(1, 5)])
    assert eng.cues() == []
    assert eng.suppressed() == [
        {"rule_id": "rule_a", "reason": "unobservable", "reps": [1, 2, 3, 4]}
    ]


def test_unobservable_from_visible_joints_without_rule_checks():
    """期中的每下資料（沒有 rule_checks）：規則要的關節不在 visible_joints → unobservable。"""
    no_hip = ["right_shoulder", "right_elbow", "right_wrist"]
    eng = run([row(i, "rule_a", visible_joints=no_hip) for i in range(1, 4)])
    assert eng.cues() == []
    assert {s["reason"] for s in eng.suppressed()} == {"unobservable"}


def test_unobservable_rep_breaks_the_streak():
    """中間那下無法判斷，不算「連續觸發」。"""
    chk = [check("rule_a", "unobservable", value=None, reason="low_confidence")]
    eng = run([row(1, "rule_a"), row(2, "rule_a", checks=chk), row(3, "rule_a")])
    assert eng.cues() == []
    assert eng.suppressed("below_min_hits") == [
        {"rule_id": "rule_a", "reason": "below_min_hits", "reps": [1, 3]}
    ]


# ---- 會提示的情況與驗收 2：每則都有規則編號、中英訊息、數值 ----


def test_cue_event_fields():
    doc = toy_rules_doc()
    eng = run([row(1, "rule_a"), row(2, "rule_a")])
    (cue,) = eng.cues()
    assert cue["type"] == "cue" and cue["severity"] == "major"
    assert cue["rule_id"] == "rule_a" and cue["rep"] == 2 and cue["n_in_set"] == 1
    assert cue["text"] == doc["rules"][0]["message"]  # 規則檔原文，不經 LLM
    assert set(cue["text"]) == {"en", "zh"} and all(cue["text"].values())
    # 驗收的 evidence＝C1f 的 feature、op、threshold、value、unit（PM 12/11：欄位名照 C1f）
    assert (cue["feature"], cue["op"], cue["threshold"], cue["value"]) == ("feat_a", ">", 10, 12.0)
    assert cue["unit"] == "deg" and cue["reps"] == [1, 2]


def test_cue_keys_match_c1f():
    """C1f 的 cue 是嚴格物件（contracts/src/live.ts 的 Cue）：策略給的鍵，加上引擎補的
    seq、t、set、timing，剛好是合約的鍵。多一個、少一個都驗不過。"""
    (cue,) = run([row(1, "rule_a"), row(2, "rule_a")]).cues()
    c1f = {"type", "seq", "t", "set", "reps", "severity", "rule_id", "feature", "op", "threshold",
           "value", "unit", "text", "rep", "n_in_set", "timing"}  # fmt: skip
    assert set(cue) == c1f


def test_evidence_uses_rule_checks_value_and_or_condition():
    """rule_checks 有值就用它；由 or 條件觸發時，證據寫 or 的特徵、門檻與量到的值。"""
    chk = [check("rule_b", "flagged", value=4.0, triggered_by="or:feat_b_alt")]
    rows = [row(i, "rule_b", checks=chk, feat_b=4.0, feat_b_alt=0.31) for i in (1, 2)]
    (cue,) = run(rows).cues()
    got = (cue["feature"], cue["op"], cue["threshold"], cue["value"], cue["unit"])
    assert got == ("feat_b_alt", ">", 0.2, 0.31, "torso_len")


def test_rule_checks_flagged_without_midterm_flag_is_a_hit():
    chk = [check("rule_c", "flagged", value=15.5)]
    eng = run([row(1, checks=chk), row(2, checks=chk)])
    assert cued(eng) == [("rule_c", 2)]
    assert eng.cues()[0]["value"] == 15.5


def test_no_value_not_cued_and_does_not_use_a_slot():
    """沒有量到的數值就不說（每句都要有數據）；不佔名額，之後有值的下一下照樣提示。"""
    rows = [row(1, "rule_a", feat_a=None), row(2, "rule_a", feat_a=None), row(3, "rule_a")]
    eng = run(rows)
    assert cued(eng) == [("rule_a", 3)] and eng.cues()[0]["n_in_set"] == 1
    assert eng.suppressed("no_value") == [{"rule_id": "rule_a", "reason": "no_value", "reps": [2]}]


def test_priority_when_two_rules_reach_min_hits_together():
    """同一下有多條到門檻：照標準裡的重大規則順序；名額只剩一個時後面那條被擋。"""
    s = CueSettings(max_cues_per_set=1)
    eng = run([row(1, "rule_b", "rule_a"), row(2, "rule_b", "rule_a")], settings=s)
    assert cued(eng) == [("rule_a", 2)]
    assert eng.suppressed() == [{"rule_id": "rule_b", "reason": "set_limit", "reps": [2]}]


def test_min_hits_setting_three_consecutive():
    eng = run([row(i, "rule_a") for i in range(1, 4)], settings=CueSettings(min_hits=3))
    assert cued(eng) == [("rule_a", 3)]
    assert eng.cues()[0]["reps"] == [1, 2, 3]


def test_stale_cue_dropped_and_retried_next_rep():
    """偵測得太晚（超過 max_lag_sec）就不送；不佔名額，下一下準時就送。"""
    s = CueSettings(max_lag_sec=1.0)
    policy = CuePolicy("toy", toy_rules_doc(), units=TOY_UNITS, settings=s)
    eng = StubEngine(policy)
    r1, r2, r3 = (row(i, "rule_a") for i in (1, 2, 3))
    eng.rep_done(r1, now=r1["t_end"] + 0.1)
    eng.rep_done(r2, now=r2["t_end"] + 2.5)  # 卡了 2.5 秒
    eng.rep_done(r3, now=r3["t_end"] + 0.1)
    eng.end_set(now=r3["t_end"] + 5)
    assert cued(eng) == [("rule_a", 3)]
    assert eng.suppressed("stale") == [{"rule_id": "rule_a", "reason": "stale", "reps": [2]}]


def test_rejected_rep_ignored_and_reps_use_counted_numbering():
    """沒算進次數的一下（counted=false）不判斷、也不打斷連續；第幾下照算進次數的編號
    （和 rep_counted 的 count 同一套），不是每下資料的 rep（含被退的）。"""
    rows = [row(1, "rule_a"), row(2, counted=False, reject_reason="too_short"), row(3, "rule_a")]
    eng = run(rows)
    assert cued(eng) == [("rule_a", 2)] and eng.cues()[0]["reps"] == [1, 2]
    assert eng.suppressed() == []


# ---- 驗收 5：set_end 帶 cues_suppressed；換一組從頭算 ----


def test_set_end_lists_every_suppression_and_next_set_starts_fresh():
    policy = CuePolicy("toy", toy_rules_doc(), units=TOY_UNITS, settings=CueSettings())
    eng = StubEngine(policy)
    rows = [row(1, "rule_a", "rule_minor"), row(2, "rule_a", "no_such_rule"), row(3, "rule_a")]
    eng.run_rows(rows)
    assert cued(eng) == [("rule_a", 2)]
    assert eng.suppressed() == [
        {"rule_id": "rule_minor", "reason": "not_major", "reps": [1]},
        {"rule_id": "no_such_rule", "reason": "unknown_rule", "reps": [2]},
        {"rule_id": "rule_a", "reason": "duplicate", "reps": [3]},
    ]
    second = StubEngine(policy).run_rows([row(1, "rule_a"), row(2, "rule_a")])
    assert cued(second) == [("rule_a", 2)] and second.cues()[0]["n_in_set"] == 1
    assert second.suppressed() == []


def test_row_of_other_exercise_rejected():
    policy = CuePolicy("toy", toy_rules_doc(), units=TOY_UNITS, settings=CueSettings())
    with pytest.raises(GCError, match="exercise"):
        policy.on_rep({**row(1, "rule_a"), "exercise": "squat"})


def test_missing_side_skips_joint_check_instead_of_blocking():
    eng = run([row(i, "rule_a", side=None) for i in (1, 2)])
    assert cued(eng) == [("rule_a", 2)]


def test_midterm_row_without_upper_arm_value_is_no_value():
    """期中的每下資料沒有 upper_arm_range_deg：上臂晃動觸發了也不說（no_value），等 D2d 的 rule_checks 帶值。"""
    doc = load_standards("bicep_curl", EXERCISES_DIR).rules_doc()
    policy = CuePolicy("bicep_curl", doc, settings=CueSettings())
    rows = [{**row(i, view="side"), "exercise": "bicep_curl", "flags": ["upper_arm_swing"]}
            for i in (1, 2, 3)]  # fmt: skip
    eng = StubEngine(policy).run_rows(rows)
    assert eng.cues() == []
    assert eng.suppressed() == [
        {"rule_id": "upper_arm_swing", "reason": "no_value", "reps": [2, 3]}
    ]


def test_value_not_past_threshold_is_no_value():
    """C1f 要求 value 照 op 越過 threshold；rule_checks 說觸發但值沒越過，就不說。"""
    chk = [check("rule_a", "flagged", value=9.5)]
    eng = run([row(i, checks=chk) for i in (1, 2)])
    assert eng.cues() == []
    assert eng.suppressed() == [{"rule_id": "rule_a", "reason": "no_value", "reps": [2]}]


def test_unknown_unit_is_no_value():
    units = {k: v for k, v in TOY_UNITS.items() if k != "feat_a"}
    policy = CuePolicy("toy", toy_rules_doc(), settings=CueSettings(), units=units)
    eng = StubEngine(policy).run_rows([row(1, "rule_a"), row(2, "rule_a")])
    assert eng.cues() == []
    assert eng.suppressed("no_value") == [{"rule_id": "rule_a", "reason": "no_value", "reps": [2]}]
