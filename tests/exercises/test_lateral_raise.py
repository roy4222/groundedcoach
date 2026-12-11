"""ROY-615 啞鈴側平舉：規則、題庫、目錄、校正紀錄、計次與四條規則（合成關鍵點）、經 MCP 讀。

合成關鍵點：在 3D 擺一個站著做側平舉的人，再投影成正面、側面或斜側面的 2D 畫面（大小同 Mendeley
的直式影片 810×1440、15 fps），經逐幀核心 FrameProcessor 和一個照稿回關鍵點的姿勢後端跑。
只拿來驗程式；真影片的驗收寫在票上和 docs/standards/lateral_raise.md。
"""

from __future__ import annotations

import json
import math
from typing import Any

import anyio
import numpy as np
import pytest
from fastmcp import Client
from mcp.types import TextResourceContents

from groundedcoach.analysis import FrameProcessor
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting.features import frame_features
from groundedcoach.counting.rules import load_exercise
from groundedcoach.exercises import load_plugin
from groundedcoach.mcp import build_main
from groundedcoach.schema import KP, VALUE_STATUS, FramePose
from groundedcoach.standards import load_standards, validate_all
from groundedcoach.standards.validate import JOINTS as JOINT_NAMES
from groundedcoach.standards.validate import VIEWS
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS

EX = "lateral_raise"
FOLDER = EXERCISES_DIR / EX
ACE = "https://www.acefitness.org/resources/everyone/exercise-library/26/lateral-raise/"
RULE_IDS = ["raise_too_high", "shrug", "momentum", "elbow_bend_changes"]

# ---- 合成：3D 站姿側平舉 → 2D 關鍵點 ----------------------------------------------------

W, H, FPS = 810, 1440, 15.0
SCALE, FOOT_Y = 600.0, 1380.0  # 每公尺幾像素；腳底在影像的 y
UPPER, FORE = 0.30, 0.27  # 上臂、前臂長（公尺）；上臂＝0.6 個軀幹長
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
FORWARD, DOWN = np.array([0.0, 0.0, 1.0]), np.array([0.0, -1.0, 0.0])


def _rot_x(v: np.ndarray, deg: float) -> np.ndarray:
    """繞左右軸轉：正的角度把「往上」轉向前方（上身前傾），負的往後仰。"""
    a = math.radians(deg)
    x, y, z = v
    return np.array([x, y * math.cos(a) - z * math.sin(a), y * math.sin(a) + z * math.cos(a)])


def _unit(v: np.ndarray) -> np.ndarray:
    return v / float(np.linalg.norm(v))


def _arm(sigma: float, elev: float, bend: float, bend_toward: np.ndarray, plane_fwd: float):
    """一隻手的上臂、前臂單位向量。

    elev：上臂離開身體的角度（0＝垂在身旁，90＝和肩膀同高）；整隻手所在的平面往前轉 plane_fwd 度
    （ACE：手肘略在前）。bend：手肘彎幾度（0＝伸直），前臂往 bend_toward 那邊彎。
    """
    e, fwd = math.radians(elev), math.radians(plane_fwd)
    u = np.array([sigma * math.sin(e) * math.cos(fwd), -math.cos(e), math.sin(e) * math.sin(fwd)])
    d = bend_toward - float(np.dot(bend_toward, u)) * u
    d = _unit(d) if np.linalg.norm(d) > 1e-6 else _unit(FORWARD - float(np.dot(FORWARD, u)) * u)
    b = math.radians(bend)
    return u, math.cos(b) * u + math.sin(b) * d


