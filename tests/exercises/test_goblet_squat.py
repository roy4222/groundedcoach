"""ROY-612 高腳杯深蹲：外掛、規則、題庫、目錄、校正紀錄，以及合成關鍵點走完整條分析。

這裡只用合成關鍵點（這台沒有影片和姿勢模型）。真影片的驗收（2 支 CC BY 影片的程式計次、
每下數據表）照 docs/standards/goblet_squat.md 的「驗收步驟」在 Mac mini 跑。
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
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row, rep_features
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.exercises import list_exercises, load_plugin
from groundedcoach.mcp import build_main
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, FramePose
from groundedcoach.standards.loader import load_standards, validate_all
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS
from tests.fixtures.counting.synth import squat_sequence

EX = "goblet_squat"
FOLDER = EXERCISES_DIR / EX
ACE = "https://www.acefitness.org/resources/everyone/exercise-library/362/goblet-squat/"
NASM = "https://www.nasm.org/resource-center/exercise-library/goblet-squat"
RULE_IDS = ["depth_shallow", "trunk_lean", "hip_rise_first"]
CONTRACT = json.loads((REPO_ROOT / "contracts" / "mcp" / "standards.json").read_text("utf-8"))
MOUNTED = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in CONTRACT["resources"]}


def _json(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text(encoding="utf-8"))


# ---- 合成側拍：踝固定，依大腿角 alpha、小腿前傾 theta、軀幹前傾 phi 往上疊 ----

SHIN, THIGH, TORSO = 0.16, 0.16, 0.20
ANKLE = (0.45, 0.82)  # 正方形相對座標 (x, y)；人面向 +x


def _knee(theta: float) -> tuple[float, float]:
    t = math.radians(theta)
    return ANKLE[0] + SHIN * math.sin(t), ANKLE[1] - SHIN * math.cos(t)


def _hip(alpha: float, theta: float) -> tuple[float, float]:
    kx, ky = _knee(theta)
    a = math.radians(alpha)
    return kx - THIGH * math.cos(a), ky - THIGH * math.sin(a)


def goblet_keypoints(alpha: float, theta: float, phi: float, x_scale: float = 1.0) -> np.ndarray:
    """alpha：大腿高於水平幾度（站直 90、平行 0）；x_scale < 1 模擬斜拍（水平方向被壓扁）。"""
    hx, hy = _hip(alpha, theta)
    p = math.radians(phi)
    sx, sy = hx + TORSO * math.sin(p), hy - TORSO * math.cos(p)
    pts = {
        "ankle": ANKLE,
        "knee": _knee(theta),
        "hip": (hx, hy),
        "shoulder": (sx, sy),
        "elbow": (sx + 0.05, sy + 0.06),  # 啞鈴抱在胸前
        "wrist": (sx + 0.06, sy + 0.02),
        "ear": (sx + 0.01, sy - 0.06),
        "eye": (sx + 0.03, sy - 0.07),
    }
    kp = np.zeros((17, 3), dtype=np.float32)
    for joint, (x, y) in pts.items():
        for side, dz in (("left", 0.01), ("right", -0.01)):  # 側拍兩側幾乎重疊
            kp[KP[f"{side}_{joint}"]] = (y, ANKLE[0] + (x + dz - ANKLE[0]) * x_scale, 0.9)
    kp[KP["nose"]] = (sy - 0.06, ANKLE[0] + (sx + 0.05 - ANKLE[0]) * x_scale, 0.9)
    return kp


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def rep_angles(u: float, bottom: tuple[float, float, float], hip_first: bool = False):
    """一下的進度 u（0–1，前半下蹲、後半起身）→ (alpha, theta, phi)。站姿 (90, 0, 5)。

    hip_first：起身的前 40% 只有髖往上、肩膀高度不動（軀幹因此更前傾），之後一起站起來。
    """
    a_b, t_b, p_b = bottom
    stand = (90.0, 0.0, 5.0)
    if u <= 0.5 or not hip_first:
        k = _smooth(u / 0.5) if u <= 0.5 else 1 - _smooth((u - 0.5) / 0.5)
        return tuple(s + k * (b - s) for s, b in zip(stand, bottom, strict=True))
    s = (u - 0.5) / 0.5
    sh_y = _hip(a_b, t_b)[1] - TORSO * math.cos(math.radians(p_b))

    def lean(alpha: float) -> float:  # 肩膀高度不動時的軀幹前傾
        return math.degrees(math.acos((_hip(alpha, t_b)[1] - sh_y) / TORSO))

    a_mid = 10.0
    if s <= 0.4:
        a = a_b + _smooth(s / 0.4) * (a_mid - a_b)
        return a, t_b, lean(a)
    q = _smooth((s - 0.4) / 0.6)
    return a_mid + q * (90 - a_mid), t_b * (1 - q), lean(a_mid) + q * (5.0 - lean(a_mid))


def pose_sequence(bottom, *, reps=3, rep_sec=2.5, fps=30, lead=1.0, hip_first=False, x_scale=1.0):
    """[(t, keypoints)]：前後各站 lead 秒，中間 reps 下。"""
    out = []
    for k in range(round((2 * lead + reps * rep_sec) * fps)):
        t = k / fps
        tr = t - lead
        u = (tr % rep_sec) / rep_sec if 0 <= tr < reps * rep_sec else 0.0
        out.append((t, goblet_keypoints(*rep_angles(u, bottom, hip_first), x_scale=x_scale)))
    return out


def count(seq, view="side"):
    """照 pipeline 的順序：每幀特徵 → 計次 → 每下 rep row。回 (rows, 每下特徵)。"""
    rules = load_exercise(EX, EXERCISES_DIR)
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


GOOD = (-5.0, 35.0, 30.0)  # 大腿低於平行 5 度、小腿前傾 35、軀幹前傾 30


# ---- 外掛與規則 ----


def test_plugin_is_just_its_folder():
    assert EX in list_exercises(EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.folder == FOLDER and plugin.rules.exercise == EX
    assert plugin.joints == ("shoulder", "hip", "knee", "ankle")
    assert plugin.counter_joints == ("hip", "knee", "ankle")
    assert plugin.concentric == "increasing"
    assert plugin.rules.counter["feature"] == "knee_angle"


def test_rules_cite_the_goblet_pages_and_start_as_proposed():
    """每條都有出處（ACE／NASM 的高腳杯深蹲頁）和 value_status；新門檻從提案值起步。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    squat_urls = {r.source.url for r in load_standards("squat", EXERCISES_DIR).rules}
    for r in std.rules:
        assert r.source.url in (ACE, NASM) and r.source.url not in squat_urls
        assert r.source.read_at == "2026-12-11"
        assert r.value_status == "proposed"
        assert r.applicable_views == ("side", "34")
    got = {r.rule_id: (r.feature, r.op, r.value) for r in std.rules}
    assert got == {
        "depth_shallow": ("min_thigh_angle", ">", 15),
        "trunk_lean": ("max_trunk_tilt", ">", 45),
        "hip_rise_first": ("hip_shoulder_rise_ratio", ">", 1.5),
    }
    assert std.rules[2].extra == {"min_duration_sec": 0.2}


