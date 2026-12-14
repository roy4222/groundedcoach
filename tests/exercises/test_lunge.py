"""ROY-785 PR3 弓箭步（原地弓箭步）：外掛、規則、校正紀錄、對照表，以及合成關鍵點走完整條分析。

只用合成關鍵點（不算驗收證據；真片校正之後再做）。規則與出處見 docs/standards/lunge.md。

合成模型（2D 側拍，x 往右＝人面向的方向、y 往下）：前腳踝、後腳踝固定（前後腳站定），髖在「站起來」和
「蹲到底」兩個位置之間直線移動，兩條腿各用大腿、小腿兩段接起髖和踝，膝蓋往前彎。
蹲到底的姿勢由三個數決定：前腿大腿高於水平幾度（alpha）、前腿小腿對垂直前傾幾度（phi）、上身前傾幾度（lean）。
站起來的姿勢由兩膝的膝角決定（top_front、top_rear）。front 決定哪個左右標籤是前腿。
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
import cv2
import numpy as np
import pytest
from fastmcp import Client
from mcp.types import TextResourceContents

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT, Settings
from groundedcoach.counting.calibration import load_calibration, rules_for_backend
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.geometry import angle
from groundedcoach.counting.rep_table import build_rep_row, rep_features
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.exercises import catalog, list_exercises, load_plugin
from groundedcoach.mcp import build_main
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, FramePose
from groundedcoach.standards.loader import load_standards, validate_all
from groundedcoach.store import rest
from groundedcoach.verifier.checks import CheckContext
from groundedcoach.verifier.checks.c2_unobservable import run as c2
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS, classify_view, shoulder_torso_ratio

EX = "lunge"
FOLDER = EXERCISES_DIR / EX
ACE_LUNGE = "https://www.acefitness.org/resources/everyone/exercise-library/94/forward-lunge/"
ACE_BLOG = (
    "https://www.acefitness.org/resources/everyone/blog/6971/5-lunge-variations-for-leaner-legs/"
)
RULE_IDS = ["lunge_depth", "trunk_lean", "front_knee_forward"]
NEW_IDS = ["lunge_depth", "front_knee_forward"]  # trunk_lean 沿用深蹲、高腳杯深蹲的 id（意思相同）
UNOBSERVABLE = [
    "knee_valgus_from_side",
    "heel_lift",
    "toe_alignment",
    "spine_flexion",
    "torso_rotation",
]
CONTRACT = json.loads((REPO_ROOT / "contracts" / "mcp" / "standards.json").read_text("utf-8"))
MOUNTED = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in CONTRACT["resources"]}
POSES = ("mediapipe_full", "mediapipe_heavy", "movenet_thunder", "movenet_lightning")
PAIRED = [n.removeprefix("left_") for n in KP if n.startswith("left_")]


def _json(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text(encoding="utf-8"))


# ---- 合成弓箭步 ----

FRONT_ANKLE = np.array([0.64, 0.88])
REAR_ANKLE = np.array([0.31, 0.84])  # 後腳腳跟離地，踝比前腳高一點
THIGH, SHIN, TORSO = 0.20, 0.20, 0.24


def _leg_span(knee_deg: float) -> float:
    """膝角 knee_deg 時髖到踝的距離（餘弦定理）。"""
    c = math.cos(math.radians(knee_deg))
    return math.sqrt(THIGH**2 + SHIN**2 - 2 * THIGH * SHIN * c)


def _knee(hip: np.ndarray, ankle: np.ndarray) -> np.ndarray:
    """大腿、小腿兩段接起髖和踝；膝蓋在髖→踝連線的前側（往 +x 那邊彎，前後腿都一樣）。"""
    v = ankle - hip
    d = float(np.linalg.norm(v))
    assert d <= THIGH + SHIN + 1e-9, "合成模型接不起來：髖離踝比整條腿還遠，換一組參數"
    u = v / d
    a = (THIGH**2 - SHIN**2 + d**2) / (2 * d)
    h = math.sqrt(max(THIGH**2 - a**2, 0.0))
    return hip + a * u + h * np.array([u[1], -u[0]])


def _top_hip(top_front: float, top_rear: float) -> np.ndarray:
    """站起來時的髖：離前腳踝、後腳踝各是兩膝膝角對應的腿長，取上面那個交點。"""
    r0, r1 = _leg_span(top_front), _leg_span(top_rear)
    v = REAR_ANKLE - FRONT_ANKLE
    d = float(np.linalg.norm(v))
    u = v / d
    a = (r0**2 - r1**2 + d**2) / (2 * d)
    h = math.sqrt(r0**2 - a**2)
    up = np.array([u[1], -u[0]])
    up = up if up[1] < 0 else -up
    return FRONT_ANKLE + a * u + h * up


def _bottom_hip(alpha: float, phi: float) -> np.ndarray:
    knee = FRONT_ANKLE + SHIN * np.array(
        [math.sin(math.radians(phi)), -math.cos(math.radians(phi))]
    )
    return knee + THIGH * np.array([-math.cos(math.radians(alpha)), -math.sin(math.radians(alpha))])


def lunge_points(
    q: float,
    *,
    alpha: float = 5.0,
    phi: float = 10.0,
    lean: float = 8.0,
    top_front: float = 170.0,
    top_rear: float = 170.0,
) -> dict[str, dict[str, np.ndarray]]:
    """q＝0 站起來、1 蹲到底。回 {"front": 前腿, "rear": 後腿, "body": 其他點} 的 2D (x, y)。"""
    hip = _top_hip(top_front, top_rear) + q * (
        _bottom_hip(alpha, phi) - _top_hip(top_front, top_rear)
    )
    b = math.radians(lean * q)
    up = np.array([math.sin(b), -math.cos(b)])  # 髖→肩，往前（+x）傾 lean*q 度
    shoulder = hip + TORSO * up
    ear = shoulder + up * 0.07
    eye = ear + up * 0.01 + np.array([0.02, 0.0])
    elbow = shoulder + np.array([0.0, 0.12])  # 手臂自然垂著
    return {
        "front": {"hip": hip, "knee": _knee(hip, FRONT_ANKLE), "ankle": FRONT_ANKLE},
        "rear": {"hip": hip, "knee": _knee(hip, REAR_ANKLE), "ankle": REAR_ANKLE},
        "body": {
            "shoulder": shoulder,
            "ear": ear,
            "eye": eye,
            "elbow": elbow,
            "wrist": elbow + np.array([0.0, 0.11]),
        },
    }


def lunge_keypoints(q: float, *, front: str = "left", far_conf: float = 0.9, **kw) -> np.ndarray:
    """(17, 3) 的 (y, x, score)。front 那個標籤是前腿；右邊標籤的腿（髖、膝、踝）信心 far_conf。

    上半身左右兩側只差 0.02（側拍兩側幾乎重疊）；兩個髖同一點，兩條腿各自接到自己的踝。
    """
    rear = "right" if front == "left" else "left"
    pts = lunge_points(q, **kw)
    kp = np.zeros((17, 3), dtype=np.float32)
    for side, leg in ((front, "front"), (rear, "rear")):
        for joint, (x, y) in pts[leg].items():
            kp[KP[f"{side}_{joint}"]] = (y, x, far_conf if side == "right" else 0.9)
    for joint, (x, y) in pts["body"].items():
        kp[KP[f"left_{joint}"]] = (y, x + 0.01, 0.9)
        kp[KP[f"right_{joint}"]] = (y, x - 0.01, 0.9)
    ex, ey = pts["body"]["eye"]
    kp[KP["nose"]] = (ey + 0.01, ex + 0.02, 0.9)
    return kp


def swap_labels(kp: np.ndarray) -> np.ndarray:
    """左右標籤對調（像 MoveNet 把左右認反）：每個成對的點換到另一側的位置，nose 不動。"""
    out = kp.copy()
    for j in PAIRED:
        out[KP[f"left_{j}"]], out[KP[f"right_{j}"]] = kp[KP[f"right_{j}"]], kp[KP[f"left_{j}"]]
    return out


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def pose_sequence(
    *,
    reps: int = 3,
    rep_sec: float = 2.5,
    fps: int = 30,
    lead: float = 1.0,
    hide: Callable[[float, float], bool] | None = None,
    **kw,
) -> list[tuple[float, np.ndarray]]:
    """[(t, keypoints)]：前後各站 lead 秒，中間 reps 下，每下前半蹲下、後半站起來。

    hide(q, u) 是 True 的幀，右膝信心設 0.1（看不到）；u 是這一下走到哪（0–0.5 蹲下、0.5–1 站起來）。
    """
    out = []
    for k in range(round((2 * lead + reps * rep_sec) * fps)):
        t = k / fps
        tr = t - lead
        u = (tr % rep_sec) / rep_sec if 0 <= tr < reps * rep_sec else 0.0
        q = _smooth(u / 0.5) if u <= 0.5 else 1 - _smooth((u - 0.5) / 0.5)
        kp = lunge_keypoints(q, **kw)
        if hide is not None and hide(q, u):
            kp[KP["right_knee"], 2] = 0.1
        out.append((t, kp))
    return out


def mirrored(seq):
    """左右鏡像（x → 1 − x）：人改面向左邊（−x），前腳在左、後腳在右。"""
    out = []
    for t, kp in seq:
        m = kp.copy()
        m[:, 1] = 1.0 - m[:, 1]
        out.append((t, m))
    return out


def count(seq, view: str = "side", rules: ExerciseRules | None = None):
    """照 pipeline 的順序：每幀特徵 → 計次 → 每下 rep row。回 (rows, 每下特徵)。"""
    rules = rules or load_exercise(EX, EXERCISES_DIR)
    counter = RepCounter(rules)
    events = []
    for k, (t, kp) in enumerate(seq):
        feats = frame_features(FramePose(k, t, kp, frame_w=480, frame_h=480), EX, 0.3)
        value, side = counter_feature(feats, rules)
        ev = counter.update(t, value, side, feats)
        if ev is not None:
            events.append(ev)
    rows = [build_rep_row(ev, rules, EX, view, 0.9) for ev in events]
    return rows, [rep_features(ev, rules, EX) for ev in events]


def views_of(seq) -> str:
    ratios = [shoulder_torso_ratio(kp, 480, 480) for _, kp in seq]
    return classify_view(ratios, DEFAULT_VIEW_THRESHOLDS)[0]


def frame(q: float, **kw) -> dict:
    return frame_features(FramePose(0, 0.0, lunge_keypoints(q, **kw), 480, 480), EX, 0.3)


def _check(row, rule_id: str) -> dict:
    return next(c for c in row.rule_checks if c["rule_id"] == rule_id)


# ---- 外掛與規則 ----


def test_plugin_is_just_its_folder():
    assert EX in list_exercises(EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.folder == FOLDER and plugin.rules.exercise == EX
    assert plugin.joints == ("shoulder", "hip", "knee", "ankle")
    assert plugin.counter_joints == ("hip", "knee", "ankle")
    assert plugin.concentric == "increasing"  # 站起來時膝角變大
    assert plugin.set_boundary is None  # 肩膀本來就大幅上下，和深蹲一樣不把關
    c = plugin.rules.counter
    assert (c["feature"], c["direction"], c["side_policy"]) == (
        "knee_angle",
        "down_then_up",
        "deepest",
    )
    assert (c["enter_threshold"], c["exit_threshold"], c["min_frames_in_state"]) == (130, 150, 3)
    assert (c["conf_min"], c["pause_sec"], c["max_invisible_ratio"]) == (0.3, 1.5, 0.3)


def test_rules_cite_the_ace_lunge_pages_and_start_as_proposed():
    """每條都有出處（ACE 的弓箭步頁）和 value_status；只適用側拍與斜拍。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    for r in std.rules:
        assert r.source.url in (ACE_LUNGE, ACE_BLOG) and r.source.read_at == "2026-12-14"
        assert r.value_status == "proposed"
        assert r.applicable_views == ("side", "34")
    got = {r.rule_id: (r.feature, r.op, r.value) for r in std.rules}
    assert got == {
        "lunge_depth": ("min_front_thigh_angle", ">", 20),
        "trunk_lean": ("max_trunk_tilt", ">", 25),
        "front_knee_forward": ("front_shin_tilt_deg", ">", 35),
    }
    by_id = {r.rule_id: r.source.url for r in std.rules}
    assert by_id == {
        "lunge_depth": ACE_LUNGE,
        "trunk_lean": ACE_BLOG,
        "front_knee_forward": ACE_LUNGE,
    }
    assert list(std.unobservable) == UNOBSERVABLE
    assert std.questions == ()  # 沒有題庫（決策模型那站標跳過）


