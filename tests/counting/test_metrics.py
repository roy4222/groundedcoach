"""D13 步驟 2：節奏、幅度、速度、左右差、速度衰退、和第一下比；每個指標都測看不到的情況。

全部用合成序列。外掛用 exercises.load_plugin 載入的真外掛（D2c），指標只讀它的 concentric：
彎舉收縮時肘角變小、深蹲收縮時膝角變大。
"""

from __future__ import annotations

import dataclasses
import json
import math
import random
from types import SimpleNamespace

import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_metrics import compute_rep_metrics, fill_from_history
from groundedcoach.counting.rep_metrics.velocity import median_filter
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.set_metrics import SetMetricsObserver
from groundedcoach.counting.state_machine import RepCounter, RepEvent
from groundedcoach.exercises import load_plugin
from groundedcoach.schema import KP, FramePose
from tests.fixtures.counting.synth import feats_for

FPS = 30
ONE_FRAME = 1.0 / FPS
CURL = load_plugin("bicep_curl", EXERCISES_DIR)
SQUAT = load_plugin("squat", EXERCISES_DIR)
PRESS = SimpleNamespace(concentric="increasing")  # 肩推外掛還沒有（ROY-613）；推上去時肘角變大


@pytest.fixture
def curl_rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _ease(a: float, b: float, n: int) -> list[float]:
    """a → b 的餘弦過渡，n 段（n+1 點，含頭尾）。"""
    return [a + (b - a) * (1 - math.cos(math.pi * k / n)) / 2 for k in range(n + 1)]


def _linear(a: float, b: float, deg_per_sec: float) -> list[float]:
    n = round(abs(b - a) / deg_per_sec * FPS)
    return [a + (b - a) * k / n for k in range(n + 1)]


def _rep(first: list[float], second: list[float]) -> list[float]:
    return first + second[1:]  # 轉折點只留一次


def _window(values, side="right", t0=0.0, other=None):
    """values[i] 是 side 那側的計次角度（None＝關節信心低於門檻，看不到）；other 是另一側。"""
    o = "left" if side == "right" else "right"
    w = []
    for i, v in enumerate(values):
        f = feats_for("bicep_curl", v, side)
        if other is not None:
            f[f"elbow_angle_{o}"] = other[i]
        w.append((round(t0 + i / FPS, 6), f))
    return w


def _metrics(values, rules, view="side", plugin=CURL, **kw):
    return compute_rep_metrics(_window(values, **kw), "right", rules, plugin, view)


def _rows(rule_values: list[list[float | None]], rules, view="side", counted=None):
    """每一下一個角度序列 → build_rep_row 的 rep row 清單（時間接續）。"""
    rows, t = [], 0.0
    for i, vals in enumerate(rule_values):
        w = _window(vals, t0=t)
        ok = True if counted is None else counted[i]
        ev = RepEvent(i + 1, w[0][0], w[-1][0], ok, None if ok else "low_confidence", "right", w)
        row = build_rep_row(ev, rules, "bicep_curl", view, 0.9)
        fill_from_history(row, rows)  # 和逐幀核心同一個順序
        rows.append(row)
        t = w[-1][0] + ONE_FRAME
    return rows


def _observe(rows, rules):
    obs = SetMetricsObserver(rules)
    for r in rows:
        obs.on_rep(None, r)
    out = obs.finish()
    return out, {m["key"]: m["null_reason"] for m in out["metrics_meta"]}


# ---- 驗收 7：節奏（收縮 1.0 秒、下放 2.0 秒，誤差 ≤ 一幀）----


def test_tempo_curl_1s_up_2s_down(curl_rules):
    vals = _rep(_ease(170, 40, round(1.0 * FPS)), _ease(40, 170, round(2.0 * FPS)))
    m, _ = _metrics(vals, curl_rules)
    print(f"AC7 curl tempo_concentric_sec={m['tempo_concentric_sec']} "
          f"tempo_eccentric_sec={m['tempo_eccentric_sec']}")  # fmt: skip
    assert abs(m["tempo_concentric_sec"] - 1.0) <= ONE_FRAME
    assert abs(m["tempo_eccentric_sec"] - 2.0) <= ONE_FRAME


