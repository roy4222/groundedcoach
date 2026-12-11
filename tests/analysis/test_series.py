"""ROY-662 步驟 2：逐幀序列（SeriesObserver）。

驗收 8–11：每幀 17 點＋角度、每下四個階段、angle_meta、track、時間點對得上、單位只有度／秒／0–1。
合成序列走真的分析核心（FrameProcessor＋期中狀態機），姿勢後端照腳本回指定的肘角，不看影像。
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pytest

from groundedcoach import contracts
from groundedcoach.analysis import AnalysisContext, FrameProcessor
from groundedcoach.analysis.frame_processor import OBSERVER_REGISTRY
from groundedcoach.analysis.series import (
    PHASES_CONCENTRIC_FIRST,
    PHASES_ECCENTRIC_FIRST,
    SeriesObserver,
    angle_meta,
    feature_unit,
    first_move_is_concentric,
    rep_phases,
    series_path,
    valid_session_id,
)
from groundedcoach.config import Settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.exercises import load_plugin
from groundedcoach.schema import KEYPOINT_NAMES, KP, FramePose
from groundedcoach.vision.fake_pose import curl_keypoints

FPS = 30.0
SERIES_PY = Path(__file__).resolve().parents[2] / "src/groundedcoach/analysis/series.py"


class ScriptedBackend:
    """照腳本回肘角的姿勢後端：第 i 幀的肘角＝angles[i]（兩手一樣）。正方形畫面，角度不變形。"""

    conf_min = 0.3
    view_thresholds = None

    def __init__(self, angles, *, shift=(0.0, 0.0), wrist_score=None):
        self.angles = list(angles)
        self.shift = shift  # 把全部點平移 (dy, dx)：拿來造超出 0–1 的點
        self.wrist_score = wrist_score

    def process(self, rgb, frame_idx, t_sec) -> FramePose:
        kp = curl_keypoints(self.angles[min(frame_idx, len(self.angles) - 1)]).copy()
        kp[:, 0] += self.shift[0]
        kp[:, 1] += self.shift[1]
        if self.wrist_score is not None:
            kp[KP["left_wrist"], 2] = kp[KP["right_wrist"], 2] = self.wrist_score
        return FramePose(frame_idx, t_sec, kp, frame_w=192, frame_h=192)

    def meta(self) -> dict:
        return {"pose": "scripted", "onnx": None, "threads": 1}

    def close(self) -> None:
        pass


# 合成序列的設定值：每下收縮（出力）1.0 秒、下放 2.0 秒；肘角 170° ↔ 40°，等速
REST, PEAK = 170.0, 40.0
ASCENT_SEC, DESCENT_SEC = 1.0, 2.0
LEAD_SEC, GAP_SEC = 1.0, 0.5
N_REPS = 3


def curl_script() -> tuple[list[float], list[float]]:
    """回 (每幀肘角, 每下動作開始的秒數)。"""
    n_up, n_down = round(ASCENT_SEC * FPS), round(DESCENT_SEC * FPS)
    angles = [REST] * round(LEAD_SEC * FPS)
    starts = []
    for _ in range(N_REPS):
        starts.append(len(angles) / FPS)
        angles += [REST - (REST - PEAK) * k / n_up for k in range(n_up)]
        angles += [PEAK + (REST - PEAK) * j / n_down for j in range(n_down)]
        angles += [REST] * round(GAP_SEC * FPS)
    angles += [REST] * round(LEAD_SEC * FPS)
    return angles, starts


def run_series(tmp_path, angles, exercise="bicep_curl", **backend_kw):
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    rules = load_exercise(exercise, settings.exercises_dir)
    ctx = AnalysisContext(
        session_id="t-series-0001",
        exercise=exercise,
        rules=rules,
        counter_mode="hysteresis",
        fps=FPS,
        settings=settings,
    )
    obs = SeriesObserver(ctx)
    proc = FrameProcessor(
        exercise,
        rules,
        ScriptedBackend(angles, **backend_kw),
        "hysteresis",
        [obs],
        [],
        session_id=ctx.session_id,
        exercises_dir=settings.exercises_dir,
    )
    rgb = np.zeros((4, 4, 3), np.uint8)
    for i in range(len(angles)):
        proc.push(rgb, i, i / FPS)
    res = proc.finish({"type": "fixture", "path_or_url": None, "license": None}, len(angles) / FPS)
    data = json.loads((settings.runs_dir / res.session["series_ref"]).read_text(encoding="utf-8"))
    return res, data


def refine_problems(s: dict) -> list[str]:
    """合約 Series 的跨欄位規則（Zod refine，JSON Schema 驗不到）照抄成 Python。"""
    out = []
    meta = [a["key"] for a in s["angle_meta"]]
    if len(set(meta)) != len(meta):
        out.append("angle_meta key 重複")
    if s["sample_fps"] > s["fps"]:
        out.append("sample_fps > fps")
    prev = -1.0
    for i, f in enumerate(s["frames"]):
        if f["t_sec"] <= prev:
            out.append(f"frames[{i}].t_sec 沒有遞增")
        prev = f["t_sec"]
        if f["t_sec"] > s["duration_sec"]:
            out.append(f"frames[{i}].t_sec 超過 duration")
        out += [f"frames[{i}].angles.{k} 不在 angle_meta" for k in f["angles"] if k not in meta]
    reps = set()
    for r in s["reps"]:
        if r["rep"] in reps:
            out.append(f"rep {r['rep']} 重複")
        reps.add(r["rep"])
        if r["t_end"] > s["duration_sec"] or r["t_start"] > r["t_end"]:
            out.append(f"rep {r['rep']} 起訖不對")
        names = [p["name"] for p in r["phases"]]
        if len(set(names)) != len(names):
            out.append(f"rep {r['rep']} 階段重複")
        for k, p in enumerate(r["phases"]):
            if not r["t_start"] <= p["t_start"] <= p["t_end"] <= r["t_end"]:
                out.append(f"rep {r['rep']} 階段 {p['name']} 超出這一下")
            if k and p["t_start"] < r["phases"][k - 1]["t_end"]:
                out.append(f"rep {r['rep']} 階段 {p['name']} 和前一段重疊")
        for k, t in list(r["key_times"].items()) + [("t_peak", r.get("t_peak"))]:
            if t is not None and not r["t_start"] <= t <= r["t_end"]:
                out.append(f"rep {r['rep']} {k} 超出這一下")
    t = s["track"]
    if t["available"] == (t["unavailable_reason"] is not None):
        out.append("track.unavailable_reason 和 available 不一致")
    if not t["available"] and (t["points"] or t["rep_times"]):
        out.append("track 不可用卻有資料")
    pts = [p["t_sec"] for p in t["points"]]
    if any(b <= a for a, b in zip(pts, pts[1:], strict=False)):
        out.append("track.points t_sec 沒有遞增")
    if any(p > s["duration_sec"] for p in pts):
        out.append("track.points 超過 duration")
    out += [
        f"track.rep_times rep {r['rep']} 不在 reps" for r in t["rep_times"] if r["rep"] not in reps
    ]
    return out


@pytest.fixture
def curl(tmp_path):
    angles, starts = curl_script()
    res, data = run_series(tmp_path, angles)
    return res, data, starts, len(angles)


# ---------------------------------------------------------------- 8. 序列檔的內容


def test_registry_lists_series_observer():
    assert "groundedcoach.analysis.series:SeriesObserver" in OBSERVER_REGISTRY


def test_series_file_written_next_to_session_and_matches_contract(tmp_path, curl):
    res, data, _, n_frames = curl
    assert res.session["series_ref"] == "sessions/t-series-0001.series.json"
    assert series_path(tmp_path / "runs", "t-series-0001").is_file()
    assert contracts.validate("series", data) == []
    assert refine_problems(data) == []
    assert data["session_id"] == "t-series-0001"
    assert data["keypoint_names"] == list(KEYPOINT_NAMES)
    assert data["fps"] == FPS and data["sample_fps"] == FPS
    assert len(data["frames"]) == n_frames  # 幀數＝分析的幀數
    meta_keys = [a["key"] for a in data["angle_meta"]]
    for f in data["frames"]:
        assert len(f["kp"]) == 17 and all(len(p) == 3 for p in f["kp"])
        assert list(f["angles"]) == meta_keys
    assert [f["frame_idx"] for f in data["frames"]] == list(range(n_frames))


def test_every_rep_has_four_phases_and_matches_session_rows(curl):
    res, data, _, _ = curl
    rows = res.session["reps"]
    assert len(data["reps"]) == len(rows) == N_REPS
    for rep, row in zip(data["reps"], rows, strict=True):
        assert [p["name"] for p in rep["phases"]] == list(PHASES_CONCENTRIC_FIRST)
        assert (rep["rep"], rep["t_start"], rep["t_end"]) == (
            row["rep"],
            row["t_start"],
            row["t_end"],
        )
        assert (rep["side"], rep["counted"]) == (row["side"], row["counted"])
        assert rep["phases"][0]["t_start"] == rep["t_start"]
        assert rep["phases"][-1]["t_end"] == rep["t_end"]


def test_frames_inside_reps_carry_their_phase(curl):
    _, data, _, _ = curl
    for f in data["frames"]:
        inside = [r for r in data["reps"] if r["t_start"] <= f["t_sec"] <= r["t_end"]]
        if inside:
            assert f["phase"] in PHASES_CONCENTRIC_FIRST
        else:
            assert f["phase"] is None
    by_t = {f["t_sec"]: f["phase"] for f in data["frames"]}
    r1 = data["reps"][0]
    assert by_t[r1["t_peak"]] == "top"


def test_angle_meta_comes_from_plugin_angles_meta():
    meta = {a["key"]: a for a in angle_meta(load_plugin("bicep_curl"))}
    for side in ("left", "right"):
        elbow = meta[f"elbow_angle_{side}"]
        assert elbow["marker"] == "①" and elbow["anchor"] == f"{side}_elbow"
        assert elbow["label"] and elbow["unit"] == "deg" and elbow["side"] == side
    assert meta["trunk_tilt"]["side"] is None
    assert all(
        {"key", "label", "unit", "marker", "anchor", "side"} == set(a) for a in meta.values()
    )


def test_angle_meta_without_plugin_meta_is_null_filled():
    """深蹲外掛沒寫 ANGLES_META：計次角度左右兩側＋軀幹傾角，label、marker、anchor 是 null。"""
    meta = angle_meta(load_plugin("squat"))
    assert [a["key"] for a in meta] == ["knee_angle_left", "knee_angle_right", "trunk_tilt"]
    assert all(a["marker"] is None and a["anchor"] is None and a["label"] is None for a in meta)


def test_angle_meta_unit_follows_the_feature():
    """計次值不是角度的動作（側平舉的手肘高度，軀幹長倍數）不能標成度。"""
    assert [feature_unit(k) for k in ("elbow_angle_left", "trunk_tilt", "trunk_swing_deg")] == [
        "deg"
    ] * 3
    assert feature_unit("elbow_height_left") == "torso_len"
    meta = {a["key"]: a["unit"] for a in angle_meta(load_plugin("lateral_raise"))}
    assert meta == {
        "elbow_height_left": "torso_len",
        "elbow_height_right": "torso_len",
        "trunk_tilt": "deg",
    }


def test_lateral_raise_through_the_core_has_four_real_phases(tmp_path):
    """側平舉（計次值是軀幹長倍數，幅度約 0.5）走分析核心：極值範圍不能照「至少 1 度」，
    不然整下都算停在頂點。每下 3 秒、餘弦 0→1→0 ⇒ 第一段 ascent，頂點在每下的中間。"""
    from tests.exercises.test_lateral_raise import H, W, raise_set  # 同一套合成姿勢

    rep_sec, n_reps = 3.0, 3
    frames = raise_set(reps=n_reps, rep_sec=rep_sec, view="front")
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    rules = load_exercise("lateral_raise", settings.exercises_dir)
    ctx = AnalysisContext(
        session_id="t-raise-0001",
        exercise="lateral_raise",
        rules=rules,
        counter_mode="hysteresis",
        fps=FPS,
        settings=settings,
    )

    class Frames:
        conf_min = 0.3
        view_thresholds = None

        def process(self, rgb, frame_idx, t_sec):
            return FramePose(frame_idx, t_sec, frames[frame_idx][1], frame_w=W, frame_h=H)

        def meta(self):
            return {"pose": "scripted", "onnx": None, "threads": 1}

        def close(self):
            pass

    obs = SeriesObserver(ctx)
    proc = FrameProcessor(
        "lateral_raise",
        rules,
        Frames(),
        "hysteresis",
        [obs],
        [],
        session_id=ctx.session_id,
        exercises_dir=settings.exercises_dir,
    )
    rgb = np.zeros((4, 4, 3), np.uint8)
    for i, (t, _) in enumerate(frames):
        proc.push(rgb, i, t)
    res = proc.finish({"type": "fixture", "path_or_url": None, "license": None}, len(frames) / FPS)
    data = json.loads((settings.runs_dir / res.session["series_ref"]).read_text("utf-8"))
    assert len(data["reps"]) == len(res.session["reps"]) == n_reps
    for k, rep in enumerate(data["reps"]):
        names = [p["name"] for p in rep["phases"]]
        dur = {p["name"]: p["t_end"] - p["t_start"] for p in rep["phases"]}
        assert names == list(PHASES_CONCENTRIC_FIRST)
        assert dur["ascent"] > 0.3 and dur["descent"] > 0.3  # 不是整下都停在頂點
        assert dur["top"] < rep_sec / 2
        peak = 1.0 + k * rep_sec + rep_sec / 2  # 前面停 1 秒，每下中間舉到頂
        assert abs(rep["t_peak"] - peak) <= 1 / FPS + 1e-9
    assert {a["key"]: a["unit"] for a in data["angle_meta"]}["elbow_height_left"] == "torso_len"
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


def test_track_follows_one_wrist_in_relative_coords(curl):
    _, data, _, n_frames = curl
    t = data["track"]
    assert t["available"] is True and t["unavailable_reason"] is None and t["source"] == "wrist"
    assert len(t["points"]) == n_frames
    assert all(0 <= p["x"] <= 1 and 0 <= p["y"] <= 1 for p in t["points"])
    assert [r["rep"] for r in t["rep_times"]] == [r["rep"] for r in data["reps"]]
    for r, rt in zip(data["reps"], t["rep_times"], strict=True):
        dur = {p["name"]: p["t_end"] - p["t_start"] for p in r["phases"]}
        assert rt["ascent_sec"] == pytest.approx(dur["ascent"], abs=1e-4)
        assert rt["descent_sec"] == pytest.approx(dur["descent"], abs=1e-4)


def test_track_unavailable_when_wrist_not_visible(tmp_path):
    angles, _ = curl_script()
    _, data = run_series(tmp_path, angles, wrist_score=0.1)  # 手腕看不到 ⇒ 也數不到下
    assert data["track"] == {
        "available": False,
        "source": "wrist",
        "points": [],
        "rep_times": [],
        "unavailable_reason": "wrist_not_visible",
    }
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


def test_track_unavailable_for_exercise_without_wrist(tmp_path):
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    ctx = AnalysisContext("t-squat-0001", "squat", None, "hysteresis", FPS, settings)
    data = SeriesObserver(ctx).build()
    assert data["track"]["available"] is False
    assert data["track"]["unavailable_reason"] == "wrist_not_used_by_exercise"
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


# ---------------------------------------------------------------- 9. 每下的時間點


def test_rep_times_match_synthetic_settings_within_one_frame(curl):
    """設定值：每下從 170° 等速降到 40°（1.0 秒）、再等速升回 170°（2.0 秒）。

    起點、終點照期中狀態機的定義（rules.json：exit 150°、min_frames_in_state 3）由設定值直接算：
      起點＝肘角最後一次還在 exit 以上的時間；頂點＝到 40° 的時間（動作開始＋1.0 秒）；
      回到放鬆區＝升回 exit 的時間；終點＝那之後第 min_frames 幀。
    期望值只用設定值和規則檔的門檻算，不經被測的程式。
    """
    res, data, starts, _ = curl
    c = load_plugin("bicep_curl").rules.counter
    exit_, frame = float(c["exit_threshold"]), 1.0 / FPS
    up_speed, down_speed = (REST - PEAK) / ASCENT_SEC, (REST - PEAK) / DESCENT_SEC
    for rep, s0 in zip(data["reps"], starts, strict=True):
        exp_start = s0 + (REST - exit_) / up_speed
        exp_peak = s0 + ASCENT_SEC
        exp_back = exp_peak + (exit_ - PEAK) / down_speed
        exp_end = exp_back + (int(c["min_frames_in_state"]) - 1) * frame
        ph = {p["name"]: p for p in rep["phases"]}
        assert abs(rep["t_start"] - exp_start) <= frame, (rep["rep"], "start")
        assert abs(rep["t_peak"] - exp_peak) <= frame, (rep["rep"], "peak")
        assert abs(rep["key_times"]["top"] - exp_peak) <= frame
        assert abs(ph["descent"]["t_end"] - exp_back) <= frame, (rep["rep"], "back")
        assert abs(rep["t_end"] - exp_end) <= frame, (rep["rep"], "end")
        assert ph["ascent"]["t_end"] <= rep["t_peak"] <= ph["top"]["t_end"]
        # 出力 1.0 秒、下放 2.0 秒：下放那一段（含停頂）約是出力的兩倍
        assert ph["descent"]["t_end"] - rep["t_peak"] > 1.5 * (rep["t_peak"] - rep["t_start"])
    rows = res.session["reps"]
    assert [(r["t_start"], r["t_end"]) for r in data["reps"]] == [
        (r["t_start"], r["t_end"]) for r in rows
    ]


def _tri(fps, t0, up_sec, down_sec, lo, hi):
    """先往 lo 再回 hi 的等速三角形，從 t0 起；回 (times, values)。"""
    n_up, n_down = round(up_sec * fps), round(down_sec * fps)
    vals = [hi - (hi - lo) * k / n_up for k in range(n_up)]
    vals += [lo + (hi - lo) * j / n_down for j in range(n_down + 1)]
    return [t0 + i / fps for i in range(len(vals))], vals


def test_squat_like_exercise_starts_with_descent():
    """深蹲：計次先變小（往下），出力是變大 ⇒ 第一段是 descent，極值是 bottom。"""
    assert not first_move_is_concentric("down_then_up", "increasing")
    times, vals = _tri(FPS, 2.0, 1.5, 1.0, 80.0, 170.0)
    ph = rep_phases(times, vals, times[0], times[-1], direction="down_then_up",
                    concentric="increasing", exit_threshold=160.0)  # fmt: skip
    assert [p["name"] for p in ph.phases] == list(PHASES_ECCENTRIC_FIRST)
    assert ph.t_peak == pytest.approx(3.5, abs=1 / FPS)
    assert ph.key_times["bottom"] == ph.t_peak and ph.key_times["top"] == times[0]


def test_up_then_down_exercise_peak_is_the_maximum():
    """肩推這種先上後下（計次值先變大）：極值是最大值，出力是變大 ⇒ 第一段是 ascent。"""
    assert first_move_is_concentric("up_then_down", "increasing")
    times, vals = _tri(FPS, 0.0, 1.0, 2.0, -160.0, -80.0)
    vals = [-v for v in vals]  # 80 → 160 → 80
    ph = rep_phases(times, vals, times[0], times[-1], direction="up_then_down",
                    concentric="increasing", exit_threshold=105.0)  # fmt: skip
    assert [p["name"] for p in ph.phases] == list(PHASES_CONCENTRIC_FIRST)
    assert ph.t_peak == pytest.approx(1.0, abs=1 / FPS)
    names = {p["name"]: p for p in ph.phases}
    # 從 160 降回 105（exit）：2.0 秒 × (160 − 105) / 80
    assert names["descent"]["t_end"] == pytest.approx(1.0 + 2.0 * 55 / 80, abs=1 / FPS)


def test_shoulder_press_through_the_core_starts_with_ascent(tmp_path):
    """真的肩推外掛（ROY-613 0.2.0，up_then_down、CONCENTRIC increasing）走分析核心：
    計次值是上臂抬起角（arm_raise），用肩推測試的合成姿勢（正面、每下 2 秒、餘弦 0→1→0）
    ⇒ 第一段 ascent，頂點在每下的中間。"""
    from tests.exercises.test_shoulder_press import FPS as PRESS_FPS
    from tests.exercises.test_shoulder_press import H, W, press_set  # 同一套合成姿勢

    rep_sec, n_reps = 2.0, 2
    frames = press_set(reps=n_reps, rep_sec=rep_sec, view="front")
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    rules = load_exercise("shoulder_press", settings.exercises_dir)
    ctx = AnalysisContext(
        session_id="t-press-0001",
        exercise="shoulder_press",
        rules=rules,
        counter_mode="hysteresis",
        fps=PRESS_FPS,
        settings=settings,
    )

    class Frames:
        conf_min = 0.3
        view_thresholds = None

        def process(self, rgb, frame_idx, t_sec):
            return FramePose(frame_idx, t_sec, frames[frame_idx][1], frame_w=W, frame_h=H)

        def meta(self):
            return {"pose": "scripted", "onnx": None, "threads": 1}

        def close(self):
            pass

    proc = FrameProcessor(
        "shoulder_press",
        rules,
        Frames(),
        "hysteresis",
        [SeriesObserver(ctx)],
        [],
        session_id=ctx.session_id,
        exercises_dir=settings.exercises_dir,
    )
    rgb = np.zeros((4, 4, 3), np.uint8)
    for i, (t, _) in enumerate(frames):
        proc.push(rgb, i, t)
    res = proc.finish(
        {"type": "fixture", "path_or_url": None, "license": None}, len(frames) / PRESS_FPS
    )
    data = json.loads((settings.runs_dir / res.session["series_ref"]).read_text("utf-8"))
    assert len(data["reps"]) == len(res.session["reps"]) == n_reps
    for k, rep in enumerate(data["reps"]):
        assert [p["name"] for p in rep["phases"]] == list(PHASES_CONCENTRIC_FIRST)
        peak = 1.0 + k * rep_sec + rep_sec / 2  # 前面停 1 秒，每下中間推到頂
        assert abs(rep["t_peak"] - peak) <= 1 / PRESS_FPS + 1e-9
        assert rep["key_times"]["top"] == rep["t_peak"]
        assert rep["key_times"]["bottom"] == rep["t_start"]
    # arm_raise 是角度，名字推不出來（feature_unit 會當成軀幹長倍數）：外掛的 ANGLES_META 寫 deg
    meta = [(a["key"], a["unit"], a["marker"]) for a in data["angle_meta"]]  # 前端照這個順序列
    assert meta == [
        ("arm_raise_left", "deg", "①"),
        ("arm_raise_right", "deg", "①"),
        ("trunk_tilt", "deg", "②"),
    ]
    assert data["track"]["available"] is True
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


def test_phases_with_missing_values_stay_inside_the_rep():
    times = [i / FPS for i in range(60)]
    vals = [None if 20 <= i < 30 else 70 + abs(30 - i) * 3.0 for i in range(60)]
    ph = rep_phases(times, vals, 0.0, times[-1], direction="down_then_up",
                    concentric="decreasing", exit_threshold=150.0)  # fmt: skip
    bounds = [(p["t_start"], p["t_end"]) for p in ph.phases]
    assert bounds[0][0] == 0.0 and bounds[-1][1] == round(times[-1], 4)
    assert all(a <= b for a, b in bounds)
    assert all(bounds[k][1] == bounds[k + 1][0] for k in range(3))
    none = rep_phases(times, [None] * 60, 0.0, 1.0, direction="down_then_up",
                      concentric="decreasing", exit_threshold=150.0)  # fmt: skip
    assert none.t_peak is None and len(none.phases) == 4


# ---------------------------------------------------------------- 10. 已知會被擋、11. 單位


def test_keypoints_outside_frame_are_clamped_to_0_1(tmp_path):
    """期中的 unletterbox 沒有夾值：點落在補邊會略小於 0 或大於 1，寫入前要夾到 0–1。"""
    angles, _ = curl_script()
    _, data = run_series(tmp_path, angles, shift=(-0.4, 0.5))
    flat = [c for f in data["frames"] for p in f["kp"] for c in p]
    assert min(flat) == 0.0 and max(flat) == 1.0
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


def test_series_has_no_image_and_session_id_cannot_escape(tmp_path, curl):
    _, data, _, _ = curl
    assert_no_image(data)
    for bad in ("../x", "a/b", "a\\b", ".hidden", "..", "a\x00b", "", None):
        assert not valid_session_id(bad)
        with pytest.raises(GCError, match="invalid session_id"):
            series_path(tmp_path, bad)
    # 影片檔名裡的 .、空白、中文（new_session_id 用檔名）不會跳出資料夾，和 write_session 一樣接受
    for ok in ("a..b-x", "深蹲 set.1-20261211T000000-ab12"):
        assert valid_session_id(ok)
        assert series_path(tmp_path, ok).parent == tmp_path / "sessions"


def test_fps_without_ctx_is_estimated_from_frame_numbers(tmp_path):
    """即時模式沒有 ctx.fps：30 fps 的來源每 2 幀取 1 幀 ⇒ fps 30、sample_fps 15。"""
    angles, _ = curl_script()
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    ctx = AnalysisContext("t-live-0001", "bicep_curl", None, "hysteresis", None, settings)
    obs = SeriesObserver(ctx)
    rules = load_exercise("bicep_curl", settings.exercises_dir)
    proc = FrameProcessor("bicep_curl", rules, ScriptedBackend(angles), "hysteresis", [obs], [])
    rgb = np.zeros((4, 4, 3), np.uint8)
    for i in range(0, len(angles), 2):
        proc.push(rgb, i, i / FPS)
    data = obs.build()
    assert (data["fps"], data["sample_fps"]) == (30.0, 15.0)
    assert len(data["frames"]) == len(range(0, len(angles), 2))
    assert contracts.validate("series", data) == [] and refine_problems(data) == []


def test_series_module_has_no_length_units():
    """驗收 11：`grep -nE 'meter|_cm|_mm' src/groundedcoach/analysis/series.py` 沒有輸出。"""
    text = SERIES_PY.read_text(encoding="utf-8")
    assert [ln for ln in text.splitlines() if re.search(r"meter|_cm|_mm", ln)] == []
    units = {a["unit"] for a in angle_meta(load_plugin("bicep_curl"))}
    assert units == {"deg"}


def test_numbers_are_rounded_to_4_places(curl):
    _, data, _, _ = curl

    def places(x: float) -> int:
        s = repr(x)
        return len(s.split(".")[1]) if "." in s and "e" not in s else 0

    vals = [c for f in data["frames"][:50] for p in f["kp"] for c in p]
    vals += [f["t_sec"] for f in data["frames"]]
    assert max(places(v) for v in vals) <= 4
    assert all(math.isfinite(v) for v in vals)