def test_trunk_lean_is_stricter_than_the_squats():
    """沿用 trunk_lean：量的特徵一樣（max_trunk_tilt），門檻比深蹲 50、高腳杯 45 嚴（弓箭步上身要直）。"""
    lean = {
        name: next(
            fc for fc in load_exercise(name, EXERCISES_DIR).form_checks if fc["id"] == "trunk_lean"
        )
        for name in ("squat", "goblet_squat", EX)
    }
    assert {name: (fc["feature"], fc["op"]) for name, fc in lean.items()} == {
        name: ("max_trunk_tilt", ">") for name in lean
    }
    assert lean[EX]["value"] < lean["goblet_squat"]["value"] < lean["squat"]["value"]


def test_rule_ids_do_not_reuse_another_exercises_id_with_a_new_meaning():
    """規則 id 在中文對照表是全域的鍵：新 id 不和別的動作撞名；沿用的 trunk_lean 量的是同一個特徵。"""
    others = {
        (fc["id"], fc["feature"])
        for name in list_exercises(EXERCISES_DIR)
        if name != EX
        for fc in load_exercise(name, EXERCISES_DIR).form_checks
    }
    assert not set(NEW_IDS) & {rid for rid, _ in others}
    assert {feat for rid, feat in others if rid == "trunk_lean"} == {"max_trunk_tilt"}
    other_unobservable = {
        u
        for name in list_exercises(EXERCISES_DIR)
        if name != EX
        for u in load_exercise(name, EXERCISES_DIR).unobservable
    }
    assert not set(NEW_IDS) & other_unobservable  # 也不和看不到的項目撞名
    assert set(UNOBSERVABLE) <= other_unobservable  # 5 個 unobservable 都是現有的 topic，沒有新造


