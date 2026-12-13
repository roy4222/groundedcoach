"""ROY-613 啞鈴肩推：規則、題庫、目錄、計次與四條規則（合成關鍵點）、經 MCP 讀。

合成關鍵點：在 3D 擺一個站著推啞鈴的人，再投影成正面或側面的 2D 畫面（大小同 Mendeley
的直式影片 810×1440、15 fps）。只拿來驗程式；真影片的慢測試在最後（要 GC_MENDELEY_DIR）。
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
from pathlib import Path
from typing import Any

import anyio
import numpy as np
import pytest
from fastmcp import Client
from mcp.types import TextResourceContents

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT, Settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.exercises import load_plugin
from groundedcoach.mcp import build_main
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, VALUE_STATUS, FramePose
from groundedcoach.standards import load_standards, validate_all
from groundedcoach.standards.validate import JOINTS as JOINT_NAMES
from groundedcoach.standards.validate import VIEWS
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.view import classify_view, shoulder_torso_ratio

EX = "shoulder_press"
FOLDER = EXERCISES_DIR / EX
ACE_45 = "https://www.acefitness.org/resources/everyone/exercise-library/45/seated-overhead-press/"
ACE_71 = (
    "https://www.acefitness.org/resources/everyone/exercise-library/71/standing-shoulder-press/"
)
NHS = "https://www.wwl.nhs.uk/media/.leaflets/65782839b9f209.72421315.pdf"
RULE_IDS = ["no_lockout", "uneven_arms", "lean_back", "drift_forward"]

# ---- 合成：3D 站姿肩推 → 2D 關鍵點 ------------------------------------------------------

W, H, FPS = 810, 1440, 15.0
SCALE, FOOT_Y = 600.0, 1380.0  # 每公尺幾像素；腳底在影像的 y
UPPER, FORE = 0.30, 0.27  # 上臂、前臂長（公尺）
HIP_C = np.array([0.0, 0.95, 0.0])
# (X 人的左手邊為正, Y 往上, Z 人的前方)；軀幹長（肩中點到髖中點）0.5 公尺
BODY = {
    "nose": (0.0, 1.62, 0.10),
    "left_eye": (0.03, 1.65, 0.08),
    "right_eye": (-0.03, 1.65, 0.08),
    "left_ear": (0.07, 1.63, 0.0),
    "right_ear": (-0.07, 1.63, 0.0),
    "left_shoulder": (0.20, 1.45, 0.0),
    "right_shoulder": (-0.20, 1.45, 0.0),
    "left_hip": (0.15, 0.95, 0.0),
    "right_hip": (-0.15, 0.95, 0.0),
    "left_knee": (0.15, 0.50, 0.0),
    "right_knee": (-0.15, 0.50, 0.0),
    "left_ankle": (0.15, 0.08, 0.0),
    "right_ankle": (-0.15, 0.08, 0.0),
}
UPPER_BODY = ("nose", "eye", "ear", "shoulder", "elbow", "wrist")


def _rot_x(v: np.ndarray, deg: float) -> np.ndarray:
    """繞左右軸轉：正的角度把「往上」轉向前方。"""
    a = math.radians(deg)
    x, y, z = v
    return np.array([x, y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)])


def _arm(sigma: float, p: float, top_elbow: float, elbows_fwd: float, drift: float):
    """一隻手推到進度 p（0＝啞鈴在肩膀高度，1＝推到頂；-1＝手垂在身體兩側）時，上臂與前臂的單位向量。

    上臂偏離正上方 95→(5 或更多) 度，肘角 85→top_elbow 度；整隻手所在的平面往前轉 elbows_fwd 度
    （ACE 說手肘略朝前）；drift 是推到頂時整隻手再往前倒的角度（啞鈴前飄），隨 p 增加。
    p < 0 是拿起啞鈴前後：上臂從 95 度垂到 180 度（正下方），手肘伸直到 175 度。
    """
    if p < 0:
        elbow = 85.0 + (175.0 - 85.0) * -p
        up_from = 95.0 + (180.0 - 95.0) * -p
    else:
        elbow = 85.0 + (top_elbow - 85.0) * p
        up_from = 95.0 + (max(5.0, (180.0 - top_elbow) * 0.67) - 95.0) * p  # 上臂偏離正上方
    fore_from = up_from - (180.0 - elbow)
    side = np.array(
        [sigma * math.cos(math.radians(elbows_fwd)), 0.0, math.sin(math.radians(elbows_fwd))]
    )
    up = np.array([0.0, 1.0, 0.0])

    def vec(deg: float) -> np.ndarray:
        r = math.radians(deg)
        return _rot_x(math.sin(r) * side + math.cos(r) * up, drift * p)

    return vec(up_from), vec(fore_from)


def press_pose(
    p_left: float,
    p_right: float,
    *,
    view: str,
    top_elbow: float = 175.0,
    lean: float = 0.0,
    drift: float = 0.0,
    elbows_fwd: float = 30.0,
) -> np.ndarray:
    """(17, 3) 的 (y, x, score)。

    view：front；side_right（鏡頭在人的右手邊，人面向畫面右邊）、side_left；
    34（鏡頭在人的右前方 45 度，人斜向畫面右邊）。
    """
    pts = {k: np.array(v, dtype=float) for k, v in BODY.items()}
    for s, sigma, p in (("left", 1.0, p_left), ("right", -1.0, p_right)):
        u, f = _arm(sigma, p, top_elbow, elbows_fwd, drift)
        pts[f"{s}_elbow"] = pts[f"{s}_shoulder"] + UPPER * u
        pts[f"{s}_wrist"] = pts[f"{s}_elbow"] + FORE * f
    for k in pts:  # 往後仰：上半身繞髖往後倒
        if k.split("_")[-1] in UPPER_BODY:
            pts[k] = HIP_C + _rot_x(pts[k] - HIP_C, -lean)
    kp = np.zeros((17, 3), dtype=np.float32)
    # 側面拍時遠側的手被身體擋住
    hidden = {
        "side_right": ("left_elbow", "left_wrist"),
        "side_left": ("right_elbow", "right_wrist"),
    }
    hidden = hidden.get(view, ())
    for k, (x3, y3, z3) in pts.items():
        horiz = {
            "front": x3,
            "side_right": z3,
            "side_left": -z3,
            "34": (x3 + z3) / math.sqrt(2),
        }[view]
        x_px, y_px = W / 2 + horiz * SCALE, FOOT_Y - y3 * SCALE
        score = 0.15 if k in hidden else 0.9
        kp[KP[k]] = (y_px / H, x_px / W, score)
    return kp


def schedule(reps: int = 5, rep_sec: float = 2.5, pickup: bool = False) -> list[float]:
    """press_set 每幀的推起進度 p（左手；reach、lag 之前）。"""
    n_rest, n_rep = round(FPS), round(rep_sec * FPS)
    ps = [0.0] * n_rest
    for _ in range(reps):
        ps += [(1 - math.cos(2 * math.pi * i / n_rep)) / 2 for i in range(n_rep)]
    ps += [0.0] * (n_rest + 1)
    if pickup:
        lift = [-1.0 + i / n_rest for i in range(n_rest)]
        ps = [-1.0] * n_rest + lift + ps + lift[::-1] + [-1.0] * n_rest
    return ps


def press_set(
    reps: int = 5,
    rep_sec: float = 2.5,
    lag: float = 1.0,
    reach: float = 1.0,
    reach_right: float | None = None,
    lean: float = 0.0,
    pickup: bool = False,
    **pose_kw,
):
    """reps 下，每下 p 照餘弦 0→1→0；前後各停 1 秒。

    lag > 1 ⇒ 右手落後（p 的 lag 次方）；reach < 1 ⇒ 只推到那個進度（reach_right 只管右手）；
    lean 隨 p 變大（推到頂時後仰最多）；pickup ⇒ 前後加「手垂著 → 拿到肩膀」的 1 秒。
    """
    ps = schedule(reps, rep_sec, pickup)
    rr = reach if reach_right is None else reach_right
    out = []
    for k, p in enumerate(ps):
        pl, pr = (p, p) if p < 0 else (reach * p, rr * p**lag)
        out.append((k / FPS, press_pose(pl, pr, lean=lean * max(p, 0.0), **pose_kw)))
    return out


def analyze(frames):
    """照 pipeline.analyze_video 的順序跑：每幀特徵 → 計次 → 每下判視角 → rep row。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    conf_min = float(rules.counter["conf_min"])
    counter = RepCounter(rules)
    ratios, events, feats_by_t = {}, [], {}
    for k, (t, kp) in enumerate(frames):
        pose = FramePose(k, t, kp, frame_w=W, frame_h=H)
        feats = frame_features(pose, EX, conf_min, exercises_dir=EXERCISES_DIR)
        feats_by_t[t] = feats
        ratios[t] = shoulder_torso_ratio(kp, W, H, conf_min)
        value, side = counter_feature(feats, rules)
        ev = counter.update(t, value, side, feats)
        if ev is not None:
            events.append(ev)
    rows = []
    for ev in events:
        view, conf = classify_view([ratios.get(t) for t, _ in ev.window])
        rows.append(build_rep_row(ev, rules, EX, view, conf, exercises_dir=EXERCISES_DIR))
    return events, rows