def raise_pose(
    p: float,
    *,
    view: str,
    top_elev: float = 90.0,
    right_top_elev: float | None = None,
    shrug: float = 0.0,
    sway: float = 0.0,
    nod: float = 0.0,
    bend_bottom: float = 15.0,
    bend_top: float = 15.0,
    right_bend_top: float | None = None,
    hang: bool = False,
    turn: bool = False,
    plane_fwd: float = 20.0,
) -> np.ndarray:
    """舉到進度 p（0＝手垂著，1＝舉到頂）時的 (17, 3) (y, x, score)。

    top_elev：舉到頂時上臂離開身體幾度（90＝和肩同高）；right_top_elev 只改右手。
    shrug：舉到頂時肩膀往上抬幾公尺。sway：舉到頂時上身往後仰幾度（借力）。
    nod：舉到頂時頭往下低幾公尺（耳朵、眼睛、鼻子往下，肩膀不動）。
    bend_bottom、bend_top：手垂著、舉到頂時手肘彎幾度（right_bend_top 只改右手的頂）。
    hang：前臂往下垂（啞鈴在手肘下面）；否則往前（掌心朝下時的微彎）。
    turn：前臂從朝前慢慢轉成往下垂（舉起時肩膀內旋），手肘彎的角度不變也一樣。
    view：front；side_right（鏡頭在人的右手邊，人面向畫面右邊）、side_left；
    34（鏡頭在人的右前方 45 度）。
    """
    pts = {k: np.array(v, dtype=float) for k, v in BODY.items()}
    hung = _unit(DOWN + 0.3 * FORWARD)
    toward = _unit((1 - p) * FORWARD + p * hung) if turn else hung if hang else FORWARD
    for k in ("nose", "left_eye", "right_eye", "left_ear", "right_ear"):
        pts[k] = pts[k] - np.array([0.0, nod * p, 0.0])
    arms = (
        ("left", 1.0, top_elev, bend_top),
        ("right", -1.0, right_top_elev or top_elev, right_bend_top or bend_top),
    )
    for s, sigma, top, btop in arms:
        elev = 10.0 + (top - 10.0) * p
        bend = bend_bottom + (btop - bend_bottom) * p
        pts[f"{s}_shoulder"] = pts[f"{s}_shoulder"] + np.array([0.0, shrug * p, 0.0])
        u, f = _arm(sigma, elev, bend, toward, plane_fwd)
        pts[f"{s}_elbow"] = pts[f"{s}_shoulder"] + UPPER * u
        pts[f"{s}_wrist"] = pts[f"{s}_elbow"] + FORE * f
    for k in pts:  # 借力：上半身繞髖往後仰
        if k.split("_")[-1] in UPPER_BODY:
            pts[k] = HIP_C + _rot_x(pts[k] - HIP_C, -sway * p)
    kp = np.zeros((17, 3), dtype=np.float32)
    hidden = {  # 側面拍時遠側的手被身體擋住
        "side_right": ("left_elbow", "left_wrist"),
        "side_left": ("right_elbow", "right_wrist"),
    }.get(view, ())
    for k, (x3, y3, z3) in pts.items():
        horiz = {
            "front": -x3,  # 面對鏡頭：人的左手在畫面右邊
            "side_right": z3,
            "side_left": -z3,
            "34": (z3 - x3) / math.sqrt(2),
        }[view]
        x_px, y_px = W / 2 + horiz * SCALE, FOOT_Y - y3 * SCALE
        kp[KP[k]] = (y_px / H, x_px / W, 0.15 if k in hidden else 0.9)
    return kp


def raise_set(reps: int = 5, rep_sec: float = 2.5, **pose_kw):
    """reps 下，每下 p 照餘弦 0→1→0；前後各停 1 秒。"""
    n_rest, n_rep = round(FPS), round(rep_sec * FPS)
    ps = [0.0] * n_rest
    for _ in range(reps):
        ps += [(1 - math.cos(2 * math.pi * i / n_rep)) / 2 for i in range(n_rep)]
    ps += [0.0] * (n_rest + 1)
    return [(k / FPS, raise_pose(p, **pose_kw)) for k, p in enumerate(ps)]


class _ScriptedPose:
    """照稿回關鍵點的姿勢後端（PoseBackend 介面）：第 k 幀回合成的第 k 組關鍵點，不看影像。"""

    conf_min = 0.3
    view_thresholds = DEFAULT_VIEW_THRESHOLDS

    def __init__(self, frames):
        self._kp = [kp for _, kp in frames]

    def process(self, rgb, frame_idx: int, t_sec: float) -> FramePose:
        return FramePose(frame_idx, t_sec, self._kp[frame_idx], frame_w=W, frame_h=H)

    def meta(self) -> dict[str, Any]:
        return {"name": "scripted"}