def test_rule_messages_avoid_unobservable_keywords():
    """規則自己的說法不能被 Verifier C2（看不到的項目）擋掉；講到看不到的項目才擋。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    ctx = CheckContext(session={}, rules=rules)
    for fc in rules.form_checks:
        for text in fc["message"].values():
            assert c2({"type": "form", "rule_id": fc["id"], "text": text}, ctx) is None, text
    for said in (
        "後腳腳跟不要離地",  # heel_lift
        "Keep your heels down",
        "前腳腳尖朝正前方",  # toe_alignment
        "脊椎保持中立",  # spine_flexion
        "Keep your spine neutral",
        "上身不要旋轉",  # torso_rotation
        "身體不要扭轉",
        "Don't twist your torso",
        "Avoid torso rotation",
    ):
        assert c2({"type": "form", "rule_id": "trunk_lean", "text": said}, ctx), said


def test_validate_all_and_no_catalog_yet():
    """D4 格式檢查通過；還沒有 catalog.json（上架在 PR5）：目錄列成即將推出、名稱是代號。"""
    assert validate_all(EXERCISES_DIR) == []
    assert not (FOLDER / "catalog.json").exists()
    assert catalog.load(EX, EXERCISES_DIR) is None
    entry = next(e for e in catalog.entries(EXERCISES_DIR) if e["id"] == EX)
    assert entry == catalog.coming_soon(EX)


def test_mcp_serves_rules_and_sources_with_an_empty_question_bank(monkeypatch, tmp_path):
    """經主 MCP server 讀弓箭步的規則、題目（空）、出處總表。"""
    for var in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))

    async def go():
        async with Client(build_main()) as c:
            out = {}
            for kind in ("rules", "questions", "sources"):
                res = await c.read_resource(MOUNTED[kind].format(exercise=EX))
                assert isinstance(res[0], TextResourceContents)
                out[kind] = json.loads(res[0].text)
            return out

    docs = anyio.run(go)
    assert [r["rule_id"] for r in docs["rules"]["rules"]] == RULE_IDS
    assert docs["questions"]["questions"] == [] and docs["questions"]["questions_version"] is None
    by_url = {s["url"]: s["rule_ids"] for s in docs["sources"]["sources"]}
    assert by_url == {ACE_LUNGE: ["lunge_depth", "front_knee_forward"], ACE_BLOG: ["trunk_lean"]}


# ---- 校正紀錄、休息表 ----


@pytest.mark.parametrize("pose", (*POSES, "fake_sine", None))
def test_calibration_is_only_a_record_and_changes_no_threshold(pose):
    """還沒校正：每條 calibrated 是 null、沒有 by_backend，分析時的規則和 rules.json 完全一樣。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    cal = load_calibration(rules, EXERCISES_DIR)
    assert cal is not None and cal["rules_version"] == rules.rules_version
    assert [(r["rule_id"], r["proposed_value"], r["calibrated"]) for r in cal["rules"]] == [
        (fc["id"], fc["value"], None) for fc in rules.form_checks
    ]
    assert all("by_backend" not in r for r in cal["rules"])
    assert rules_for_backend(rules, pose, EXERCISES_DIR) is rules