def test_knee_valgus_is_only_a_reminder():
    """膝蓋內夾：沒有規則、沒有題目（不判定），列在看不到的項目，目錄裡只當提醒。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert not [r for r in std.rules if "valgus" in r.rule_id or "knee_dist" in r.feature]
    assert not [q for q in std.questions if "valgus" in q.question_id]
    assert "knee_valgus_from_side" in std.unobservable
    reminder = [c for c in _json("catalog.json")["cues"] if "toes" in c["en"]]
    assert (
        len(reminder) == 1
        and "reminder only" in reminder[0]["en"]
        and "只提醒" in reminder[0]["zh"]
    )


def test_question_bank_passes_the_d4_check():
    """1 題可見性（是非題、不對到規則）＋每條規則 1 題判斷（單選、含 cannot_tell）。"""
    assert validate_all(EXERCISES_DIR) == []
    std = load_standards(EX, EXERCISES_DIR)
    visibility = [q for q in std.questions if q.type == "noul" and q.maps_to_rule is None]
    judged = [q for q in std.questions if q.maps_to_rule is not None]
    assert [q.question_id for q in visibility] == ["lower_body_visible"]
    assert len(visibility) + len(judged) == len(std.questions)
    assert [q.maps_to_rule for q in judged] == RULE_IDS
    rules = {r.rule_id: r for r in std.rules}
    for q in judged:
        assert q.maps_to_rule is not None
        rule = rules[q.maps_to_rule]
        assert q.type == "choice" and "cannot_tell" in q.criteria and len(q.criteria) >= 3
        assert q.source == rule.source
        assert set(q.applicable_views) <= set(rule.applicable_views)


def test_mcp_serves_rules_questions_and_sources(monkeypatch, tmp_path):
    """驗收 (3)：經主 MCP server（D1a build_main）讀高腳杯深蹲的規則、題目、出處總表。"""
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
    rules = docs["rules"]
    assert rules["exercise"] == EX and [r["rule_id"] for r in rules["rules"]] == RULE_IDS
    assert {r["value_status"] for r in rules["rules"]} == {"proposed"}
    assert all(r["source"]["url"] in (ACE, NASM) for r in rules["rules"])
    assert [q["question_id"] for q in docs["questions"]["questions"]] == [
        "lower_body_visible",
        *RULE_IDS,
    ]
    by_url = {s["url"]: s for s in docs["sources"]["sources"]}
    assert by_url[NASM]["rule_ids"] == RULE_IDS and by_url[ACE]["question_ids"] == [
        "lower_body_visible"
    ]


# ---- 目錄、校正紀錄 ----


def test_catalog_follows_the_c1c_shape():
    """C1c 的 catalog 一筆（strictObject：不多塞鍵）；常見錯誤都對到規則。"""
    c = _json("catalog.json")
    keys = {"id", "name", "status", "camera", "cues", "common_errors", "rest_sec_by_level"}
    assert set(c) == keys | {"motion_id"}
    assert c["id"] == EX and c["status"] == "available" and c["motion_id"] is None
    texts = [c["name"], c["camera"]["tips"], *c["cues"], *(e["label"] for e in c["common_errors"])]
    assert all(set(t) == {"en", "zh"} and t["en"].strip() and t["zh"].strip() for t in texts)
    assert set(c["camera"]) == {"views", "must_include", "tips"}
    assert c["camera"]["views"] == ["side", "34"]
    assert set(c["camera"]["must_include"]) <= {"head", "hips", "feet"}
    assert [e["rule_id"] for e in c["common_errors"]] == RULE_IDS
    assert all(set(e) == {"rule_id", "label"} for e in c["common_errors"])
    rest = c["rest_sec_by_level"]
    assert set(rest) == {"beginner", "intermediate", "advanced"}
    assert all(isinstance(v, int) and v >= 0 for v in rest.values())


def _check_calibration(cal: dict[str, Any], rules: dict[str, Any]) -> None:
    """PM 12/11：校正值只寫 calibration.json；rules.json 永遠是提案值、狀態 proposed。"""
    assert (cal["exercise"], cal["rules_version"]) == (EX, rules["rules_version"])
    assert [r["rule_id"] for r in cal["rules"]] == [fc["id"] for fc in rules["form_checks"]]
    for rec, fc in zip(cal["rules"], rules["form_checks"], strict=True):
        assert (fc["value"], fc["value_status"]) == (rec["proposed_value"], "proposed")
        got = rec["calibrated"]
        if got is not None:
            value = got.get("value") if isinstance(got, dict) else None
            assert isinstance(value, int | float) and not isinstance(value, bool), rec
            assert math.isfinite(value), rec


def test_calibration_record_matches_the_rules():
    """不論有沒有校正：rules.json 的門檻＝提案值、狀態 proposed；calibrated 是 null 或有數字 value 的物件。"""
    _check_calibration(_json("calibration.json"), _json("rules.json"))


def test_x2_fills_only_calibration_json():
    """PM 12/11：X2 校正後只在 calibration.json 填 calibrated，rules.json 不動。"""
    cal, rules = _json("calibration.json"), _json("rules.json")
    cal["rules"][0]["calibrated"] = {"value": 18}
    _check_calibration(cal, rules)  # rules.json 不動：過
    moved = json.loads(json.dumps(rules))
    moved["form_checks"][0].update(value=18, value_status="calibrated")
    with pytest.raises(AssertionError):  # 校正值寫進 rules.json：擋
        _check_calibration(cal, moved)
    cal["rules"][1]["calibrated"] = {"value": "45"}
    with pytest.raises(AssertionError):  # calibrated 沒有數字 value：擋
        _check_calibration(cal, rules)


# ---- 計次選哪條腿（和 squat 一樣用 deepest，ROY-713） ----

# 左腿（側面）膝角 175→69→175，5 下、每下 2 秒、30 fps（和 tests/counting/test_squat_side.py 同一組）
SIDE_REPS = 5
LEFT_KNEE = squat_sequence(SIDE_REPS, 30.0, 69.0, 175.0, 2.0)


def _count_by_side(
    rules: ExerciseRules,
    right_knee: Callable[[int, float], float | None],
    conf_left: float,
    conf_right: float,
) -> int:
    """counter_feature → RepCounter（和 pipeline 同一條）；right_knee(i, t) 給右腿膝角。"""
    rc, n = RepCounter(rules), 0
    for i, (t, left) in enumerate(LEFT_KNEE):
        f = {"knee_angle_left": left, "knee_angle_right": right_knee(i, t)}
        f.update(side_conf_left=conf_left, side_conf_right=conf_right)
        value, side = counter_feature(f, rules)
        ev = rc.update(t, value, side, f)
        n += bool(ev is not None and ev.counted)
    return n


def _with_policy(policy: str) -> ExerciseRules:
    rules = load_exercise(EX, EXERCISES_DIR)
    rules.counter["side_policy"] = policy
    return rules


def test_counter_uses_deepest_like_squat():
    rules = load_exercise(EX, EXERCISES_DIR)
    squat = load_exercise("squat", EXERCISES_DIR)
    assert rules.counter["side_policy"] == squat.counter["side_policy"] == "deepest"
    assert rules.counter["side_conf_margin"] == squat.counter["side_conf_margin"]
    assert rules.rules_version == "0.2.0"


def test_mediapipe_like_legs_count_the_bent_leg():
    """MediaPipe 兩腿信心都約 0.99，朝鏡頭的右腿被縮短、2D 膝角一直約 170 度。

    "best" 只看信心，選到右腿，一下都不算（Mac mini 期中 barbelllogic：MediaPipe 3 下、參考 8 下）。
    """

    def right(i: int, _t: float) -> float:
        return 170.0 + 4.0 * math.sin(i / 7.0)

    assert _count_by_side(load_exercise(EX, EXERCISES_DIR), right, 0.990, 0.995) == SIDE_REPS
    assert _count_by_side(_with_policy("best"), right, 0.990, 0.995) == 0


def test_movenet_like_far_leg_jitter_is_ignored():
    """兩腿信心差 0.4（像 MoveNet 側拍遠的腿被擋）：遠的右腿站著時亂跳到 100 度，deepest 和 best 一樣只看近的腿。

    真片上 MoveNet 兩腿信心也常差不到 0.1，那時一樣會換腿（goblet_squat.md「MediaPipe 與計次選腿」）。"""

    def right(i: int, t: float) -> float | None:
        return 100.0 if 0.1 <= t < 0.9 else LEFT_KNEE[i][1]

    assert _count_by_side(load_exercise(EX, EXERCISES_DIR), right, 0.8, 0.4) == SIDE_REPS
    assert _count_by_side(_with_policy("best"), right, 0.8, 0.4) == SIDE_REPS
    assert _count_by_side(_with_policy("min"), right, 0.8, 0.4) > SIDE_REPS  # 對照：min 會多算


# ---- 合成關鍵點：計次與每條規則 ----


def test_good_reps_count_and_raise_nothing():
    rows, feats = count(pose_sequence(GOOD))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    assert feats[0]["min_thigh_angle"] == pytest.approx(-5.0, abs=0.5)
    assert rows[0].min_knee == pytest.approx(50.0, abs=1.0)  # rep row 的期中欄位照填


@pytest.mark.parametrize(
    ("bottom", "hip_first", "flag"),
    [
        ((35.0, 25.0, 25.0), False, "depth_shallow"),  # 大腿停在平行上方 35 度
        ((-5.0, 35.0, 60.0), False, "trunk_lean"),
        ((-5.0, 35.0, 15.0), True, "hip_rise_first"),  # 起身先抬髖；最大前傾 41 度，沒到 45
    ],
)
def test_each_error_raises_only_its_rule(bottom, hip_first, flag):
    rows, _ = count(pose_sequence(bottom, hip_first=hip_first))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[flag]] * 3


def test_depth_uses_the_thigh_not_the_knee_angle():
    """膝蓋往前多時，膝角已經 70 度（徒手深蹲的 100 度門檻會放過），大腿卻還高於平行 25 度。"""
    rows, feats = count(pose_sequence((25.0, 45.0, 25.0)))
    assert rows[0].min_knee == pytest.approx(70.0, abs=1.0)
    squat_rules = load_exercise("squat", EXERCISES_DIR).form_checks
    squat_depth = next(fc for fc in squat_rules if fc["id"] == "depth_shallow")
    assert (squat_depth["feature"], squat_depth["op"]) == ("min_knee", ">")
    assert not rows[0].min_knee > squat_depth["value"]
    assert feats[0]["min_thigh_angle"] == pytest.approx(25.0, abs=0.5)
    assert [r.flags for r in rows] == [["depth_shallow"]] * 3


@pytest.mark.parametrize("alpha", [0.0, -10.0, 20.0])
def test_thigh_angle_keeps_its_sign_when_the_body_turns(alpha):
    """斜拍（水平方向壓扁）：平行還是 0、低於平行還是負的；高於平行會被放大，只會更嚴。"""
    side = frame_features(FramePose(0, 0.0, goblet_keypoints(alpha, 35, 30), 480, 480), EX, 0.3)
    turned = goblet_keypoints(alpha, 35, 30, x_scale=0.7)
    angle_34 = frame_features(FramePose(0, 0.0, turned, 480, 480), EX, 0.3)["thigh_angle_left"]
    assert side["thigh_angle_left"] == pytest.approx(alpha, abs=0.01)
    assert angle_34 is not None
    if alpha == 0.0:
        assert angle_34 == pytest.approx(0.0, abs=0.01)
    else:
        assert math.copysign(1, angle_34) == math.copysign(1, alpha)
        assert abs(angle_34) > abs(alpha)


def test_front_view_is_not_judged():
    """規則只適用側拍與斜拍；正面拍到的一下不評。"""
    rows, _ = count(pose_sequence((35.0, 25.0, 60.0)), view="front")
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


# ---- 整條分析：analyze_video 選 goblet_squat ----


class GobletFakePose:
    """第 k 次呼叫回第 k 幀的合成高腳杯深蹲（不看影像），座標是全幀的。"""

    input_size = 192

    def __init__(self, seq):
        self.seq = [kp for _, kp in seq]
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        k = min(self.calls, len(self.seq) - 1)
        self.calls += 1
        return self.seq[k]


class GobletFakeBackend:
    """照 vision/backends/fake.py 的組法：假姿勢＋全幀 tracker（lost_frames=0）＋平滑。"""

    name = "fake_goblet"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, seq):
        self.tracker = PrimaryPersonTracker(
            GobletFakePose(seq), TrackerConfig(lost_frames=0), KeypointSmoother()
        )

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        return self.tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict[str, Any]:
        return {"pose": self.name, "onnx": None, "threads": 1}

    def close(self) -> None:
        """沒有要釋放的東西。"""


def _blank_video(path: Path, n_frames: int, fps: int = 30) -> Path:
    w = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"mp4v"), fps, (640, 480))
    for i in range(n_frames):
        frame = np.full((480, 640, 3), 40, np.uint8)
        cv2.circle(frame, (320, 240), 20 + i % 50, (200, 200, 200), -1)
        w.write(frame)
    w.release()
    return path


def test_analyze_video_with_goblet_squat(tmp_path):
    """動作選 goblet_squat 跑 analyze_video：2 下好、1 下太淺 ⇒ 數到 3 下，只有第 3 下標深度不足。"""
    seq = pose_sequence(GOOD, reps=2, lead=1.0)
    shallow = pose_sequence((35.0, 25.0, 25.0), reps=1, lead=1.0)
    t_end = seq[-1][0]
    seq += [(t_end + t, kp) for t, kp in shallow]
    video = _blank_video(tmp_path / "goblet.mp4", len(seq))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(video, EX, settings=settings, pose_model=GobletFakeBackend(seq))
    s = res.session
    assert s["exercise"] == EX and s["summary"]["reps_counted"] == 3
    assert [r["flags"] for r in s["reps"]] == [[], [], ["depth_shallow"]]
    assert {r["view"] for r in s["reps"]} == {"side"}
    assert res.json_path is not None and res.json_path.is_file()
    assert res.csv_path is not None and res.csv_path.is_file()


def _foreshortened_right_leg(seq, score: float = 0.95):
    """像 MediaPipe 側拍：右腿朝鏡頭、2D 看起來幾乎打直（膝角約 170 度），信心還比左腿（0.9）高一點。"""
    out = []
    for t, kp in seq:
        kp = kp.copy()
        hy, hx = (float(v) for v in kp[KP["right_hip"], :2])
        kp[KP["right_hip"], 2] = score
        kp[KP["right_knee"]] = (hy + THIGH, hx + 0.014, score)
        kp[KP["right_ankle"]] = (hy + 2 * THIGH, hx, score)
        out.append((t, kp))
    return out


@pytest.mark.parametrize(("policy", "want"), [(None, 3), ("best", 0)])
def test_analyze_video_counts_the_bent_leg(tmp_path, policy, want):
    """走 analyze_video（外掛自己的 side_conf、tracker、平滑都是真的）：repo 的規則（deepest）數到 3 下，
    改回 best 就選到打直的右腿、一下都不算。"""
    seq = _foreshortened_right_leg(pose_sequence(GOOD, reps=3, lead=1.0))
    video = _blank_video(tmp_path / "goblet.mp4", len(seq))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    rules = load_exercise(EX, EXERCISES_DIR) if policy is None else _with_policy(policy)
    res = analyze_video(
        video, EX, settings=settings, pose_model=GobletFakeBackend(seq), rules=rules
    )
    assert res.session["summary"]["reps_counted"] == want
    if policy is None:  # 深度等規則看的是彎的左腿：好動作不被標
        assert [(r.side, r.flags) for r in res.rows] == [("left", [])] * 3


# ---- Form Judge（ROY-606）：題庫問得起來 ----

SESSION_FIXTURE = REPO_ROOT / "contracts" / "fixtures" / "session" / "bicep_curl.json"
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼


def test_form_judge_asks_the_goblet_questions(tmp_path, monkeypatch):
    """經主 MCP 呼叫 judge_ask_rep（假模型）：可見性題自動帶上，三題判斷題照題庫的選項回答。

    假模型沒給腳本時單選題選第一個選項（＝沒毛病），所以每題的第一個選項要是好的那個。
    """
    session = json.loads(SESSION_FIXTURE.read_text("utf-8"))  # C1 範例，每下都是斜拍（34）
    session["exercise"] = EX
    runs = tmp_path / "runs"
    for k in session["keyframes"]:
        (runs / k["ref"]).parent.mkdir(parents=True, exist_ok=True)
        (runs / k["ref"]).write_bytes(JPEG)
    (runs / "sessions").mkdir(parents=True)
    (runs / "sessions" / f"{session['session_id']}.json").write_text(json.dumps(session), "utf-8")
    shallow = {"below_knee": 0.05, "level_with_knee": 0.05, "above_knee": 0.85, "cannot_tell": 0.05}
    script = tmp_path / "fake_script.json"
    script.write_text(json.dumps({"answers": {"depth_shallow": shallow}}), "utf-8")
    for var in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR", "GC_JUDGE_YES_MIN", "GC_JUDGE_NO_MAX"):
        monkeypatch.delenv(var, raising=False)
    for var in ("GC_JUDGE_VISIBLE_MIN", "GC_JUDGE_TIMEOUT_S"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "fake")
    monkeypatch.setenv("GC_JUDGE_FAKE_SCRIPT", str(script))
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    args = {
        "session_id": session["session_id"],
        "exercise": EX,
        "rep": 2,
        "keyframe_ids": ["rep2_bottom", "rep2_mid", "rep2_top"],
    }

    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool("judge_ask_rep", args, raise_on_error=False)

    res = anyio.run(go)
    assert not res.is_error, res.content[0]
    assert res.structured_content is not None
    got = {r["question_id"]: r for r in res.structured_content["result"]}
    assert set(got) == {"lower_body_visible", *RULE_IDS}
    vis = got["lower_body_visible"]
    assert (vis["kind"], vis["choice"], vis["judgeable"]) == ("visibility", "true", True)
    assert all(got[q]["kind"] == "form" and got[q]["judgeable"] for q in RULE_IDS)
    assert [got[q]["verdict"] for q in RULE_IDS] == ["above_knee", "upright", "together"]