def analyze(frames):
    """經逐幀核心 FrameProcessor（上傳和即時共用的那條路）跑：每幀特徵 → 計次 → 視角 → rep row。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    proc = FrameProcessor(EX, rules, _ScriptedPose(frames), exercises_dir=EXERCISES_DIR)
    blank = np.zeros((1, 1, 3), dtype=np.uint8)
    events = []
    for k, (t, _) in enumerate(frames):
        out = proc.push(blank, k, t)
        if out.event is not None:
            events.append(out.event)
    return events, proc.rows


def rep_feats(ev) -> dict[str, Any]:
    rules = load_exercise(EX, EXERCISES_DIR)
    return load_plugin(EX, EXERCISES_DIR).rep_features(ev.window, ev.side, rules)


def _frame(kp) -> dict[str, Any]:
    return frame_features(
        FramePose(0, 0.0, kp, frame_w=W, frame_h=H), EX, 0.3, exercises_dir=EXERCISES_DIR
    )


# ---- 規則檔、題庫、目錄、校正紀錄 ---------------------------------------------------------


def test_plugin_loads_as_up_then_down():
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.joints == ("shoulder", "elbow", "wrist", "hip", "ear")
    assert plugin.counter_joints == ("shoulder", "elbow")
    assert plugin.concentric == "increasing"
    c = plugin.rules.counter
    assert (c["feature"], c["direction"], c["mode"]) == (
        "elbow_height",
        "up_then_down",
        "hysteresis",
    )
    assert c["enter_threshold"] > c["exit_threshold"]  # up_then_down：enter 是舉到頂那端
    assert (c["conf_min"], c["pause_sec"], c["max_invisible_ratio"]) == (0.3, 1.5, 0.3)


def test_rules_have_sources_and_value_status():
    """驗收：規則檔每條有出處和 value_status；正面規則只寫 front，其他同時含 side 與 34。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    for r in std.rules:
        assert r.source.url == ACE and r.source.read_at == "2026-12-11"
        assert r.value_status in VALUE_STATUS
        views = set(r.applicable_views)
        assert views == {"front"} or {"side", "34"} <= views, (r.rule_id, views)
    by_id = {r.rule_id: r for r in std.rules}
    assert set(by_id["raise_too_high"].applicable_views) == set(VIEWS)
    assert set(by_id["shrug"].applicable_views) == set(VIEWS)
    assert set(by_id["momentum"].applicable_views) == {"side", "34"}
    assert by_id["elbow_bend_changes"].applicable_views == ("front",)


def test_questions_pass_the_d4_check_and_follow_the_judge_shape():
    """驗收：題庫通過 D4 格式檢查。1 題可見性（是非、不對到規則）＋每條規則 1 題判斷題。"""
    assert validate_all(EXERCISES_DIR) == []
    std = load_standards(EX, EXERCISES_DIR)
    visibility = [q for q in std.questions if q.type == "noul" and q.maps_to_rule is None]
    assert [q.question_id for q in visibility] == ["raise_visible"]
    assert set(visibility[0].applicable_views) == set(VIEWS)
    rules = {r.rule_id: r for r in std.rules}
    judged = [q for q in std.questions if q.maps_to_rule is not None]
    assert [q.maps_to_rule for q in judged] == RULE_IDS
    for q in judged:  # 題目問的角度和規則一樣；出處也和規則一樣
        rule = rules[str(q.maps_to_rule)]
        assert set(q.applicable_views) == set(rule.applicable_views)
        assert q.source == rule.source


def test_required_joints_are_keypoints():
    for fc in load_exercise(EX, EXERCISES_DIR).form_checks:
        assert set(fc["required_joints"]) <= set(JOINT_NAMES)


def test_rule_messages_avoid_unobservable_keywords():
    """規則自己的說法不能被 Verifier C2（看不到的項目）擋掉；講到看不到的項目才擋。"""
    from groundedcoach.verifier.checks import CheckContext
    from groundedcoach.verifier.checks.c2_unobservable import run as c2

    rules = load_exercise(EX, EXERCISES_DIR)
    ctx = CheckContext(session={}, rules=rules)
    for fc in rules.form_checks:
        for text in fc["message"].values():
            assert c2({"type": "form", "rule_id": fc["id"], "text": text}, ctx) is None, text
    for said in ("你的肩胛骨沒有往後收", "腰往後拱了", "手腕彎了"):
        assert c2({"type": "form", "rule_id": "shrug", "text": said}, ctx) is not None, said


