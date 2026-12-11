"""ROY-687 D2d 步驟 3：計次界線（SetBoundary）。

驗收對照：8 先紅後綠（彎腰拿起＋5 下＋彎腰放下：把關關掉 7 下、打開 5 下，頭尾 outside_set）。
「紅」的那一次：`GC_SET_SHOULDER_SHIFT=100`（等於關掉）跑 test_pickup_and_putdown_are_outside_set；
test_gate_off_counts_seven 是同一支序列不掛把關的結果（7 下）。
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
        "method": "shoulder_travel_and_height",
        "basis": "proposed",
    }


def test_pct_of_first_recomputed_after_finalize():
    """上傳模式回頭補判把第一下（拿啞鈴）退掉後，「和第一下比」的指標要改以第一個還算數的下為分母。

    拿啞鈴那下比較快（1 秒），沒重算的話第 2 下的 peak_velocity_pct_of_first 會是 51 左右（審查 r1）。
    """
    res = run_frames(sequence(bend_rep(1.0), hold(0.5), curls(5), hold(0.5), bend_rep()))
    reps = res.session["reps"]
    assert _counted(res) == [False, True, True, True, True, True, False]
    first = reps[1]["metrics"]
    assert first["peak_velocity_pct_of_first"] == 100.0
    assert first["rom_pct_of_first"] == 100.0
    for r in reps[2:6]:  # 5 下一模一樣 ⇒ 都是 100
        assert r["metrics"]["peak_velocity_pct_of_first"] == 100.0, r["rep"]


def test_live_mode_judges_when_baseline_exists():
    """即時模式：一下做完當下判；前 3 下還沒有基準，先算、之後不改（開頭拿啞鈴那下照算）。"""
    res = run_frames(PICKUP_SET, source_type="live")
    assert _counted(res) == [True, True, True, True, True, True, False]
    assert res.session["reps"][-1]["reject_reason"] == "outside_set"


def test_camera_move_is_not_bending():
    """剪接片的運鏡：第 3 下時整個人在畫面上往下移 0.15（1.25 個上臂長），之後停在新位置。

    那一下肩膀移動很多，但肩高中位數在整組中間（不遠離基準）⇒ 照算。只看移動量會誤殺它。
    """
    frames, n = [], len(curls(1))
    for k, f in enumerate(curls(5)):
        rep, i = divmod(k, n)
        dy = 0.0 if rep < 2 else (0.15 * i / n if rep == 2 else 0.15)
        frames.append(replace(f, cam_dy=dy))
    res = run_frames(sequence(frames))
    assert _counted(res) == [True] * 5


def test_skeleton_glitch_is_not_bending():
    """近拍時模型在彎舉最高點把整個骨架放錯位置（固定測試片 full 實測）：每下有 0.4 秒肩點往下跳 0.3。

    移動量很大，但只占一下的一小段，肩高中位數不變 ⇒ 照算。
    """
    frames, n = [], len(curls(1))
    for k, f in enumerate(curls(5, close=True)):
        i = k % n
        frames.append(replace(f, cam_dy=0.3 if n // 2 - 6 <= i < n // 2 + 6 else 0.0))
    res = run_frames(sequence(frames, close=True))
    assert _counted(res) == [True] * 5


def test_close_camera_uses_shoulder_alone():
    """近拍、髖在畫面外：只量肩膀（不用髖點）；彎舉時肩膀不動 ⇒ 照算。"""
    res = run_frames(sequence(curls(5, close=True), close=True))
    assert _counted(res) == [True] * 5


def test_measure_numbers():
    """量到的數字：彎腰那兩下移動量、偏離都超過門檻 0.5 個上臂長；彎舉兩個都是 0。

    一下的視窗從手肘離開頂端才開始，只涵蓋彎腰的中段，所以不到整個彎腰的 1.25 個上臂長。
    """
    gate = SetBoundary(shift=0.5, conf_min=0.3, enabled=True, live=False)
    run_frames(PICKUP_SET, rep_gates=[gate], observers=[])
    m = {rep: gate._reps[rep] for rep in sorted(gate._reps)}
    base = gate.baseline(list(m))
    assert base is not None
    b_height, b_arm = base
    travel = {r: x.travel / x.arm for r, x in m.items()}
    away = {r: abs(x.height - b_height) / b_arm for r, x in m.items()}
    assert travel[1] > 0.6 and travel[7] > 0.6 and away[1] > 0.5 and away[7] > 0.5
    assert max(travel[r] for r in range(2, 7)) < 0.01
    assert max(away[r] for r in range(2, 7)) < 0.01


# ---------------------------------------------------------------- 動作外掛、設定


def test_squat_plugin_turns_it_off():
    """深蹲每一下肩膀本來就會大幅上下：外掛寫 SET_BOUNDARY = None ⇒ 不把關，set_bounds 是 null。"""
    # 深蹲、高腳杯深蹲：每下肩膀本來就大幅上下；划船：整組彎腰，Mendeley 真影片誤殺 4 下
    for ex in ("squat", "goblet_squat", "bent_over_row"):
        assert load_plugin(ex).set_boundary is None, ex
    for ex in ("bicep_curl", "shoulder_press"):  # 肩推沿用預設，還沒有真影片驗過
        assert load_plugin(ex).set_boundary == set_bounds.METHOD, ex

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
