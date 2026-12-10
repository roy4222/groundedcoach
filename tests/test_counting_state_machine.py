"""AC-11～AC-15：RepCounter 雙門檻與單門檻（F5）。輸入是合成角度序列，不需要 T1。"""

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter
from tests.fixtures.counting.synth import curl_sequence, feats_for, squat_sequence

EX = EXERCISES_DIR


def run(exercise, seq, mode="hysteresis", side="right"):
    rules = load_exercise(exercise, EX)
    rc = RepCounter(rules, mode)
    events = []
    for t, v in seq:
        ev = rc.update(t, v, side, feats_for(exercise, v, side))
        if ev is not None:
            events.append(ev)
    return rules, rc, events


def counted(events):
    return sum(e.counted for e in events)


def rejected(events):
    return [e for e in events if not e.counted]


def test_five_reps_hysteresis():
    """AC-11：30 fps、每下 2 s、170→50→170 ×5 ⇒ 5 下、0 被拒。"""
    rules, rc, events = run("bicep_curl", curl_sequence(5, 30, 50, 170, 2.0))
    assert counted(events) == 5 and rejected(events) == []
    assert [e.rep_index for e in events] == [1, 2, 3, 4, 5]
    for e in events:
        assert 1.0 <= e.t_end - e.t_start <= 3.0
        assert e.side == "right"
        row = build_rep_row(e, rules, "bicep_curl", "34", 0.8)
        assert row.min_elbow <= 70
    assert rc.state == "TOP"


def test_five_reps_single_threshold_also_five():
    _, _, events = run("bicep_curl", curl_sequence(5, 30, 50, 170, 2.0), "single_threshold")
    assert counted(events) == 5


def test_half_rep_hysteresis_rejects():
    """AC-12：谷底 95° 沒過 70° ⇒ hysteresis 拒絕 partial_range。"""
    rules, _, events = run("bicep_curl", curl_sequence(1, 30, 95, 170, 2.0))
    assert counted(events) == 0
    assert [e.reject_reason for e in rejected(events)] == ["partial_range"]
    row = build_rep_row(events[0], rules, "bicep_curl", "34", 0.8)
    assert row.counted is False and row.min_elbow > 70
    assert row.flags == ["partial_range"]


def test_half_rep_single_threshold_counts():
    """AC-12（F5）：單門檻 (70+150)/2=110 ⇒ 半下也算一下。"""
    _, rc, events = run("bicep_curl", curl_sequence(1, 30, 95, 170, 2.0), "single_threshold")
    assert rc.th == 110
    assert counted(events) == 1 and rejected(events) == []


def test_jitter_hysteresis_counts_once():
    """AC-13：降到 105 後 105／115 來回 6 幀 ⇒ hysteresis 1 下。"""
    seq = curl_sequence(1, 30, 50, 170, 2.0, jitter=(105, 115, 6))
    vals = [v for _, v in seq]
    i = vals.index(115.0)
    assert vals[i - 1] <= 105 and vals[i : i + 6] == [115.0, 105.0] * 3
    _, _, events = run("bicep_curl", seq)
    assert counted(events) == 1 and rejected(events) == []


def test_jitter_single_threshold_overcounts():
    """AC-13（F5）：同一序列單門檻重複計次 ≥ 3。"""
    seq = curl_sequence(1, 30, 50, 170, 2.0, jitter=(105, 115, 6))
    _, _, events = run("bicep_curl", seq, "single_threshold")
    assert counted(events) >= 3


def test_squat_three_reps():
    """AC-14：膝角 175→95→175 ×3 ⇒ 3 下；min_knee ≤ 100，肘欄 None。"""
    rules, _, events = run("squat", squat_sequence(3, 30, 95, 175, 2.0))
    assert counted(events) == 3 and rejected(events) == []
    for e in events:
        row = build_rep_row(e, rules, "squat", "side", 0.9)
        assert row.min_knee <= 100
        assert row.min_elbow is None and row.max_elbow is None and row.shoulder_rise is None
        assert row.body_line_deg == pytest.approx(170.0)
        assert row.trunk_swing_deg == pytest.approx(0.0)


def test_pause_long_gap_rejects_that_rep():
    """AC-15：第 2 下中段插入 2 s None ⇒ 那一下 paused，其餘 4 下照算。"""
    seq = curl_sequence(5, 30, 50, 170, 2.0, gap=(2, 2.0))
    _, _, events = run("bicep_curl", seq)
    assert counted(events) == 4
    rej = rejected(events)
    assert [e.reject_reason for e in rej] == ["paused"]
    assert events[1] is rej[0]
    assert [e.counted for e in events[2:]] == [True, True, True]


def test_pause_short_gap_not_paused():
    """AC-15：只消失 0.5 s ⇒ 不暫停、不拒，5 下。"""
    seq = curl_sequence(5, 30, 50, 170, 2.0, gap=(2, 0.5))
    _, _, events = run("bicep_curl", seq)
    assert counted(events) == 5 and rejected(events) == []
    n_none = sum(1 for _, f in events[1].window if f["elbow_angle_right"] is None)
    assert 0 < n_none / len(events[1].window) <= 0.3


def test_pause_state_and_resume_needs_top():
    """暫停後從谷底恢復不得立刻算一下；要先回到 > exit。"""
    rules = load_exercise("bicep_curl", EX)
    rc = RepCounter(rules)
    t = 0.0
    for v in [170] * 5 + [100] * 3 + [60] * 3:
        rc.update(t, v, "right", {})
        t += 0.1
    assert rc.state == "BOTTOM"
    ev = None
    for _ in range(20):
        ev = rc.update(t, None, "both", {}) or ev
        t += 0.1
    assert rc.state == "PAUSED" and ev.reject_reason == "paused"
    for v in [60] * 5 + [100] * 3:
        assert rc.update(t, v, "right", {}) is None
        t += 0.1
    assert rc.state == "PAUSED"
    for v in [170] * 3:
        assert rc.update(t, v, "right", {}) is None
        t += 0.1
    assert rc.state == "TOP"


def test_too_fast_and_too_slow():
    _, _, fast = run("bicep_curl", curl_sequence(1, 60, 50, 170, 0.35, lead_sec=0.5))
    assert [e.reject_reason for e in fast] == ["too_fast"]
    _, _, slow = run("bicep_curl", curl_sequence(1, 30, 50, 170, 12.0))
    assert [e.reject_reason for e in slow] == ["too_slow"]


def test_low_confidence():
    """隔幀 None：比例 > 0.3 但每段都 < pause_sec ⇒ 照樣走完狀態，判 low_confidence。"""
    seq = curl_sequence(1, 30, 50, 170, 3.0)
    seq = [(t, None if (i % 2 == 0 and 40 < i < 120) else v) for i, (t, v) in enumerate(seq)]
    _, _, events = run("bicep_curl", seq)
    assert [e.reject_reason for e in events] == ["low_confidence"]


def test_min_frames_blocks_two_frame_dip():
    """hysteresis：只有 2 幀 < mid 不進 ATTEMPT。"""
    rules = load_exercise("bicep_curl", EX)
    rc = RepCounter(rules)
    for i, v in enumerate([170, 170, 100, 100, 170, 170]):
        rc.update(i / 30, v, "right", {})
        assert rc.state == "TOP"