CATALOG_KEYS = {
    "id", "name", "status", "camera", "cues", "common_errors", "rest_sec_by_level", "motion_id",
}  # fmt: skip


def test_catalog_follows_c1c_and_points_at_real_rules():
    """C1c 的 Exercise：鍵不多不少；常見錯誤對到 rules.json 的規則，說法和規則一樣。"""
    cat = json.loads((FOLDER / "catalog.json").read_text(encoding="utf-8"))
    assert set(cat) == CATALOG_KEYS
    # motion_id 指向 3D 示範的動作檔 motions/lateral_raise.json（ROY-641）
    assert cat["id"] == EX and cat["status"] == "available" and cat["motion_id"] == EX
    assert set(cat["name"]) == {"en", "zh"} and all(cat["name"].values())
    cam = cat["camera"]
    assert set(cam) == {"views", "must_include", "tips"}
    assert set(cam["views"]) == {"front", "side"} and set(cam["views"]) <= set(VIEWS)
    assert set(cam["must_include"]) == {"head", "hips"}  # 聳肩要看耳朵；軀幹長要看髖
    assert set(cam["tips"]) == {"en", "zh"} and all(cam["tips"].values())
    assert cat["cues"] and all(set(c) == {"en", "zh"} and all(c.values()) for c in cat["cues"])
    rules = {fc["id"]: fc for fc in load_exercise(EX, EXERCISES_DIR).form_checks}
    assert [e["rule_id"] for e in cat["common_errors"]] == RULE_IDS
    for e in cat["common_errors"]:
        assert set(e) == {"rule_id", "label"} and e["label"] == rules[e["rule_id"]]["message"]
    rest = cat["rest_sec_by_level"]
    assert set(rest) == {"beginner", "intermediate", "advanced"}
    assert all(isinstance(v, int) and v >= 0 for v in rest.values())


def _json(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text(encoding="utf-8"))


def _check_calibration(cal: dict[str, Any], rules: dict[str, Any]) -> None:
    """PM 12/11：校正值只寫 calibration.json；rules.json 永遠是提案值、狀態 proposed。"""
    assert (cal["exercise"], cal["rules_version"]) == (EX, rules["rules_version"])
    assert [c["rule_id"] for c in cal["rules"]] == [fc["id"] for fc in rules["form_checks"]]
    for c, fc in zip(cal["rules"], rules["form_checks"], strict=True):
        assert set(c) == {"rule_id", "proposed_value", "calibrated"}
        assert (fc["value"], fc["value_status"]) == (c["proposed_value"], "proposed"), c
        got = c["calibrated"]
        if got is not None:
            value = got.get("value") if isinstance(got, dict) else None
            assert isinstance(value, int | float) and not isinstance(value, bool), c
            assert math.isfinite(value), c


def test_calibration_record_matches_the_rules():
    """每條規則一筆 {rule_id, proposed_value, calibrated}（PM 12/11 定）。不論有沒有校正：
    rules.json 的門檻＝提案值、狀態 proposed；calibrated 是 null 或有數字 value 的物件。"""
    assert [c["rule_id"] for c in _json("calibration.json")["rules"]] == RULE_IDS
    _check_calibration(_json("calibration.json"), _json("rules.json"))


def test_x2_fills_only_calibration_json():
    """PM 12/11：X2 校正後只在 calibration.json 填 calibrated，rules.json 不動。"""
    cal, rules = _json("calibration.json"), _json("rules.json")
    cal["rules"][0]["calibrated"] = {"value": 0.2}
    _check_calibration(cal, rules)  # rules.json 不動：過
    moved = json.loads(json.dumps(rules))
    moved["form_checks"][0].update(value=0.2, value_status="calibrated")
    with pytest.raises(AssertionError):  # 校正值寫進 rules.json：擋
        _check_calibration(cal, moved)
    cal["rules"][1]["calibrated"] = {"value": "0.08"}
    with pytest.raises(AssertionError):  # calibrated 沒有數字 value：擋
        _check_calibration(cal, rules)


# ---- 合成：計次與規則 -----------------------------------------------------------------