def test_tempo_reads_plugin_concentric_and_direction(curl_rules):
    # 深蹲：膝角先變小（下蹲＝離心 2 秒）再變大（站起＝收縮 1 秒）
    squat_vals = _rep(_ease(170, 80, 2 * FPS), _ease(80, 170, 1 * FPS))
    m, _ = _metrics(squat_vals, curl_rules, plugin=SQUAT)
    print(f"AC7 squat concentric={m['tempo_concentric_sec']} eccentric={m['tempo_eccentric_sec']}")
    assert abs(m["tempo_concentric_sec"] - 1.0) <= ONE_FRAME
    assert abs(m["tempo_eccentric_sec"] - 2.0) <= ONE_FRAME
    # 先上後下（up_then_down，D2c 步驟 2）：肩推推上去 1 秒、放下 2 秒
    up_down = dataclasses.replace(
        curl_rules, counter={**curl_rules.counter, "direction": "up_then_down"}
    )
    press_vals = _rep(_ease(30, 170, 1 * FPS), _ease(170, 30, 2 * FPS))
    m, _ = _metrics(press_vals, up_down, plugin=PRESS)
    print(f"AC7 press concentric={m['tempo_concentric_sec']} eccentric={m['tempo_eccentric_sec']}")
    assert abs(m["tempo_concentric_sec"] - 1.0) <= ONE_FRAME
    assert abs(m["tempo_eccentric_sec"] - 2.0) <= ONE_FRAME


def test_tempo_splits_a_flat_bottom_in_the_middle(curl_rules):
    """平滑後谷底常有幾幀同值（假姿勢實測 3 幀 40.4°）：停在頂點的時間兩段各半，對稱動作量成對稱。"""
    down, up = _ease(170, 40, FPS), _ease(40, 170, FPS)
    vals = down + [40.0, 40.0] + up[1:]  # 谷底 3 幀同值
    m, _ = _metrics(vals, curl_rules)
    print(f"AC7 flat bottom concentric={m['tempo_concentric_sec']} "
          f"eccentric={m['tempo_eccentric_sec']}")  # fmt: skip
    assert (
        m["tempo_concentric_sec"]
        == m["tempo_eccentric_sec"]
        == pytest.approx(1 + ONE_FRAME, abs=0.001)
    )  # 輸出取 3 位小數


def test_tempo_through_rep_counter_keeps_the_1_to_2_ratio(curl_rules):
    """經過真的計次狀態機：視窗從角度剛離開上門檻（150°）才開始，所以兩段都少了門檻以上那一截；
    兩段都量到同一個角度，比例仍是 1:2（不會因為計次確認多收的幾幀而偏）。"""
    one = _rep(_ease(170, 40, 1 * FPS), _ease(40, 170, 2 * FPS))
    vals = [170.0] * FPS + one * 4 + [170.0] * FPS
    rc = RepCounter(curl_rules)
    rows = []
    for i, v in enumerate(vals):
        ev = rc.update(i / FPS, v, "right", feats_for("bicep_curl", v))
        if ev:
            rows.append(build_rep_row(ev, curl_rules, "bicep_curl", "side", 0.9))
    assert len(rows) == 4
    for r in rows:
        con, ecc = r.metrics["tempo_concentric_sec"], r.metrics["tempo_eccentric_sec"]
        print(f"AC7 via RepCounter rep {r.rep}: concentric={con} eccentric={ecc} "
              f"window={r.t_end - r.t_start:.3f}")  # fmt: skip
        assert 0.6 < con < 1.0 and abs(ecc - 2 * con) <= ONE_FRAME


# ---- 驗收 8：幅度 ----


def test_rom_40_to_170(curl_rules):
    vals = _rep(_ease(170, 40, 40), _ease(40, 170, 50))
    m, _ = _metrics(vals, curl_rules)
    print(f"AC8 rom_deg={m['rom_deg']}")
    assert abs(m["rom_deg"] - 130) <= 2


# ---- 驗收 9：速度（等速段每秒 100 度）----


def test_peak_velocity_constant_100_deg_s(curl_rules):
    # 收縮段每秒 100 度；離心段每秒 150 度（比較快，但不算進收縮段的峰值）
    vals = _rep(_linear(170, 40, 100), _linear(40, 170, 150))
    m, _ = _metrics(vals, curl_rules)
    print(f"AC9 peak_velocity_deg_s={m['peak_velocity_deg_s']}")
    assert abs(m["peak_velocity_deg_s"] - 100) <= 5


def test_peak_velocity_ignores_single_frame_spike(curl_rules):
    vals = _rep(_linear(170, 40, 100), _linear(40, 170, 150))
    vals[10] -= 30  # 單幀跳點：原始差分會到每秒 1000 度
    m, _ = _metrics(vals, curl_rules)
    print(f"AC9 with 1-frame spike peak_velocity_deg_s={m['peak_velocity_deg_s']}")
    assert abs(m["peak_velocity_deg_s"] - 100) <= 5