def test_rest_table_has_its_own_entry():
    entry = rest.load_table()["exercises"][EX]
    got = (entry["base_sec"], entry["range_sec"], entry["value_status"])
    assert got == (90, [60, 120], "proposed")
    advice = rest.compute_rest_advice(EX, "intermediate")
    assert advice["seconds"] == 90 and "fallback" not in advice["reason"]["en"]


# ---- 合成關鍵點：每幀特徵與前腿判斷 ----


def test_synthetic_model_measures_what_it_says():
    """合成模型自己先對：蹲到底時前腿大腿角、小腿傾角、上身前傾量出來就是設定的值；側拍判 side。"""
    f = frame(1.0, alpha=5.0, phi=10.0, lean=8.0)
    assert f["front_thigh_angle"] == pytest.approx(5.0, abs=0.01)
    assert f["front_shin_tilt"] == pytest.approx(10.0, abs=0.01)
    assert f["trunk_tilt"] == pytest.approx(8.0, abs=0.01)
    pts = lunge_points(1.0)
    for leg, side in (("front", "left"), ("rear", "right")):
        want = angle(pts[leg]["hip"], pts[leg]["knee"], pts[leg]["ankle"])
        assert f[f"knee_angle_{side}"] == pytest.approx(want, abs=0.01)
    assert f["knee_angle_left"] < 130 and f["knee_angle_right"] < 130  # 兩膝都約 80–90 度
    top = frame(0.0)
    assert top["knee_angle_left"] == pytest.approx(170.0, abs=0.01)
    assert top["knee_angle_right"] == pytest.approx(170.0, abs=0.01)
    assert views_of(pose_sequence()) == "side"