@pytest.mark.parametrize("view", ["front", "side_right", "34"])
def test_elbow_height_is_the_same_from_every_view(view):
    """計次值只看上下：手垂著約 -0.59、和肩同高 0、舉過肩是正的，從哪個角度拍都一樣。"""
    side = "right"  # 三個角度都看得到右手（side_right 擋住的是左手）
    assert _frame(raise_pose(0.0, view=view))[f"elbow_height_{side}"] == pytest.approx(
        -0.6 * math.cos(math.radians(10)), abs=0.01
    )
    assert _frame(raise_pose(1.0, view=view))[f"elbow_height_{side}"] == pytest.approx(0, abs=0.01)
    high = _frame(raise_pose(1.0, view=view, top_elev=120.0))[f"elbow_height_{side}"]
    assert high == pytest.approx(0.3, abs=0.01)


@pytest.mark.parametrize("view", ["front", "side_right", "side_left", "34"])
def test_good_raise_counts_five_without_flags(view):
    events, rows = analyze(raise_set(view=view))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == [] for r in rows), [r.flags for r in rows]
    want = {"front": "front", "34": "34"}.get(view, "side")
    assert {r.view for r in rows} == {want}
    for ev in events:  # 每一下都是完整的「舉起再放下」
        assert 1.0 <= ev.t_end - ev.t_start <= 3.0
    for ev in events:
        f = rep_feats(ev)
        assert abs(f["max_elbow_height"]) < 0.02 and abs(f["shoulder_rise"]) < 0.01


@pytest.mark.parametrize("view", ["front", "side_right", "side_left", "34"])
def test_raise_above_the_shoulder_is_flagged_from_every_view(view):
    events, rows = analyze(raise_set(view=view, top_elev=120.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["raise_too_high"] for r in rows), [r.flags for r in rows]
    assert all(rep_feats(ev)["max_elbow_height"] == pytest.approx(0.3, abs=0.02) for ev in events)


def test_one_arm_too_high_is_flagged_even_if_the_count_uses_the_other():
    """正面拍兩手一樣清楚時計次用左手；只有右手舉過肩也要抓到。"""
    events, rows = analyze(raise_set(view="front", right_top_elev=120.0))
    assert [r.counted for r in rows] == [True] * 5 and {ev.side for ev in events} == {"left"}
    assert all(r.flags == ["raise_too_high"] for r in rows), [r.flags for r in rows]


@pytest.mark.parametrize("view", ["front", "side_right", "34"])
def test_shrug_is_flagged(view):
    """舉到頂時肩膀往上抬 8 公分（隨舉起的進度慢慢抬）。

    這一下的第一幀是手肘剛過 exit 門檻（約舉起 37 度），那時已經抬了約 2.8 公分；
    之後再抬約 5.2 公分，除以那時的軀幹長約 52.8 公分：量到約 0.10，不是 0.16。
    """
    _, rows = analyze(raise_set(view=view, shrug=0.08))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["shrug"] for r in rows), [r.flags for r in rows]
    assert all(r.shoulder_rise == pytest.approx(0.107, abs=0.005) for r in rows)


def test_a_small_shoulder_rise_is_not_a_shrug():
    """肩膀只抬 3 公分（量到約 0.04）：低於門檻 0.06，不算聳肩。"""
    _, rows = analyze(raise_set(view="front", shrug=0.03))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == [] for r in rows), [r.flags for r in rows]
    assert all(r.shoulder_rise == pytest.approx(0.041, abs=0.005) for r in rows)


@pytest.mark.parametrize("view", ["front", "side_right", "34"])
def test_nodding_is_not_a_shrug(view):
    """低頭看啞鈴（耳朵往下 5 公分、肩膀不動）：耳肩距離變短，但軀幹沒變長，不算聳肩。"""
    _, rows = analyze(raise_set(view=view, nod=0.05))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == [] and r.shoulder_rise == 0 for r in rows), [r.flags for r in rows]


def _window(n: int, **per_frame) -> list[tuple[float, dict[str, Any]]]:
    """n 幀的 window；per_frame 的值是 n 個元素的清單（None＝那幀看不到）。"""
    return [(i / FPS, {k: v[i] for k, v in per_frame.items()}) for i in range(n)]