def test_median_filter_edges():
    assert median_filter([1.0, 9.0, 1.0, 1.0]) == [1.0, 1.0, 1.0, 1.0]
    assert median_filter([5.0, 5.0]) == [5.0, 5.0]


# ---- 驗收 10：左右差（只在正面算）----


def test_lr_diff_front_20_deg_and_side_is_null(curl_rules):
    right = _rep(_ease(170, 40, 40), _ease(40, 170, 50))  # 幅度 130
    left = _rep(_ease(170, 60, 40), _ease(60, 170, 50))  # 幅度 110
    m, r = _metrics(right, curl_rules, view="front", other=left)
    print(f"AC10 front lr_diff_deg={m['lr_diff_deg']}")
    assert abs(m["lr_diff_deg"] - 20) <= 2
    m, r = _metrics(right, curl_rules, view="side", other=left)
    print(f"AC10 side lr_diff_deg={m['lr_diff_deg']} reason={r.get('lr_diff_deg')}")
    assert m["lr_diff_deg"] is None and r["lr_diff_deg"] == "view_not_front"


def _counted_rows(frames, rules, view):
    """frames＝[(左肘角, 右肘角)]，30 fps；經過 counter_feature（side_policy min）與 RepCounter。"""
    rc = RepCounter(rules)
    rows = []
    for i, (left, right) in enumerate(frames):
        f = feats_for("bicep_curl", left, "left", elbow_angle_right=right)
        for j in ("shoulder", "elbow", "wrist", "hip"):
            f[f"conf_right_{j}"] = 0.9
        value, side = counter_feature(f, rules)
        ev = rc.update(i / FPS, value, side, f)
        if ev:
            row = build_rep_row(ev, rules, "bicep_curl", view, 0.9)
            fill_from_history(row, rows)  # 和逐幀核心同一個順序
            rows.append(row)
    return rows


def test_rom_does_not_depend_on_lowering_speed(curl_rules):
    """審查 r1 必修 1：同一個 40°–170° 的動作只改下放秒數，經過真的計次後幅度要一樣。

    計次視窗結尾多收了確認用的幾幀，角度已回到 exit 門檻以上；放得越快、那幾幀轉越多。
    幅度要和節奏用同一段（split_at_turn），不能取整個視窗的最大減最小。"""
    roms = {}
    for down_sec in (1.0, 1.5, 2.0):
        one = _rep(_ease(170, 40, FPS), _ease(40, 170, round(down_sec * FPS)))
        vals = [170.0] * FPS + one + [170.0] * FPS
        rows = _counted_rows([(v, 170.0) for v in vals], curl_rules, "side")
        assert len(rows) == 1
        roms[down_sec] = rows[0].metrics["rom_deg"]
    print(f"r1 must-fix 1: rom_deg by lowering seconds {roms}")
    assert max(roms.values()) - min(roms.values()) <= 0.01


def _together(right_bottom: float, right_lag: int = 0, reps: int = 2):
    """兩手一起做：左手彎到 40°、右手彎到 right_bottom，各 1 秒舉、1 秒放；右手可以晚幾幀。"""
    left, right = [], []
    for _ in range(reps):
        left += _rep(_ease(170, 40, FPS), _ease(40, 170, FPS)) + [170.0] * 10
        right += _rep(_ease(170, right_bottom, FPS), _ease(right_bottom, 170, FPS)) + [170.0] * 10
    right = ([170.0] * right_lag + right)[: len(left)]
    lead = [(170.0, 170.0)] * FPS
    return lead + list(zip(left, right, strict=True)) + lead


@pytest.mark.parametrize(
    ("right_bottom", "lag", "want"),
    [(60.0, 0, 20.0), (80.0, 0, 40.0), (105.0, 0, 65.0), (40.0, 3, 0.0)],  # 105°：剛過開始線 110°
)
def test_lr_diff_together_through_rep_counter(curl_rules, right_bottom, lag, want):
    """審查 r2 必修：兩手一起做時，同一個視窗裡兩手都比，而且要用同一個基準。

    - 右手只彎到 80°（沒過 enter 70°）也算有做：判斷看另一手有沒有離開休息區（exit 門檻）。
    - 右手晚幾幀不能量出左右差：兩手各自從視窗第一幀的角度量起，上端就不一樣。"""
    rows = _counted_rows(_together(right_bottom, lag), curl_rules, "front")
    _observe(rows, curl_rules)
    got = [(r.side, r.metrics["lr_diff_deg"], r.metric_reasons.get("lr_diff_deg")) for r in rows]
    print(f"r2 must-fix: together right {right_bottom}° lag {lag} -> {got}")
    assert len(rows) == 2
    for r in rows:
        assert r.metrics["lr_diff_deg"] is not None, r.metric_reasons
        assert abs(r.metrics["lr_diff_deg"] - want) <= 2, r.rep