@pytest.mark.parametrize("front", ["left", "right"])
def test_front_leg_is_the_one_with_the_more_upright_shin(front):
    """每一幀用幾何判斷前腿（小腿對垂直的角度比較小的那條），和左右標籤無關。"""
    for q in (0.6, 0.8, 1.0):
        f = frame(q, front=front, phi=12.0)
        rear = "right" if front == "left" else "left"
        assert f[f"shin_tilt_{front}"] < f[f"shin_tilt_{rear}"]
        assert f["front_shin_tilt"] == f[f"shin_tilt_{front}"]
        assert f["front_thigh_angle"] == f[f"thigh_angle_{front}"]
    assert frame(1.0, front=front, phi=12.0)["front_shin_tilt"] == pytest.approx(12.0, abs=0.01)


def test_front_leg_features_do_not_depend_on_left_right_labels():
    """同一幀左右標籤對調（MoveNet 會認反）：前腿的特徵一樣。"""
    for q in (0.0, 0.5, 1.0):
        kp = lunge_keypoints(q, phi=20.0, alpha=12.0)
        a = frame_features(FramePose(0, 0.0, kp, 480, 480), EX, 0.3)
        b = frame_features(FramePose(0, 0.0, swap_labels(kp), 480, 480), EX, 0.3)
        assert b["front_thigh_angle"] == pytest.approx(a["front_thigh_angle"], abs=1e-9)
        assert b["front_shin_tilt"] == pytest.approx(a["front_shin_tilt"], abs=1e-9)


def test_a_leg_that_is_not_fully_seen_gives_no_front_leg():
    """任一條腿的髖、膝、踝有一點看不到（信心 0.1）：分不出前後腿，前腿特徵是 None；膝角照算看得到的那條。"""
    for j in ("hip", "knee", "ankle"):
        kp = lunge_keypoints(1.0)
        kp[KP[f"right_{j}"], 2] = 0.1
        f = frame_features(FramePose(0, 0.0, kp, 480, 480), EX, 0.3)
        assert f["front_thigh_angle"] is None and f["front_shin_tilt"] is None, j
        assert f["knee_angle_left"] is not None


# ---- 合成關鍵點：計次與每條規則 ----


def test_good_reps_count_and_raise_nothing():
    rows, feats = count(pose_sequence())
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    assert feats[0]["min_front_thigh_angle"] == pytest.approx(5.0, abs=0.5)
    assert feats[0]["front_shin_tilt_deg"] == pytest.approx(10.0, abs=0.5)
    assert feats[0]["max_trunk_tilt"] == pytest.approx(8.0, abs=0.5)
    assert rows[0].min_knee is not None and rows[0].min_knee < 100
    assert {r.side for r in rows} <= {"left", "right"}
    s = rows[0].side
    assert set(rows[0].visible_joints) >= {f"{s}_hip", f"{s}_knee", f"{s}_ankle"}
    for r in rows:
        assert [c["status"] for c in r.rule_checks] == ["ok", "ok", "ok"]


@pytest.mark.parametrize(
    ("kw", "flag"),
    [
        ({"alpha": 35.0}, "lunge_depth"),  # 大腿高於水平 35 度：膝角約 115，照算但不夠深
        ({"lean": 35.0}, "trunk_lean"),  # 上身前傾 35 度
        ({"phi": 45.0}, "front_knee_forward"),  # 前腿小腿前傾 45 度：膝蓋明顯超過腳尖
    ],
)
def test_each_error_raises_only_its_rule(kw, flag):
    rows, _ = count(pose_sequence(**kw))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[flag]] * 3


