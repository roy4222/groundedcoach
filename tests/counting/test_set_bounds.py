"""ROY-687 D2d 步驟 3：計次界線（SetBoundary）。

驗收對照：8 先紅後綠（彎腰拿起＋5 下＋彎腰放下：把關關掉 7 下、打開 5 下，頭尾 outside_set）。
「紅」的那一次：test_pickup_and_putdown_are_outside_set 用 rep_gates=[] 跑（見 test_gate_off_counts_seven）。
9（9 支 CC BY 片不誤殺）、10（固定測試片）要真影片，結果在 PR；固定測試片見 tests/vision/test_fixed_clip.py。
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from groundedcoach.counting import set_bounds
from groundedcoach.counting.set_bounds import SetBoundary
from groundedcoach.errors import GCError
from groundedcoach.exercises import load_plugin
from tests.fixtures.counting.d2d_poses import bend_rep, curls, hold, run_frames, sequence

PICKUP_SET = sequence(bend_rep(), hold(0.5), curls(5), hold(0.5), bend_rep())


def _counted(res) -> list[bool]:
    return [r["counted"] for r in res.session["reps"]]


# ---------------------------------------------------------------- 8. 彎腰拿放不算一下


def test_gate_off_counts_seven():
    """把關關掉：只看手肘角度，彎腰拿起、放下也各算一下（12/10 的錯）。"""
    res = run_frames(PICKUP_SET, rep_gates=[])
    assert _counted(res) == [True] * 7


def test_pickup_and_putdown_are_outside_set():
    res = run_frames(PICKUP_SET)
    reps = res.session["reps"]
    assert _counted(res) == [False, True, True, True, True, True, False]
    assert res.session["summary"]["reps_counted"] == 5
    for r in (reps[0], reps[-1]):
        assert r["reject_reason"] == "outside_set"
        assert r["flags"][0] == "outside_set"  # 退件原因照期中放在 flags 最前面
        assert all(c["rule_id"] != "outside_set" for c in r["rule_checks"])  # rule_checks 只有規則
    sb = res.session["set_bounds"]
    assert sb == {
        "t_start": reps[1]["t_start"],
        "t_end": reps[5]["t_end"],
        "method": "shoulder_travel_in_rep",
        "basis": "proposed",
    }


def test_live_mode_same_decision():
    """即時模式（source.type=live）一樣：每一下自己量，不用等基準、不用回頭補判。"""
    res = run_frames(PICKUP_SET, source_type="live")
    assert _counted(res) == [False, True, True, True, True, True, False]


def test_moving_camera_is_not_bending():
    """剪接片的運鏡：整個人在畫面上一起往下移 0.15（＞0.5 個上臂長），肩相對髖不動 ⇒ 照算。"""
    frames = curls(3)
    moving = [replace(f, cam_dy=0.15 * i / len(frames)) for i, f in enumerate(frames)]
    res = run_frames(sequence(moving))
    assert _counted(res) == [True, True, True]


def test_close_camera_uses_shoulder_alone():
    """近拍、髖在畫面外 ⇒ 只量肩高（手機固定）；彎舉時肩膀不動 ⇒ 照算。"""
    res = run_frames(sequence(curls(5, close=True)))
    assert _counted(res) == [True] * 5


def test_travel_numbers():
    """移動量的數字：彎腰那兩下超過門檻（0.5 個上臂長）、彎舉 0、有髖就拿髖當參考。

    一下的視窗從手肘離開頂端才開始，只涵蓋彎腰的中段，所以不到整個彎腰的 1.25 個上臂長。
    """
    gate = SetBoundary(shift=0.5, conf_min=0.3, enabled=True)
    seen: list = []
    orig = gate.review

    def spy(event, ctx):
        out = orig(event, ctx)
        seen.append(gate.travel(event))
        return out

    gate.review = spy  # type: ignore[method-assign]
    run_frames(PICKUP_SET, rep_gates=[gate], observers=[])
    travel = [t / arm for t, arm, _ in seen]
    assert all(hip for _, _, hip in seen)
    assert travel[0] > 0.6 and travel[-1] > 0.6
    assert max(travel[1:-1]) < 0.01


# ---------------------------------------------------------------- 動作外掛、設定


def test_squat_plugin_turns_it_off():
    """深蹲每一下肩膀本來就會大幅上下：外掛寫 SET_BOUNDARY = None ⇒ 不把關，set_bounds 是 null。"""
    assert load_plugin("squat").set_boundary is None
    assert load_plugin("bicep_curl").set_boundary == set_bounds.METHOD

    class Ctx:
        exercise = "squat"
        settings = None
        rules = None
        pose_conf_min = 0.3

    gate = SetBoundary(Ctx())
    assert gate.enabled is False
    assert gate.finish() == {"set_bounds": None}


def test_no_counted_reps_gives_null_set_bounds():
    res = run_frames(sequence(hold(2.0)))
    assert res.session["set_bounds"] is None


def test_shoulder_shift_env(monkeypatch):
    monkeypatch.setenv("GC_SET_SHOULDER_SHIFT", "0")
    with pytest.raises(GCError, match="GC_SET_SHOULDER_SHIFT"):
        set_bounds.shoulder_shift()
    monkeypatch.setenv("GC_SET_SHOULDER_SHIFT", "3")  # 門檻放很寬 ⇒ 彎腰也照算
    assert _counted(run_frames(PICKUP_SET)) == [True] * 7


def test_bad_set_boundary_in_plugin_is_an_error(tmp_path):
    import shutil

    from groundedcoach.config import Settings

    src = Settings().exercises_dir / "bicep_curl"
    shutil.copytree(src, tmp_path / "bicep_curl")
    f = tmp_path / "bicep_curl" / "features.py"
    f.write_text(f.read_text(encoding="utf-8") + '\nSET_BOUNDARY = "hips"\n', encoding="utf-8")
    with pytest.raises(GCError, match="SET_BOUNDARY"):
        load_plugin("bicep_curl", tmp_path)
