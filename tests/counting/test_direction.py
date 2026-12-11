"""ROY-679 步驟 2：counter.direction 多 up_then_down（肩推、側平舉這種先變大再變小）。

同一套狀態機：up_then_down 在入口把值和門檻一起取負號。規則檔都是測試自己寫的暫存檔。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from tests.fixtures.counting.synth import curl_sequence

# 角度 30→170→30，5 個循環（前後各 1 秒停在 30）
UP_DOWN = curl_sequence(5, 30, 170, 30, 2.0)


def write_rules(root: Path, name: str = "press_toy", **counter) -> Path:
    data = json.loads((EXERCISES_DIR / "bicep_curl" / "rules.json").read_text(encoding="utf-8"))
    data["exercise"] = name
    data["counter"].update(counter)
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "rules.json").write_text(json.dumps(data), encoding="utf-8")
    return d / "rules.json"


def run(rules: ExerciseRules, seq, mode: str = "hysteresis"):
    rc = RepCounter(rules, mode)
    events = [rc.update(t, v, "right", {}) for t, v in seq]
    return [e for e in events if e is not None]


def counted(events) -> int:
    return sum(e.counted for e in events)


def full_up_down(ev, seq=UP_DOWN) -> bool:
    """這一下有沒有完整的「上去（過 150）再回來（回到 60 以下）」。"""
    value = dict(seq)
    vs = [value[t] for t, _ in ev.window if value[t] is not None]
    peak = vs.index(max(vs))
    return vs[peak] >= 150 and min(vs[peak:]) < 60 and vs[-1] < 60


def test_sequence_shape():
    vals = [v for _, v in UP_DOWN]
    assert vals[0] == 30 and max(vals) == pytest.approx(170) and vals[-1] == 30


def test_up_then_down_counts_five(tmp_path):
    """驗收 6：direction up_then_down、enter 150、exit 60 ⇒ 數到 5。"""
    write_rules(tmp_path, direction="up_then_down", enter_threshold=150, exit_threshold=60)
    events = run(load_exercise("press_toy", tmp_path), UP_DOWN)
    assert counted(events) == 5 and [e.reject_reason for e in events] == [None] * 5
    assert all(full_up_down(e) for e in events)  # 每一下都是完整的上去再回來
    for e in events:  # 同期中彎舉的範圍（test_counting_state_machine.py:test_five_reps_hysteresis）
        assert 1.0 <= e.t_end - e.t_start <= 3.0


@pytest.mark.parametrize(("enter", "exit_"), [(150, 60), (60, 150)])
def test_same_sequence_down_then_up_cuts_reps_wrong(tmp_path, enter, exit_):
    """驗收 7（照實際行為寫）：同一序列用 down_then_up，次數也是 5（每次上升算一下），
    但沒有一下是完整的「上去再回來」：一下在上升途中就結束，下放段被切到下一下。
    票上寫「不是 5」與實測不符，已在票上問 PM。
    """
    write_rules(tmp_path, direction="down_then_up", enter_threshold=enter, exit_threshold=exit_)
    events = run(load_exercise("press_toy", tmp_path), UP_DOWN)
    assert counted(events) == 5
    assert not any(full_up_down(e) for e in events)


@pytest.mark.parametrize("direction", ["up_then_down", "down_then_up"])
def test_single_threshold_runs_in_both_directions(tmp_path, direction):
    """驗收 9：single_threshold 兩個方向都能跑（down_then_up 用鏡像序列 170→30→170）。"""
    if direction == "up_then_down":
        seq, enter, exit_ = UP_DOWN, 150, 60
    else:
        seq, enter, exit_ = curl_sequence(5, 30, 30, 170, 2.0), 60, 150
    write_rules(tmp_path, direction=direction, enter_threshold=enter, exit_threshold=exit_)
    rules = load_exercise("press_toy", tmp_path)
    assert counted(run(rules, seq, "single_threshold")) == 5


@pytest.mark.parametrize(("th", "expect"), [(160, 5), (175, 0)])
def test_up_then_down_single_threshold_value_is_raw_degrees(tmp_path, th, expect):
    """規則檔的 single_threshold 照原本的角度寫；峰值 170，門檻 175 一下都不算。"""
    write_rules(
        tmp_path,
        direction="up_then_down",
        enter_threshold=150,
        exit_threshold=60,
        single_threshold=th,
    )
    rules = load_exercise("press_toy", tmp_path)
    assert counted(run(rules, UP_DOWN, "single_threshold")) == expect


@pytest.mark.parametrize("mode", ["hysteresis", "single_threshold"])
@pytest.mark.parametrize(
    "kw",
    [
        {},
        {"jitter": (110, 120, 6)},  # 下降途中抖動（遲滯、最少幀數）
        {"gap": (2, 0.5)},  # 第 2 下中間看不到 0.5 秒
        {"gap": (3, 2.0)},  # 超過 pause_sec ⇒ paused
    ],
)
def test_up_then_down_is_mirror_of_down_then_up(tmp_path, mode, kw):
    """同一套狀態機：序列與門檻對 110 鏡像後，事件（時間、算不算、拒絕原因）完全一樣。"""
    down = curl_sequence(5, 30, 50, 170, 1.0, **kw)  # 170→50→170；每下 1 秒，含 too_fast 邊界
    up = [(t, None if v is None else 220 - v) for t, v in down]
    write_rules(tmp_path, "d", direction="down_then_up", enter_threshold=70, exit_threshold=150)
    write_rules(tmp_path, "u", direction="up_then_down", enter_threshold=150, exit_threshold=70)
    ev_d = run(load_exercise("d", tmp_path), down, mode)
    ev_u = run(load_exercise("u", tmp_path), up, mode)
    key = [(e.rep_index, e.t_start, e.t_end, e.counted, e.reject_reason, e.side) for e in ev_d]
    assert key == [
        (e.rep_index, e.t_start, e.t_end, e.counted, e.reject_reason, e.side) for e in ev_u
    ]
    assert ev_d  # 有事件才比得出東西


def test_direction_sideways_rejected_at_load(tmp_path):
    """驗收 8：direction 不在可用值 ⇒ 載入時報錯，指出檔名與可用的值。"""
    path = write_rules(tmp_path, direction="sideways")
    with pytest.raises(GCError) as e:
        load_exercise("press_toy", tmp_path)
    msg = str(e.value)
    assert str(path) in msg and "'sideways'" in msg
    assert "down_then_up" in msg and "up_then_down" in msg


def test_up_then_down_thresholds_reversed_rejected(tmp_path):
    """驗收 8：up_then_down 卻 enter 小於 exit（門檻方向寫反）⇒ 報錯。"""
    path = write_rules(tmp_path, direction="up_then_down", enter_threshold=60, exit_threshold=150)
    with pytest.raises(GCError) as e:
        load_exercise("press_toy", tmp_path)
    msg = str(e.value)
    assert str(path) in msg and "enter_threshold" in msg and "up_then_down" in msg


@pytest.mark.parametrize(
    ("key", "where"),
    [("value_by_level", "counter"), ("value_by_level", "form_check"), ("for_level", "form_check")],
)
def test_value_by_level_rejected(tmp_path, key, where):
    """驗收 8：規則檔出現 value_by_level（或草稿的 for_level）⇒ 報錯，訊息說明門檻不因使用者而變。"""
    path = write_rules(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    level = {"beginner": 40, "advanced": 30}
    if where == "counter":
        data["counter"][key] = level
    else:
        data["form_checks"][0][key] = level
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(GCError) as e:
        load_exercise("press_toy", tmp_path)
    msg = str(e.value)
    assert str(path) in msg and key in msg and "same for every user" in msg


def test_counter_rejects_unknown_direction_without_file():
    """直接用 ExerciseRules 建 RepCounter（不經過規則檔）也擋。"""
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    bad = ExerciseRules(
        exercise="x",
        rules_version="0",
        counter={**rules.counter, "direction": "sideways"},
    )
    with pytest.raises(GCError, match="direction"):
        RepCounter(bad)


def test_builtin_exercises_still_down_then_up():
    for name in ("bicep_curl", "squat"):
        assert load_exercise(name, EXERCISES_DIR).counter["direction"] == "down_then_up"