@pytest.mark.parametrize(
    "kw",
    [
        {"alpha": 15.0},  # 大腿高於水平 15 度：還在 20 以內
        {"lean": 20.0},  # 前傾 20 度：還在 25 以內
        {"phi": 30.0},  # 小腿前傾 30 度：還在 35 以內（ACE：小腿「稍微前傾」是正常的）
    ],
)
def test_small_deviations_are_not_flagged(kw):
    rows, _ = count(pose_sequence(**kw))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


@pytest.mark.parametrize("front", ["left", "right"])
def test_either_foot_in_front_gives_the_same_result(front):
    """左腳在前、右腳在前：前腿特徵、標旗都一樣。"""
    rows, feats = count(pose_sequence(front=front, phi=45.0))
    assert [r.flags for r in rows] == [["front_knee_forward"]] * 3
    assert [round(f["front_shin_tilt_deg"], 6) for f in feats] == [
        round(f["front_shin_tilt_deg"], 6) for f in count(pose_sequence(front="left", phi=45.0))[1]
    ]
    assert feats[0]["front_shin_tilt_deg"] == pytest.approx(45.0, abs=0.5)


def test_left_right_labels_flipping_every_other_frame_change_nothing():
    """MoveNet 每隔一幀把左右認反：計次、前腿特徵、標旗和沒認反時一樣。"""
    seq = pose_sequence(alpha=35.0)
    flipped = [(t, swap_labels(kp) if k % 2 else kp) for k, (t, kp) in enumerate(seq)]
    rows, feats = count(seq)
    rows_f, feats_f = count(flipped)
    assert [r.counted for r in rows_f] == [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows_f] == [r.flags for r in rows] == [["lunge_depth"]] * 3
    for a, b in zip(feats, feats_f, strict=True):
        assert b["min_front_thigh_angle"] == pytest.approx(a["min_front_thigh_angle"], abs=1e-6)
        assert b["front_shin_tilt_deg"] == pytest.approx(a["front_shin_tilt_deg"], abs=1e-6)


@pytest.mark.parametrize("front", ["left", "right"])
def test_far_leg_hidden_makes_the_front_leg_rules_low_confidence(front):
    """遠端那條腿（右邊標籤）看不到（信心 0.1）：分不出前後腿，深度和前膝兩條是 unobservable／low_confidence、
    不標旗；上身前傾照判；計次用看得到的那條腿照數。右邊是後腿（front=left）或前腿（front=right）都一樣。
    前腿小腿前傾 45 度：兩條腿都看得到時會標 front_knee_forward（test_each_error_raises_only_its_rule）。"""
    rows, feats = count(pose_sequence(front=front, phi=45.0, far_conf=0.1))
    assert [r.counted for r in rows] == [True, True, True]
    assert {r.side for r in rows} == {"left"}
    assert all(
        f["min_front_thigh_angle"] is None and f["front_shin_tilt_deg"] is None for f in feats
    )
    assert [r.flags for r in rows] == [[], [], []]
    for r in rows:
        for rid in ("lunge_depth", "front_knee_forward"):
            assert (
                _check(r, rid)["status"],
                _check(r, rid)["reason"],
                _check(r, rid)["value"],
            ) == (
                "unobservable",
                "low_confidence",
                None,
            )
        assert _check(r, "trunk_lean")["status"] == "ok"
        assert not {"right_knee", "right_ankle"} & set(r.visible_joints)


def _front_leg_rules(row) -> list[tuple[str, str | None, float | None]]:
    return [
        (_check(row, rid)["status"], _check(row, rid)["reason"], _check(row, rid)["value"])
        for rid in ("lunge_depth", "front_knee_forward")
    ]