def _alternating(left_bottom: float, right_bottom: float, pairs: int = 2, idle=None):
    """交替式彎舉：左手做一下時右手垂著，再換右手。每側每秒 100 度等速。

    idle(k, n)＝垂著那手在這一下第 k 幀（共 n 幀，n // 2 是做的那手的谷底）的角度；預設 170°。"""
    idle = idle or (lambda k, n: 170.0)
    frames = [(170.0, 170.0)] * FPS
    for _ in range(pairs):
        for bottom, arm in ((left_bottom, 0), (right_bottom, 1)):
            vals = _rep(_linear(170, bottom, 100), _linear(bottom, 170, 100))
            for k, v in enumerate(vals):
                rest = idle(k, len(vals))
                frames.append((v, rest) if arm == 0 else (rest, v))
            frames += [(170.0, 170.0)] * 10
    return frames + [(170.0, 170.0)] * FPS


@pytest.mark.parametrize(("right_bottom", "want"), [(40.0, 0.0), (60.0, 20.0)])
def test_lr_diff_alternating_compares_with_the_other_arms_last_rep(curl_rules, right_bottom, want):
    """審查 r1 必修 2：交替式時同一個視窗裡只有一手在動，要拿另一側最近一下的幅度來比。"""
    rows = _counted_rows(_alternating(40.0, right_bottom), curl_rules, "front")
    _, reasons = _observe(rows, curl_rules)
    got = [(r.side, r.metrics["rom_deg"], r.metrics["lr_diff_deg"]) for r in rows]
    print(f"r1 must-fix 2: right bottom {right_bottom} -> (side, rom_deg, lr_diff_deg) {got}")
    assert [r.side for r in rows] == ["left", "right", "left", "right"]
    assert rows[0].metrics["lr_diff_deg"] is None  # 第一下：另一側還沒有做過
    assert rows[0].metric_reasons["lr_diff_deg"] == "too_few_reps"
    for r in rows[1:]:
        assert abs(r.metrics["lr_diff_deg"] - want) <= 2, r.rep


# ---- 審查 r3／顧問建議：交替式時垂著那手的雜訊（顧問測試清單 #1–#13 見檔尾）----


def _assert_alternating_pairs(rows, want: float, tag: str) -> None:
    got = [(r.side, r.metrics["lr_diff_deg"], r.metric_reasons.get("lr_diff_deg")) for r in rows]
    print(f"{tag} -> (side, lr_diff_deg, reason) {got}")
    assert [r.side for r in rows] == ["left", "right", "left", "right"]
    assert rows[0].metrics["lr_diff_deg"] is None
    assert rows[0].metric_reasons["lr_diff_deg"] == "too_few_reps"  # 第一下：另一側還沒做過
    for r in rows[1:]:
        assert abs(r.metrics["lr_diff_deg"] - want) <= 2, r.rep