def test_shrug_needs_the_ears_at_the_start_of_the_rep():
    """開頭幾幀看不到耳朵：基準會落到已經聳起的地方，量少了，所以不判（None）。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    gaps = [90.0 - 2 * i for i in range(20)]  # 耳肩距離每幀縮 2 像素
    lens = [300.0 + 2 * i for i in range(20)]  # 軀幹每幀長 2 像素
    seen = plugin.rep_features(_window(20, neck_gap_px=gaps, torso_len=lens), "left", rules)
    assert seen["shoulder_rise"] == pytest.approx(38 / 300)
    late = [None] * 5 + gaps[5:]
    hidden = plugin.rep_features(_window(20, neck_gap_px=late, torso_len=lens), "left", rules)
    assert hidden["shoulder_rise"] is None


def test_the_other_arm_counts_only_if_seen_in_most_frames():
    """另一隻手要在 70%（1 - max_invisible_ratio）以上的幀看得到才看：側面拍遠側的手常是亂猜的。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    left = [-0.5 + 0.05 * i for i in range(10)]  # 計次那隻，最高 -0.05
    high = [0.4] * 10  # 另一隻「舉過肩」
    for n_seen, used in ((7, True), (6, False)):
        right = high[:n_seen] + [None] * (10 - n_seen)
        w = _window(10, elbow_height_left=left, elbow_height_right=right)
        got = plugin.rep_features(w, "left", rules)["max_elbow_height"]
        assert got == pytest.approx(0.4 if used else -0.05), n_seen


@pytest.mark.parametrize("view", ["side_right", "side_left", "34"])
def test_swinging_the_body_is_flagged_from_the_side(view):
    _, rows = analyze(raise_set(view=view, sway=20.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["momentum"] for r in rows), [r.flags for r in rows]
    assert all(r.trunk_swing_deg is not None and r.trunk_swing_deg > 10 for r in rows)


def test_swinging_is_not_judged_from_the_front():
    """正面拍看不到前後晃：借力只在側面、斜側面判。"""
    _, rows = analyze(raise_set(view="front", sway=20.0))
    assert [r.counted for r in rows] == [True] * 5
    assert all("momentum" not in r.flags for r in rows)


def test_elbow_bend_changing_is_flagged_from_the_front():
    """邊舉邊彎（舉到頂時手肘彎 75 度、啞鈴垂在手肘下）：正面拍看得到肘角一直變。"""
    events, rows = analyze(raise_set(view="front", bend_top=75.0, hang=True))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["elbow_bend_changes"] for r in rows), [r.flags for r in rows]
    assert all(rep_feats(ev)["elbow_range_deg"] > 45 for ev in events)
    assert all(r.min_elbow is not None and r.min_elbow < 130 for r in rows)


def test_one_arm_bending_is_flagged_even_if_the_count_uses_the_other():
    _, rows = analyze(raise_set(view="front", right_bend_top=75.0, hang=True))
    assert [r.counted for r in rows] == [True] * 5
    assert all(r.flags == ["elbow_bend_changes"] for r in rows), [r.flags for r in rows]


@pytest.mark.parametrize(
    ("bend", "turn"), [(15.0, False), (25.0, False), (25.0, True)], ids=["15", "25", "25turn"]
)
def test_a_constant_slight_bend_is_not_flagged(bend, turn):
    """從頭到尾一樣微彎。前臂一直朝前時正面看幾乎伸直；舉起時肩膀內旋、前臂從朝前轉成往下垂
    （turn），2D 肘角會從約 178 變到約 155：一樣的彎度看起來變了約 0.9 倍的彎度，仍低於 35。"""
    events, rows = analyze(raise_set(view="front", bend_bottom=bend, bend_top=bend, turn=turn))
    assert [r.counted for r in rows] == [True] * 5
    assert all("elbow_bend_changes" not in r.flags for r in rows)
    assert all(rep_feats(ev)["elbow_range_deg"] < (25 if turn else 5) for ev in events)


def test_a_large_constant_bend_that_turns_reads_as_a_change():
    """已知限制：彎 40 度不變、前臂從朝前轉成往下垂，2D 看起來變了約 36 度，會被標。

    ACE 說的是伸直或微彎；40 度已經不是微彎，「保持一樣的微彎」這句提醒還是對的。
    """
    events, rows = analyze(raise_set(view="front", bend_bottom=40.0, bend_top=40.0, turn=True))
    assert all(r.flags == ["elbow_bend_changes"] for r in rows), [r.flags for r in rows]
    assert all(rep_feats(ev)["elbow_range_deg"] == pytest.approx(36.3, abs=1.0) for ev in events)