def _unseen_ratio(seq) -> float:
    """第一下裡分不出前腿（前腿特徵是 None）的幀佔幾成（和計次的 max_invisible_ratio 同一個分母：這一下的幀）。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    counter = RepCounter(rules)
    for k, (t, kp) in enumerate(seq):
        feats = frame_features(FramePose(k, t, kp, frame_w=480, frame_h=480), EX, 0.3)
        ev = counter.update(t, *counter_feature(feats, rules), feats)
        if ev is not None:
            return sum(f["front_thigh_angle"] is None for _, f in ev.window) / len(ev.window)
    raise AssertionError("no rep")


def test_front_leg_unseen_for_much_of_the_rep_is_low_confidence():
    """蹲低那段（q > 0.6，約這一下一半的幀）右膝看不到：分不出前腿的幀超過 max_invisible_ratio（0.3）。
    改前只從站高的幀挑最低點，前腿大腿量成 25.2 度（實際 5 度）、誤標 lunge_depth；
    改後深度和前膝兩條判看不到（low_confidence），不標旗。上身前傾照判、3 下照數。"""
    seq = pose_sequence(hide=lambda q, u: q > 0.6)
    assert _unseen_ratio(seq) > 0.3
    rows, feats = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    for r, f in zip(rows, feats, strict=True):
        assert f["min_front_thigh_angle"] is None and f["front_shin_tilt_deg"] is None
        assert _front_leg_rules(r) == [("unobservable", "low_confidence", None)] * 2
        assert _check(r, "trunk_lean")["status"] == "ok"


def test_front_leg_unseen_only_at_the_bottom_is_low_confidence():
    """只有最低那一小段（q > 0.9）看不到：比例不到 0.3，但蹲最低的地方（髖最低那幀前後 2 幀）分不出前腿。
    大腿實際 17 度（沒超過 20），改前從旁邊的幀挑到 20.9 度、誤標 lunge_depth；改後判看不到。
    （看不到的是右膝，計次那條腿的膝角在最低點也缺，所以不能拿膝角找最低點。）"""
    seq = pose_sequence(alpha=17.0, hide=lambda q, u: q > 0.9)
    assert _unseen_ratio(seq) < 0.3
    rows, feats = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    for r, f in zip(rows, feats, strict=True):
        assert f["min_front_thigh_angle"] is None and f["front_shin_tilt_deg"] is None
        assert _front_leg_rules(r) == [("unobservable", "low_confidence", None)] * 2


@pytest.mark.parametrize(
    "hide",
    [
        lambda q, u: u < 0.5 and 0.15 < q < 0.4,  # 蹲下途中一小段
        lambda q, u: q > 0.995,  # 最低點那 3 幀：前後 2 幀內還有看得到的
    ],
)
def test_front_leg_unseen_briefly_still_measures(hide):
    """看不到的只有一小段、最低點附近看得到：深度和前膝照量（和沒遮的 5、10 度差不到 1 度）。"""
    seq = pose_sequence(hide=hide)
    assert 0 < _unseen_ratio(seq) < 0.3
    rows, feats = count(seq)
    assert [r.flags for r in rows] == [[], [], []]
    for r, f in zip(rows, feats, strict=True):
        assert f["min_front_thigh_angle"] == pytest.approx(5.0, abs=1.0)
        assert f["front_shin_tilt_deg"] == pytest.approx(10.0, abs=1.0)
        assert [s for s, _, _ in _front_leg_rules(r)] == ["ok", "ok"]


@pytest.mark.parametrize("flip", [False, True])
def test_front_knee_behind_the_ankle_is_not_flagged(flip):
    """前腿小腿往後倒 40 度（膝在踝後面）：改前不分前後傾，量成 40 度、標 front_knee_forward
    （提示「前膝不要往前推」，方向講反）。改後有正負號：往後是負的，不標。人面向左（鏡像）也一樣。"""
    seq = pose_sequence(phi=-40.0)
    rows, feats = count(mirrored(seq) if flip else seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    for r, f in zip(rows, feats, strict=True):
        assert f["front_shin_tilt_deg"] == pytest.approx(-40.0, abs=0.5)
        assert _check(r, "front_knee_forward")["status"] == "ok"


@pytest.mark.parametrize("flip", [False, True])
def test_front_knee_ahead_of_the_ankle_is_unchanged_either_facing(flip):
    """膝在踝前面（往前傾）：值和改前一樣（不分正負時的角度），45 度照標；人面向左也一樣。
    前端 engine.ts 量的是小腿傾角的絕對值，膝在踝前面時兩邊相同。"""
    for phi, flags in ((45.0, ["front_knee_forward"]), (10.0, []), (30.0, [])):
        seq = pose_sequence(phi=phi)
        rows, feats = count(mirrored(seq) if flip else seq)
        assert [r.flags for r in rows] == [flags] * 3, phi
        assert all(f["front_shin_tilt_deg"] == pytest.approx(phi, abs=0.5) for f in feats), phi


def test_front_shin_lean_needs_the_feet_split_front_to_back():
    """面向看兩腳踝：前腳踝在哪一邊，人就面向哪一邊。兩腳踝前後分不開（水平距離不到前腿小腿長的一半）
    ⇒ 判不出面向，有正負號的前傾是 None（前膝那條判看不到）；分得開時照量。"""
    kp = lunge_keypoints(1.0, phi=10.0)
    f = frame_features(FramePose(0, 0.0, kp, 480, 480), EX, 0.3)
    assert f["front_shin_lean"] == pytest.approx(10.0, abs=0.01)
    together = kp.copy()
    together[KP["right_ankle"], 1] = together[KP["left_ankle"], 1] - 0.05  # 後腳踝移到前腳踝旁邊
    g = frame_features(FramePose(0, 0.0, together, 480, 480), EX, 0.3)
    assert g["front_shin_tilt"] is not None  # 前腿還分得出來
    assert g["front_shin_lean"] is None


def test_front_view_is_not_judged():
    """規則只適用側拍與斜拍；正面拍到的一下照數、不評。"""
    rows, _ = count(pose_sequence(alpha=35.0, lean=35.0, phi=45.0), view="front")
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


@pytest.mark.parametrize("top_rear", [160.0, 175.0])
def test_standing_up_with_both_knees_over_150_counts(top_rear):
    """站起來時 deepest 看的是兩膝裡比較彎的那個：後膝 160、175 度都過放開門檻 150，3 下都數到。"""
    rows, _ = count(pose_sequence(top_rear=top_rear))
    assert [r.counted for r in rows] == [True, True, True]


def test_back_knee_left_bent_at_the_top_is_the_known_limit():
    """後膝站起來時還彎在 145 度（沒過放開門檻 150）：一下都結束不了，數不到。

    deepest 每幀取比較彎的那條腿（同深蹲，goblet_squat.md 的 coachmisch 那下），所以兩膝都要過 150 才算站起來。
    合成的站直（兩膝 170 度）量得到 170，放開門檻照 Pūioio 的 150 不改；真片若常見後膝站不直，
    校正（X2）時再看要不要降（docs/standards/lunge.md「放開門檻」）。這支鎖住現況。
    """
    rows, _ = count(pose_sequence(top_rear=145.0))
    assert sum(r.counted for r in rows) == 0


def test_shallow_lunge_is_partial_range_and_lunge_depth():
    """前腿大腿只到高於水平 52 度（前膝約 132 度、後膝約 165 度，沒低於 130）：
    不計入（partial_range），規則照跑，標 lunge_depth。"""
    rows, feats = count(pose_sequence(alpha=52.0))
    assert [r.counted for r in rows] == [False, False, False]
    assert all(f["min_front_thigh_angle"] == pytest.approx(52.0, abs=1.0) for f in feats)
    assert [r.flags for r in rows] == [["partial_range", "lunge_depth"]] * 3


# ---- 整條分析：analyze_video 選 lunge ----


class LungeFakePose:
    """第 k 次呼叫回第 k 幀的合成弓箭步（不看影像），座標是全幀的。"""

    input_size = 192

    def __init__(self, seq):
        self.seq = [kp for _, kp in seq]
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        k = min(self.calls, len(self.seq) - 1)
        self.calls += 1
        return self.seq[k]


class LungeFakeBackend:
    """照 vision/backends/fake.py 的組法：假姿勢＋全幀 tracker（lost_frames=0）＋平滑。"""

    name = "fake_lunge"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, seq):
        self.tracker = PrimaryPersonTracker(
            LungeFakePose(seq), TrackerConfig(lost_frames=0), KeypointSmoother()
        )

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        return self.tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict[str, Any]:
        return {"pose": self.name, "onnx": None, "threads": 1}

    def close(self) -> None:
        """沒有要釋放的東西。"""


def _blank_video(path: Path, n_frames: int, fps: int = 30) -> Path:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"mp4v"), fps, (480, 480))
    for i in range(n_frames):
        img = np.full((480, 480, 3), 40, np.uint8)
        cv2.circle(img, (240, 240), 20 + i % 50, (200, 200, 200), -1)
        w.write(img)
    w.release()
    return path


def test_analyze_video_with_lunge(tmp_path):
    """動作選 lunge 跑 analyze_video：2 下好、1 下前膝太往前 ⇒ 數到 3 下，只有第 3 下標 front_knee_forward。"""
    seq = pose_sequence(reps=2)
    t_end = seq[-1][0]
    seq += [(t_end + t, kp) for t, kp in pose_sequence(reps=1, phi=45.0)]
    video = _blank_video(tmp_path / "lunge.mp4", len(seq))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(video, EX, settings=settings, pose_model=LungeFakeBackend(seq))
    s = res.session
    assert s["exercise"] == EX and s["summary"]["reps_counted"] == 3
    assert [r["flags"] for r in s["reps"]] == [[], [], ["front_knee_forward"]]
    assert {r["view"] for r in s["reps"]} == {"side"}
    assert all(r["reject_reason"] is None for r in s["reps"])
    assert res.json_path is not None and res.json_path.is_file()