@pytest.mark.parametrize(
    ("tag", "idle"),
    [
        ("#2 one frame 140", lambda k, n: 140.0 if k == n // 2 else 170.0),
        ("#2 three frames 148 at 160", lambda k, n: 148.0 if abs(k - n // 2) <= 1 else 160.0),
    ],
)
def test_lr_diff_alternating_idle_arm_dips(curl_rules, tag, idle):
    """#2：交替式，垂著那手在做的那手到底時掉到 exit（150°）以下 → 和乾淨的交替式一樣。"""
    rows = _counted_rows(_alternating(40.0, 40.0, idle=idle), curl_rules, "front")
    _observe(rows, curl_rules)
    _assert_alternating_pairs(rows, 0.0, tag)


def test_lr_diff_alternating_idle_arm_noise(curl_rules):
    """#3：交替式，垂著那手每幀亂跳 160±15°（145–175），有幾幀掉到 exit（150°）以下 → 和乾淨的交替式一樣。"""
    rng = random.Random(671)
    idle_vals: list[float] = []

    def idle(k, n):
        idle_vals.append(160.0 + rng.uniform(-15.0, 15.0))
        return idle_vals[-1]

    frames = _alternating(40.0, 40.0, idle=idle)
    print(
        f"#3 idle arm: min {min(idle_vals):.1f}, below 150° in {sum(v < 150 for v in idle_vals)} frames"
    )
    assert min(idle_vals) < 150 < max(idle_vals)  # 前提：雜訊真的越過 exit 門檻
    assert min(idle_vals) > 110  # 而且都還在計次的「開始一下」線（mid）以上：這手確實沒在做
    rows = _counted_rows(frames, curl_rules, "front")
    _observe(rows, curl_rules)
    _assert_alternating_pairs(rows, 0.0, "#3 idle 160±15")


def test_lr_diff_alternating_overlap_is_too_few_reps(curl_rules):
    """#4：交替式、兩手重疊：左手回到 150° 時，右手已經降到 100° → 左手這一下 too_few_reps。

    左手到底（t*）時右手還垂著；只看 t* 附近，不會被視窗尾端右手已經開始做騙到。"""
    left = _rep(_ease(170, 40, FPS), _ease(40, 170, FPS))
    k150 = next(i for i in range(FPS, len(left)) if left[i] >= 150)  # 左手回到 150° 的那一幀
    start = k150 - 15  # 右手從這裡開始放，每幀 -70/15 度，到 k150 時正好 100°
    right = [
        170.0 if i < start else max(170.0 - (i - start) * 70.0 / 15, 60.0) for i in range(len(left))
    ]
    m, r = _metrics(left, curl_rules, view="front", other=right)
    print(f"#4 overlap: right at left's 150° = {right[k150]:.1f}; lr_diff_deg={m['lr_diff_deg']} "
          f"reason={r.get('lr_diff_deg')}")  # fmt: skip
    assert abs(right[k150] - 100.0) < 1e-6
    assert m["lr_diff_deg"] is None and r["lr_diff_deg"] == "too_few_reps"


# ---- 驗收 11：速度衰退 ----


def _speed_reps(speeds):
    return [_rep(_linear(170, 40, s), _linear(40, 170, 150)) for s in speeds]


def test_velocity_loss_30_pct_over_8_reps(curl_rules):
    speeds = [100 - 30 * k / 7 for k in range(8)]  # 100 → 70，首尾差 30%
    reps = _speed_reps(speeds)
    rows = _rows(reps, curl_rules)
    out, _ = _observe(rows, curl_rules)
    print("AC11 peak_velocity_deg_s per rep:", [r.metrics["peak_velocity_deg_s"] for r in rows])
    print(f"AC11 velocity_loss_pct={out['set_metrics']['velocity_loss_pct']}")
    assert abs(out["set_metrics"]["velocity_loss_pct"] - 30) <= 3
    want_mean = sum((len(v) - 1) / FPS for v in reps) / len(reps)  # 每下的幀數 → 秒數
    print(f"AC11 mean_rep_sec={out['set_metrics']['mean_rep_sec']} (want {want_mean:.3f})")
    assert abs(out["set_metrics"]["mean_rep_sec"] - want_mean) <= ONE_FRAME


def test_velocity_loss_too_few_reps(curl_rules):
    rows = _rows(_speed_reps([100, 80]), curl_rules)
    out, reasons = _observe(rows, curl_rules)
    print(f"AC11 2 reps velocity_loss_pct={out['set_metrics']['velocity_loss_pct']} "
          f"reason={reasons['velocity_loss_pct']}")  # fmt: skip
    assert out["set_metrics"]["velocity_loss_pct"] is None
    assert reasons["velocity_loss_pct"] == "too_few_reps"


def test_velocity_loss_uses_fastest_rep_when_first_is_slow(curl_rules):
    """第一下不是最快（暖身、起手慢）：基準是最快那一下，不是第一下 → 不會是負的。

    定義照合約範例 metrics_meta 的說明「Drop in peak speed from the fastest rep to the last rep」
    （contracts/fixtures/session/bicep_curl.json）。100 → 80 掉 20%。"""
    rows = _rows(_speed_reps([70, 100, 90, 80]), curl_rules)
    out, _ = _observe(rows, curl_rules)
    print("fastest peak_velocity_deg_s per rep:", [r.metrics["peak_velocity_deg_s"] for r in rows])
    print(f"fastest velocity_loss_pct={out['set_metrics']['velocity_loss_pct']}")
    assert abs(out["set_metrics"]["velocity_loss_pct"] - 20) <= 3


def test_velocity_loss_live_1213_is_not_negative():
    """PM 第 3 輪：/stream 那組 12 下，第一下 316、最後一下 1017 度每秒 → 舊算法 -221.6%。

    每下峰值速度照 live-20261213T114147-132a 的 session 原值；最快是第 2 下（1134.613）。"""
    from groundedcoach.counting.set_metrics.fatigue import velocity_loss

    peaks = [316.242, 1134.613, 245.075, 510.331, 245.417, 613.125,
             330.082, 167.304, 238.709, 337.016, 398.178, 1017.172]  # fmt: skip
    rows = [{"counted": True, "metrics": {"peak_velocity_deg_s": v}} for v in peaks]
    got = velocity_loss(rows, None)
    print(f"live 1213 velocity_loss_pct={got}")
    assert got == pytest.approx((1134.613 - 1017.172) / 1134.613 * 100)
    assert 0 <= got <= 100


def test_velocity_loss_last_rep_not_moving_up_is_low_confidence():
    """最後一下收縮段的峰值速度不是正的（沒看到往收縮方向動）：量不準，回 null，不出超過 100% 的數。"""
    from groundedcoach.counting.set_metrics.fatigue import velocity_loss

    rows = [{"counted": True, "metrics": {"peak_velocity_deg_s": v}} for v in (100.0, 90.0, -5.0)]
    got = velocity_loss(rows, None)
    print(f"last rep -5 deg/s velocity_loss_pct={got}")
    assert got == (None, "low_confidence")


# ---- 驗收 12：和第一下比 ----


def test_rom_pct_of_first_rep3_is_80(curl_rules):
    # 幅度 130、117、104（第 3 下是第 1 下的 80%）
    reps = [_rep(_ease(170, b, 40), _ease(b, 170, 50)) for b in (40, 53, 66)]
    rows = _rows(reps, curl_rules)
    _observe(rows, curl_rules)
    got = [r.metrics["rom_pct_of_first"] for r in rows]
    print("AC12 rom_deg:", [r.metrics["rom_deg"] for r in rows], "rom_pct_of_first:", got)
    assert got[0] == 100.0
    assert abs(got[2] - 80) <= 2
    vel = [r.metrics["peak_velocity_pct_of_first"] for r in rows]
    print("AC12 peak_velocity_pct_of_first:", vel)
    assert vel[0] == 100.0 and all(v is not None for v in vel)


def test_pct_of_first_uses_first_counted_rep(curl_rules):
    reps = [_rep(_ease(170, b, 40), _ease(b, 170, 50)) for b in (100, 40, 66)]
    rows = _rows(reps, curl_rules, counted=[False, True, True])
    _, reasons = _observe(rows, curl_rules)
    got = [r.metrics["rom_pct_of_first"] for r in rows]
    print("AC12 first rep rejected -> rom_pct_of_first:", got)
    assert got[0] is None and got[1] == 100.0 and abs(got[2] - 80) <= 2
    assert reasons["rom_pct_of_first"] == "too_few_reps"


# ---- 驗收 13：每個指標都有看不到（關節信心低於門檻）的情況 ----


def test_low_confidence_joint_makes_angle_none(curl_rules):
    """前提：關節信心低於 conf_min 時，每幀特徵的計次角度就是 None（_window 用 None 代表它）。"""
    kp = np.zeros((17, 3), dtype=np.float32)
    for name, (y, x) in {"right_shoulder": (0.3, 0.5), "right_elbow": (0.5, 0.5),
                         "right_wrist": (0.5, 0.7), "right_hip": (0.7, 0.5)}.items():  # fmt: skip
        kp[KP[name]] = (y, x, 0.9)
    pose = FramePose(frame_idx=0, t_sec=0.0, keypoints=kp, frame_w=640, frame_h=480)
    conf_min = float(curl_rules.counter["conf_min"])
    assert frame_features(pose, "bicep_curl", conf_min)["elbow_angle_right"] is not None
    kp[KP["right_elbow"], 2] = conf_min - 0.1
    assert frame_features(pose, "bicep_curl", conf_min)["elbow_angle_right"] is None


def _hide(vals: list[float], ratio: float) -> list[float | None]:
    n = round(len(vals) * ratio)
    start = (len(vals) - n) // 2
    return [None if start <= i < start + n else v for i, v in enumerate(vals)]


PER_REP = ("tempo_concentric_sec", "tempo_eccentric_sec", "rom_deg", "peak_velocity_deg_s")


def test_per_rep_metrics_null_when_joint_hidden(curl_rules):
    full = _rep(_ease(170, 40, 30), _ease(40, 170, 60))
    ok, _ = _metrics(_hide(full, 0.2), curl_rules)  # 20% 看不到（≤ max_invisible_ratio 0.3）還算
    assert all(ok[k] is not None for k in PER_REP)
    m, r = _metrics(_hide(full, 0.4), curl_rules)  # 40% 看不到
    print("AC13 40% hidden:", {k: (m[k], r.get(k)) for k in PER_REP})
    for k in PER_REP:
        assert m[k] is None and r[k] == "low_confidence", k
    m, r = _metrics([None] * len(full), curl_rules)
    for k in PER_REP:
        assert m[k] is None and r[k] == "low_confidence", k


def test_lr_diff_null_when_one_side_hidden(curl_rules):
    right = _rep(_ease(170, 40, 40), _ease(40, 170, 50))
    m, r = _metrics(right, curl_rules, view="front", other=[None] * len(right))
    print(f"AC13 lr_diff_deg={m['lr_diff_deg']} reason={r.get('lr_diff_deg')}")
    assert m["lr_diff_deg"] is None and r["lr_diff_deg"] == "low_confidence"


def test_pct_of_first_null_when_rep_hidden(curl_rules):
    full = _rep(_ease(170, 40, 40), _ease(40, 170, 50))
    rows = _rows([full, [None] * len(full), full], curl_rules)
    _, reasons = _observe(rows, curl_rules)
    for k in ("rom_pct_of_first", "peak_velocity_pct_of_first"):
        got = [r.metrics[k] for r in rows]
        print(f"AC13 {k}={got} null_reason={reasons[k]}")
        assert got[0] == 100.0 and got[1] is None and got[2] == pytest.approx(100.0, abs=0.01)
        assert rows[1].metric_reasons[k] == "low_confidence" and reasons[k] == "low_confidence"


def test_set_metrics_null_when_reps_hidden(curl_rules):
    hidden = [None] * 91
    rows = _rows([hidden] * 4, curl_rules)  # 計入 4 下，但每下的速度都看不到
    out, reasons = _observe(rows, curl_rules)
    print(f"AC13 velocity_loss_pct={out['set_metrics']['velocity_loss_pct']} "
          f"reason={reasons['velocity_loss_pct']}")  # fmt: skip
    assert out["set_metrics"]["velocity_loss_pct"] is None
    assert reasons["velocity_loss_pct"] == "low_confidence"
    rows = _rows([hidden] * 4, curl_rules, counted=[False] * 4)  # 每下都因看不到被退
    out, reasons = _observe(rows, curl_rules)
    print(f"AC13 mean_rep_sec={out['set_metrics']['mean_rep_sec']} "
          f"reason={reasons['mean_rep_sec']}")  # fmt: skip
    assert out["set_metrics"]["mean_rep_sec"] is None
    assert reasons["mean_rep_sec"] == "low_confidence"
    out, reasons = _observe([], curl_rules)
    assert reasons["mean_rep_sec"] == "too_few_reps"
    assert reasons["velocity_loss_pct"] == "too_few_reps"


def test_lr_diff_together_other_arm_above_start_line_is_too_few_reps(curl_rules):
    """#8：兩手一起做、右手只彎到 130°（沒越過計次的開始線 110°）→ too_few_reps（寫明的邊界）。

    同步時右手沒有自己的一下，observer 也配不到，整組維持 too_few_reps；不會出一個錯的大數字。"""
    rows = _counted_rows(_together(130.0), curl_rules, "front")
    _, reasons = _observe(rows, curl_rules)
    got = [(r.side, r.metrics["lr_diff_deg"], r.metric_reasons.get("lr_diff_deg")) for r in rows]
    print(f"#8 together right 130° -> {got}")
    assert len(rows) == 2
    assert all(r.metrics["lr_diff_deg"] is None for r in rows)
    assert reasons["lr_diff_deg"] == "too_few_reps"


@pytest.mark.parametrize(
    ("tag", "main_hidden", "other_hidden"),
    [("#9 together, other arm 40% hidden", 0.0, 0.4), ("#10 main arm 40% hidden", 0.4, 0.0)],
)
def test_lr_diff_hidden_arm_is_low_confidence(curl_rules, tag, main_hidden, other_hidden):
    """#9、#10：任一手看不到的幀超過 max_invisible_ratio（0.3）→ low_confidence（分不出是哪一種）。"""
    main = _rep(_ease(170, 40, FPS), _ease(40, 170, FPS))
    other = _rep(_ease(170, 60, FPS), _ease(60, 170, FPS))
    m, r = _metrics(
        _hide(main, main_hidden), curl_rules, view="front", other=_hide(other, other_hidden)
    )
    print(f"{tag}: lr_diff_deg={m['lr_diff_deg']} reason={r.get('lr_diff_deg')}")
    assert m["lr_diff_deg"] is None and r["lr_diff_deg"] == "low_confidence"


# ---- #12：先上後下（up_then_down）跑 #2、#5 的鏡像，結果要和 down_then_up 一樣 ----


@pytest.fixture
def toy_raise(tmp_path):
    """先上後下的假動作：彎舉的規則與特徵複製一份，direction up_then_down、enter 150、exit 60
    （開始線 105°），CONCENTRIC increasing。只放在暫存資料夾。"""
    d = tmp_path / "ex" / "toy_raise"
    d.mkdir(parents=True)
    rules = json.loads((EXERCISES_DIR / "bicep_curl" / "rules.json").read_text("utf-8"))
    rules["exercise"] = "toy_raise"
    rules["counter"].update(direction="up_then_down", enter_threshold=150, exit_threshold=60)
    (d / "rules.json").write_text(json.dumps(rules), "utf-8")
    src = (EXERCISES_DIR / "bicep_curl" / "features.py").read_text("utf-8")
    assert 'CONCENTRIC = "decreasing"' in src
    (d / "features.py").write_text(
        src.replace('CONCENTRIC = "decreasing"', 'CONCENTRIC = "increasing"')
    )
    return load_exercise("toy_raise", d.parent), d.parent


def _mirror(vals):
    """彎舉角度 a → 210 − a：休息 170° → 40°，谷底 40° → 峰頂 170°，垂手掉到 140° → 70°。"""
    return [210.0 - v for v in vals]


def _rows_two_arms(reps, rules, exercises_dir):
    """reps＝[(主側, 左手序列, 右手序列)] → 直接組 RepEvent、build_rep_row（正面），時間接續。

    不經過 counter_feature：side_policy min 對先上後下會挑到垂著的那手（D2c 的範圍，這張不改）。"""
    rows, t = [], 0.0
    for i, (side, left, right) in enumerate(reps):
        w = []
        for k, (lv, rv) in enumerate(zip(left, right, strict=True)):
            f = feats_for("bicep_curl", lv, "left", elbow_angle_right=rv)
            for j in ("shoulder", "elbow", "wrist", "hip"):
                f[f"conf_right_{j}"] = 0.9
            w.append((round(t + k / FPS, 6), f))
        ev = RepEvent(i + 1, w[0][0], w[-1][0], True, None, side, w)
        row = build_rep_row(ev, rules, "toy_raise", "front", 0.9, exercises_dir=exercises_dir)
        fill_from_history(row, rows)  # 和逐幀核心同一個順序
        rows.append(row)
        t = w[-1][0] + ONE_FRAME
    return rows


def test_lr_diff_up_then_down_mirrors(toy_raise):
    rules, ex_dir = toy_raise
    active = _rep(_linear(170, 40, 100), _linear(40, 170, 100))
    idle = [140.0 if k == len(active) // 2 else 170.0 for k in range(len(active))]
    alt = [
        ("left", _mirror(active), _mirror(idle)),
        ("right", _mirror(idle), _mirror(active)),
        ("left", _mirror(active), _mirror(idle)),
        ("right", _mirror(idle), _mirror(active)),
    ]
    rows = _rows_two_arms(alt, rules, ex_dir)
    _observe(rows, rules)
    _assert_alternating_pairs(rows, 0.0, "#12 up_then_down mirror of #2")

    left = _mirror(_rep(_ease(170, 40, FPS), _ease(40, 170, FPS)))
    right = _mirror(_rep(_ease(170, 60, FPS), _ease(60, 170, FPS)))
    rows = _rows_two_arms([("left", left, right)] * 2, rules, ex_dir)
    _observe(rows, rules)
    got = [r.metrics["lr_diff_deg"] for r in rows]
    print(f"#12 up_then_down mirror of #5 -> lr_diff_deg {got}")
    assert all(abs(v - 20.0) <= 2 for v in got)


# ---- 顧問測試清單 #1–#13 對到的測試（審查 r3）----
# #1  交替、乾淨              test_lr_diff_alternating_compares_with_the_other_arms_last_rep
# #2  垂著那手一幀掉到 140°   test_lr_diff_alternating_idle_arm_dips
# #3  垂著那手每幀亂跳        test_lr_diff_alternating_idle_arm_noise
# #4  交替、手有重疊          test_lr_diff_alternating_overlap_is_too_few_reps
# #5–#7 一起做 60°／80°／晚 3 幀  test_lr_diff_together_through_rep_counter
# #8  一起做、右手只到 130°   test_lr_diff_together_other_arm_above_start_line_is_too_few_reps
# #9、#10 看不到              test_lr_diff_hidden_arm_is_low_confidence
# #11 側面                    test_lr_diff_front_20_deg_and_side_is_null
# #12 先上後下的鏡像          test_lr_diff_up_then_down_mirrors
# #13 幅度不隨下放速度變      test_rom_does_not_depend_on_lowering_speed