@pytest.mark.parametrize("view", ["side_right", "34"])
def test_elbow_bend_is_not_judged_from_the_side(view):
    _, rows = analyze(raise_set(view=view, bend_top=75.0, hang=True))
    assert [r.counted for r in rows] == [True] * 5
    assert all("elbow_bend_changes" not in r.flags for r in rows)


def test_half_raise_is_not_counted():
    """只舉到 60 度（手肘沒到 enter_threshold）：狀態機判 partial_range，不算一下。"""
    _, rows = analyze(raise_set(view="front", top_elev=60.0))
    assert rows and all(not r.counted and r.reject_reason == "partial_range" for r in rows)


def test_hidden_ears_leave_shrug_unknown():
    kp = raise_pose(0.5, view="front")
    kp[KP["left_ear"], 2] = kp[KP["right_ear"], 2] = 0.1
    f = _frame(kp)
    assert f["neck_gap_px"] is None
    assert f["elbow_height_left"] is not None  # 計次不靠耳朵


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
    assert all(r["value_status"] == "proposed" for r in got["rules"]["rules"])
    assert [q["question_id"] for q in got["questions"]["questions"]] == ["raise_visible", *RULE_IDS]
    assert [s["url"] for s in got["sources"]["sources"]] == [ACE]
    assert got["sources"]["sources"][0]["rule_ids"] == RULE_IDS


# ---- 經 Form Judge（ROY-606，假模型）問題庫 ---------------------------------------------

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼


def _judge(
    monkeypatch, tmp_path, view: str, script: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """C1 的 session 範例改成側平舉、第 2 下改成 view，經主 MCP 的 judge_ask_rep 問全部題目。"""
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
    (runs / "sessions" / "raise-0001.json").write_text(json.dumps(session), "utf-8")
    for name in ("GC_JUDGE_PROVIDER", "GC_JUDGE_FAKE_SCRIPT", "GC_MCP_SERVERS_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    if script is not None:
        (tmp_path / "script.json").write_text(json.dumps(script), "utf-8")
        monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(tmp_path / "script.json"))
    args = {
        "session_id": "raise-0001",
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
        ("front", {"raise_visible", "raise_too_high", "shrug", "elbow_bend_changes"}),
        ("side", {"raise_visible", "raise_too_high", "shrug", "momentum"}),
        ("34", {"raise_visible", "raise_too_high", "shrug", "momentum"}),
    ],
)
def test_form_judge_asks_only_the_questions_for_that_view(monkeypatch, tmp_path, view, judged):
    """題庫接上 Form Judge：可見性題每個角度都問；判斷題照規則能判的角度問，其他回 view_not_supported。"""
    from groundedcoach.judge.models import VIEW_NOT_SUPPORTED

    got = _judge(monkeypatch, tmp_path, view)
    assert list(got) == ["raise_visible", *RULE_IDS]
    assert {q for q, r in got.items() if r["judgeable"]} == judged
    for q, r in got.items():
        if q not in judged:
            assert r["reason"] == VIEW_NOT_SUPPORTED, (q, r)
    assert got["raise_visible"]["kind"] == "visibility"
    assert all(got[q]["verdict"] == "false" for q in judged - {"raise_visible"})  # 假模型：沒毛病


def test_form_judge_true_means_the_error_is_there(monkeypatch, tmp_path):
    """判斷題「是」＝有這個錯；可見性「否」⇒ 判斷題都不可判。"""
    got = _judge(
        monkeypatch, tmp_path, "front", {"answers": {"shrug": {"true": 0.9, "false": 0.1}}}
    )
    assert got["shrug"]["verdict"] == "true" and got["raise_too_high"]["verdict"] == "false"
    blind = {"answers": {"raise_visible": {"true": 0.1, "false": 0.9}}}
    got = _judge(monkeypatch, tmp_path / "blind", "front", blind)
    assert not any(got[q]["judgeable"] for q in RULE_IDS)