def rep_feats(ev):
    rules = load_exercise(EX, EXERCISES_DIR)
    return load_plugin(EX, EXERCISES_DIR).rep_features(ev.window, ev.side, rules)


# ---- 規則檔、題庫、目錄 ---------------------------------------------------------------


def test_plugin_loads_as_up_then_down():
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.joints == ("shoulder", "elbow", "wrist", "hip")
    assert plugin.counter_joints == ("shoulder", "elbow")  # 手腕常出畫面，計次不靠它
    assert plugin.concentric == "increasing"
    c = plugin.rules.counter
    assert (c["feature"], c["direction"], c["mode"], c["side_policy"]) == (
        "arm_raise",
        "up_then_down",
        "hysteresis",
        "min",
    )
    assert c["enter_threshold"] > c["exit_threshold"]  # up_then_down：enter 是推到頂那端


def test_rules_have_sources_and_value_status():
    """驗收：規則檔每條有出處和 value_status；角度不是只寫 front 就要同時含 side 與 34。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    by_id = {r.rule_id: r for r in std.rules}
    assert {k: r.source.url for k, r in by_id.items()} == {
        "no_lockout": ACE_45,
        "uneven_arms": ACE_45,
        "lean_back": NHS,
        "drift_forward": ACE_71,
    }
    for r in std.rules:
        assert r.value_status in VALUE_STATUS and r.source.read_at == "2026-12-11"
        views = set(r.applicable_views)
        assert views == {"front"} or {"side", "34"} <= views, (r.rule_id, views)
    # 正面才量得到的兩條，由特徵自己判斷人是不是面對鏡頭（真片的正面常被判成 34）
    assert by_id["no_lockout"].applicable_views == ("front", "side", "34")
    assert by_id["uneven_arms"].applicable_views == ("front", "side", "34")
    assert by_id["uneven_arms"].extra == {"min_duration_sec": 0.2}


def test_calibration_record_matches_the_rules():
    """calibration.json（PM 12/11 格式）：每條規則一筆、順序同 rules.json；proposed_value 等於
    rules.json 的 value；還沒正式校正（X2），calibrated 都是 null，rules.json 也都是 proposed。"""
    rules = json.loads((FOLDER / "rules.json").read_text(encoding="utf-8"))
    cal = json.loads((FOLDER / "calibration.json").read_text(encoding="utf-8"))
    assert set(cal) == {"exercise", "rules_version", "rules"}
    assert (cal["exercise"], cal["rules_version"]) == (EX, rules["rules_version"])
    assert [r["rule_id"] for r in cal["rules"]] == [fc["id"] for fc in rules["form_checks"]]
    for rec, fc in zip(cal["rules"], rules["form_checks"], strict=True):
        assert set(rec) == {"rule_id", "proposed_value", "calibrated"}
        assert rec["proposed_value"] == fc["value"] and rec["calibrated"] is None
        assert fc["value_status"] == "proposed"


def test_questions_pass_the_d4_check_and_follow_the_judge_shape():
    """驗收：題庫通過 D4 格式檢查。1 題可見性（是非、不對到規則）＋每條規則 1 題判斷題。"""
    assert validate_all(EXERCISES_DIR) == []
    std = load_standards(EX, EXERCISES_DIR)
    visibility = [q for q in std.questions if q.type == "noul" and q.maps_to_rule is None]
    assert [q.question_id for q in visibility] == ["press_visible"]
    assert set(visibility[0].applicable_views) == set(VIEWS)
    rules = {r.rule_id: r for r in std.rules}
    judged = [q for q in std.questions if q.maps_to_rule is not None]
    assert [q.maps_to_rule for q in judged] == RULE_IDS
    for q in judged:  # 題目只在規則判得到、而且一張圖看得出來的角度問；出處和規則一樣
        rule = rules[str(q.maps_to_rule)]
        assert set(q.applicable_views) <= set(rule.applicable_views)
        assert q.source == rule.source
    views = {q.maps_to_rule: set(q.applicable_views) for q in judged}
    assert views["no_lockout"] == views["uneven_arms"] == {"front", "34"}
    assert views["lean_back"] == views["drift_forward"] == {"side", "34"}


def test_required_joints_are_keypoints():
    for fc in load_exercise(EX, EXERCISES_DIR).form_checks:
        assert set(fc["required_joints"]) <= set(JOINT_NAMES)


def test_rule_messages_avoid_unobservable_keywords():
    """unobservable 有 lower_back_rounding（看不到腰椎）；規則自己的說法不能被 Verifier C2 擋掉。"""
    from groundedcoach.verifier.checks import CheckContext
    from groundedcoach.verifier.checks.c2_unobservable import run as c2

    rules = load_exercise(EX, EXERCISES_DIR)
    ctx = CheckContext(session={}, rules=rules)
    for fc in rules.form_checks:
        for text in fc["message"].values():
            assert c2({"type": "form", "rule_id": fc["id"], "text": text}, ctx) is None, text
    said = {"type": "form", "rule_id": "lean_back", "text": "你的下背拱起來了"}
    assert c2(said, ctx) is not None  # 對照：講到看不到的腰椎會被擋


CATALOG_KEYS = {
    "id", "name", "status", "camera", "cues", "common_errors", "rest_sec_by_level", "motion_id",
}  # fmt: skip


def test_catalog_follows_c1c_and_points_at_real_rules():
    """C1c 的 Exercise：鍵不多不少；常見錯誤對到 rules.json 的規則，說法和規則一樣。"""
    cat = json.loads((FOLDER / "catalog.json").read_text(encoding="utf-8"))
    assert set(cat) == CATALOG_KEYS
    assert cat["id"] == EX and cat["status"] == "available" and cat["motion_id"] is None
    assert set(cat["name"]) == {"en", "zh"} and all(cat["name"].values())
    cam = cat["camera"]
    assert set(cam) == {"views", "must_include", "tips"}
    assert set(cam["views"]) == {"front", "side"} and set(cam["views"]) <= set(VIEWS)
    assert set(cam["must_include"]) <= {"head", "hips", "feet"}
    assert cat["cues"] and all(set(c) == {"en", "zh"} and all(c.values()) for c in cat["cues"])
    rules = {fc["id"]: fc for fc in load_exercise(EX, EXERCISES_DIR).form_checks}
    assert [e["rule_id"] for e in cat["common_errors"]] == RULE_IDS
    for e in cat["common_errors"]:
        assert set(e) == {"rule_id", "label"} and e["label"] == rules[e["rule_id"]]["message"]
    rest = cat["rest_sec_by_level"]
    assert set(rest) == {"beginner", "intermediate", "advanced"}
    assert all(isinstance(v, int) and v >= 0 for v in rest.values())


# ---- 合成：計次與規則 -----------------------------------------------------------------


def test_synthetic_model_angles():
    """合成模型本身：正面看肘角約 85→176 度；部分鎖死 top_elbow=150 時正面看到約 154 度。"""
    _, rows = analyze(press_set(view="front"))
    assert rows[0].min_elbow is not None and rows[0].min_elbow < 120
    assert rows[0].max_elbow == pytest.approx(175.7, abs=1.0)
    _, rows = analyze(press_set(view="front", top_elbow=150.0))
    assert rows[0].max_elbow == pytest.approx(153.8, abs=1.0)


@pytest.mark.parametrize("view", ["front", "side_right", "side_left", "34"])
def test_good_press_counts_five_without_flags(view):
    events, rows = analyze(press_set(view=view))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == [] for r in rows), [r.flags for r in rows]
    want = {"front": "front", "34": "34"}.get(view, "side")
    assert {r.view for r in rows} == {want}
    for ev in events:  # 每一下都是完整的「推上去再放回來」
        assert 1.0 <= ev.t_end - ev.t_start <= 3.0


def test_short_press_counts_but_flags_no_lockout_from_the_front():
    """只推到上臂約 120 度（手肘過肩但沒推到頭頂）：算一下，但標 no_lockout。"""
    events, rows = analyze(press_set(view="front", reach=0.35))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["no_lockout"] for r in rows)
    assert all(110 < rep_feats(ev)["top_arm_raise"] < 125 for ev in events)
    events, _ = analyze(press_set(view="front"))
    assert all(rep_feats(ev)["top_arm_raise"] > 150 for ev in events)


def test_no_lockout_looks_at_the_worse_arm():
    """左手推到頂、右手只推到一半：看比較差的那隻（審查 S2）。"""
    events, rows = analyze(press_set(view="front", reach_right=0.35))
    assert [r.counted for r in rows] == [True] * 5
    assert all("no_lockout" in r.flags for r in rows)
    assert all(rep_feats(ev)["top_arm_raise"] < 125 for ev in events)


def test_side_view_cannot_see_lockout():
    """側面拍時手肘朝兩側，2D 上臂一過肩就接近 180 度：top_arm_raise 是 None，不判 no_lockout。"""
    events, rows = analyze(press_set(view="side_right", reach=0.35))
    assert [r.counted for r in rows] == [True] * 5
    assert all(rep_feats(ev)["top_arm_raise"] is None for ev in events)
    assert all("no_lockout" not in r.flags for r in rows)


def test_picking_up_the_dumbbells_is_not_a_rep():
    """手垂著時肘角也接近 180 度（0.1.0 把拿啞鈴算成一下）；上臂角這時約 0 度，不會過門檻。"""
    _, rows = analyze(press_set(reps=3, view="front", pickup=True))
    assert [r.counted for r in rows] == [True] * 3


def test_elbows_that_never_pass_the_shoulders_are_not_counted():
    """手肘沒抬過肩膀（上臂不到 100 度）：沒有一下算數。"""
    _, rows = analyze(press_set(view="front", reach=0.1))
    assert not any(r.counted for r in rows)


def test_both_arms_must_pass_the_shoulders():
    """side_policy min：左手每下都推到頂、右手肘一直沒過肩膀 ⇒ 不算推起（best 會算 5 下）。"""
    _, rows = analyze(press_set(view="front", reach_right=0.1))
    assert not any(r.counted for r in rows)


def test_lockout_still_seen_when_the_shoulders_narrow_at_the_top():
    """真片正面推到頂時肩寬÷軀幹長只剩 0.53–0.71：縮到 0.55 仍算面對鏡頭，top_arm_raise 照算。"""
    frames = press_set(view="front")
    half = 0.55 * 0.5 * SCALE / 2  # 肩寬 0.55 個軀幹長（0.5 公尺）的一半，像素
    for (_, kp), p in zip(frames, schedule(), strict=True):
        if p > 0.3:  # 一下裡約六成的幀
            kp[KP["left_shoulder"], 1] = (W / 2 + half) / W
            kp[KP["right_shoulder"], 1] = (W / 2 - half) / W
    events, rows = analyze(frames)
    assert [r.counted for r in rows] == [True] * 5
    assert all("no_lockout" not in r.flags for r in rows)
    assert all(rep_feats(ev)["top_arm_raise"] > 150 for ev in events)


def test_an_arm_seen_only_at_the_bottom_does_not_decide_lockout():
    """右手肘只在放低時看得到（不到一半的幀）：不能拿它低處的上臂角判沒推到頂。"""
    frames = press_set(view="front")
    for (_, kp), p in zip(frames, schedule(), strict=True):
        if p >= 0.3:
            kp[KP["right_elbow"], 2] = 0.1
    events, rows = analyze(frames)
    assert [r.counted for r in rows] == [True] * 5
    assert all("no_lockout" not in r.flags for r in rows)
    assert all(rep_feats(ev)["top_arm_raise"] > 150 for ev in events)


def test_uneven_arms_ignores_a_wrist_outside_the_frame():
    """模型把出畫面的手腕放在 y < 0：那隻手腕的高度是猜的，左右差不算。"""
    frames = press_set(view="front", lag=3.0)
    for _, kp in frames:
        kp[KP["right_wrist"], 0] = -0.02
    events, rows = analyze(frames)
    assert [r.counted for r in rows] == [True] * 5
    assert all("uneven_arms" not in r.flags for r in rows)
    assert all(rep_feats(ev)["wrist_level_diff_max"] is None for ev in events)


def test_uneven_arms_from_the_front():
    events, rows = analyze(press_set(view="front", lag=3.0))  # 右手落後，頂和底兩手一樣
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["uneven_arms"] for r in rows)
    assert all(rep_feats(ev)["wrist_level_diff_max"] > 0.3 for ev in events)
    events, _ = analyze(press_set(view="front"))
    assert all(rep_feats(ev)["wrist_level_diff_max"] < 0.01 for ev in events)


def test_uneven_arms_needs_the_person_facing_the_camera():
    """側面拍、模型把遠側的手也猜得很有信心時，兩個手腕的高度差是假的：不是面對鏡頭就不算。"""
    frames = press_set(view="side_right", lag=3.0)
    for _, kp in frames:
        kp[KP["left_elbow"], 2] = kp[KP["left_wrist"], 2] = 0.9
    events, rows = analyze(frames)
    assert [r.counted for r in rows] == [True] * 5
    assert all("uneven_arms" not in r.flags for r in rows)
    assert all(rep_feats(ev)["wrist_level_diff_max"] is None for ev in events)


@pytest.mark.parametrize("view", ["side_right", "side_left"])
def test_lean_back_from_the_side(view):
    """後仰隨推起變大，推到頂時 25 度。"""
    events, rows = analyze(press_set(view=view, lean=25.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["lean_back"] for r in rows)
    assert all(rep_feats(ev)["lean_back_max_deg"] == pytest.approx(25.0, abs=1.0) for ev in events)


@pytest.mark.parametrize("view", ["side_right", "side_left"])
def test_leaning_forward_is_not_lean_back(view):
    """後仰有方向：往前傾同樣角度時 lean_back_max_deg 是負的，不觸發。"""
    events, rows = analyze(press_set(view=view, lean=-25.0))
    assert all("lean_back" not in r.flags for r in rows)
    assert all(rep_feats(ev)["lean_back_max_deg"] < 0 for ev in events)


@pytest.mark.parametrize("view", ["side_right", "side_left"])
def test_drift_forward_from_the_side(view):
    events, rows = analyze(press_set(view=view, drift=30.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["drift_forward"] for r in rows)
    assert all(rep_feats(ev)["drift_forward_deg"] > 25 for ev in events)
    events, _ = analyze(press_set(view=view))
    assert all(abs(rep_feats(ev)["drift_forward_deg"]) < 5 for ev in events)


def test_trunk_lean_uses_one_side_when_a_hip_is_hidden():
    """斜側面、一側的髖看不到：肩和髖要用同一側比。

    混用兩側肩中點和單側的髖，站直也會算出約 12 度後仰；同一側只差肩比髖寬的那幾度。
    """
    kp = press_pose(0.0, 0.0, view="34")
    kp[KP["right_hip"], 2] = 0.1
    f = frame_features(
        FramePose(0, 0.0, kp, frame_w=W, frame_h=H), EX, 0.3, exercises_dir=EXERCISES_DIR
    )
    nose_dx = f["nose_dx"]
    assert nose_dx is not None and nose_dx > 0.08  # 斜側面還分得出面向右邊
    assert f["trunk_lean"] is not None and abs(f["trunk_lean"]) < 5


def test_front_view_has_no_facing_so_no_lean_or_drift_numbers():
    """正面拍分不出前後：後仰、前飄的數字是 None，規則也不在正面判。"""
    events, rows = analyze(press_set(view="front", lean=25.0, drift=30.0))
    assert all(rep_feats(ev)["lean_back_max_deg"] is None for ev in events)
    assert all(rep_feats(ev)["drift_forward_deg"] is None for ev in events)
    assert all(not {"lean_back", "drift_forward"} & set(r.flags) for r in rows)


def test_lean_and_drift_from_the_34_view():
    """斜側面看到的前後角度只有實際的 tan 除以 √2（審查 S3）：後仰 35 度看到約 26 度、
    前飄 30 度看到約 22 度才觸發；後仰 25 度看到約 18 度，不觸發（斜側面的門檻偏鬆）。"""
    events, rows = analyze(press_set(view="34", lean=35.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all("lean_back" in r.flags for r in rows)
    assert all(rep_feats(ev)["lean_back_max_deg"] == pytest.approx(26.3, abs=1.5) for ev in events)
    _, rows = analyze(press_set(view="34", lean=25.0))
    assert all("lean_back" not in r.flags for r in rows)
    events, rows = analyze(press_set(view="34", drift=30.0))
    assert all("drift_forward" in r.flags for r in rows)
    assert all(rep_feats(ev)["drift_forward_deg"] > 15 for ev in events)
    # 沒前飄時，斜側面兩手看到的偏角一正一負（約 7 與 -2 度），取兩手平均才接近 0
    events, _ = analyze(press_set(view="34"))
    assert all(0 < rep_feats(ev)["drift_forward_deg"] < 5 for ev in events)


# ---- 經 MCP 讀 ------------------------------------------------------------------------


def test_rules_and_questions_readable_through_the_main_mcp(monkeypatch, tmp_path):
    """驗收 (3)：經主 MCP server（build_main）讀規則、題目、出處總表。URI 取自命名表 C1g。"""
    for var in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    contract = json.loads((REPO_ROOT / "contracts/mcp/standards.json").read_text("utf-8"))
    uris = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in contract["resources"]}

    async def go():
        async with Client(build_main()) as c:
            out = {}
            for kind in ("rules", "questions", "sources"):
                content = (await c.read_resource(uris[kind].format(exercise=EX)))[0]
                assert isinstance(content, TextResourceContents)
                out[kind] = json.loads(content.text)
            return out

    got = anyio.run(go)
    assert [r["rule_id"] for r in got["rules"]["rules"]] == RULE_IDS
    assert all(r["source"]["url"].startswith("https://") for r in got["rules"]["rules"])
    assert [q["question_id"] for q in got["questions"]["questions"]] == ["press_visible", *RULE_IDS]
    assert {s["url"] for s in got["sources"]["sources"]} == {ACE_45, ACE_71, NHS}


# ---- 經 Form Judge（ROY-606，假模型）問題庫 ---------------------------------------------

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼


def _judge(
    monkeypatch, tmp_path, view: str, script: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """C1 的 session 範例改成肩推、第 2 下改成 view，經主 MCP 的 judge_ask_rep 問全部題目。"""
    runs = tmp_path / "runs"
    session = json.loads(
        (REPO_ROOT / "contracts/fixtures/session/bicep_curl.json").read_text("utf-8")
    )
    session["exercise"] = EX
    for row in session["reps"]:
        if row["rep"] == 2:
            row["view"] = view
    for k in session["keyframes"]:
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(JPEG)
    (runs / "sessions").mkdir(parents=True)
    (runs / "sessions" / "press-0001.json").write_text(json.dumps(session), "utf-8")
    for name in ("GC_JUDGE_PROVIDER", "GC_JUDGE_FAKE_SCRIPT", "GC_MCP_SERVERS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    if script is not None:
        (tmp_path / "script.json").write_text(json.dumps(script), "utf-8")
        monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(tmp_path / "script.json"))
    args = {
        "session_id": "press-0001",
        "exercise": EX,
        "rep": 2,
        "keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top"],
    }

    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool("judge_ask_rep", args, raise_on_error=False)

    res = anyio.run(go)
    assert not res.is_error, res.content
    assert res.structured_content is not None
    return {r["question_id"]: r for r in res.structured_content["result"]}


@pytest.mark.parametrize(
    ("view", "judged"),
    [
        ("front", {"press_visible", "no_lockout", "uneven_arms"}),
        ("side", {"press_visible", "lean_back", "drift_forward"}),
        ("34", {"press_visible", *RULE_IDS}),
    ],
)
def test_form_judge_asks_only_the_questions_for_that_view(monkeypatch, tmp_path, view, judged):
    """題庫接上 Form Judge：可見性題每個角度都問；判斷題照規則能判的角度問，其他回 view_not_supported。"""
    from groundedcoach.judge.models import VIEW_NOT_SUPPORTED

    got = _judge(monkeypatch, tmp_path, view)
    assert list(got) == ["press_visible", *RULE_IDS]
    assert {q for q, r in got.items() if r["judgeable"]} == judged
    for q, r in got.items():
        if q not in judged:
            assert r["reason"] == VIEW_NOT_SUPPORTED, (q, r)
    assert got["press_visible"]["kind"] == "visibility"
    assert all(got[q]["verdict"] == "false" for q in judged - {"press_visible"})  # 假模型：沒毛病


def test_form_judge_true_means_the_error_is_there(monkeypatch, tmp_path):
    """判斷題「是」＝有這個錯；可見性「否」⇒ 判斷題都不可判。"""
    got = _judge(
        monkeypatch, tmp_path, "side", {"answers": {"lean_back": {"true": 0.9, "false": 0.1}}}
    )
    assert got["lean_back"]["verdict"] == "true" and got["drift_forward"]["verdict"] == "false"
    blind = {"answers": {"press_visible": {"true": 0.1, "false": 0.9}}}
    got = _judge(monkeypatch, tmp_path / "blind", "side", blind)
    assert not got["lean_back"]["judgeable"] and not got["drift_forward"]["judgeable"]


# ---- 真影片（慢；沒資料或沒模型就 skip） ------------------------------------------------
# GC_MENDELEY_DIR 指到 Mendeley 資料集的 "Dataset Exercise Quality-wise" 那層（ROY-609 的資料，
# 公開資料集、不進 repo）。數字見 docs/standards/shoulder_press.md 的「真影片驗收」。


def _analyze_real(rel: str, tmp_path: Path):
    root = os.environ.get("GC_MENDELEY_DIR")
    if not root:
        pytest.skip("設 GC_MENDELEY_DIR 指到 Mendeley 的 Dataset Exercise Quality-wise")
    video = Path(root) / "shoulder" / rel
    if not video.is_file():
        pytest.skip(f"沒有 {rel}")
    s = dataclasses.replace(Settings(), runs_dir=tmp_path / "runs")
    ps = load_pose_settings(s)
    if ps.backend != "movenet":
        pytest.skip(f"真影片要 movenet 後端，現在是 {ps.backend}")
    onnx = dataclasses.replace(s, pose_model=ps.movenet_variant).resolved_pose_onnx
    if not onnx.is_file():
        pytest.skip(f"pose onnx not found: {onnx}（設 GC_MODEL_DIR）")
    return analyze_video(video, EX, settings=s).rows


@pytest.mark.slow
def test_real_good_front_subject_3_counts_like_a_person(tmp_path):
    """正式驗收的好片（test 受試者 3）：AI 看縮圖 9 下（不是人工標註），最後一下推上去時影片結束。"""
    rows = _analyze_real("good/front/subject_003_shoulder_good_front.mp4", tmp_path)
    counted = [r for r in rows if r.counted]
    assert 8 <= len(counted) <= 9, [(r.t_start, r.reject_reason) for r in rows]
    assert all(r.flags == [] for r in counted), [r.flags for r in counted]


@pytest.mark.slow
def test_real_bad_front_subject_3_flags_no_lockout(tmp_path):
    """正式驗收的壞片：每下都只推到頭的高度。算數的那幾下要有 no_lockout，大部分的下也是。"""
    rows = _analyze_real("bad/front/subject_003_shoulder_bad_front.mp4", tmp_path)
    counted = [r for r in rows if r.counted]
    assert counted and any("no_lockout" in r.flags for r in counted)
    assert sum("no_lockout" in r.flags for r in rows) >= 0.75 * len(rows)


@pytest.mark.slow
def test_real_good_front_subject_1_does_not_count_the_pickup(tmp_path):
    """補充（Mac 挑到的受試者 1）：0.1.0 只數到拿啞鈴那 1 下；AI 看縮圖 15 下。拿啞鈴在 4 秒前。"""
    rows = _analyze_real("good/front/subject_001_shoulder_good_front.mp4", tmp_path)
    counted = [r for r in rows if r.counted]
    assert 13 <= len(counted) <= 15
    assert counted[0].t_start > 4.0
