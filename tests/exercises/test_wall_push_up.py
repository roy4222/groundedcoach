"""ROY-785 PR2 扶牆挺身：外掛、規則、校正紀錄、對照表，以及合成關鍵點走完整條分析。

只用合成關鍵點（不算驗收證據；真片校正之後再做）。規則與出處見 docs/standards/wall_push_up.md。

合成模型（2D 側拍，x 往右＝往牆、y 往下）：腳踝和貼在牆上的手腕固定，肘角決定肩膀在哪
（肩膀離腳踝一個身長、離手腕「上臂＋前臂夾肘角」的距離），身體從腳踝經髖到肩是一直線；
sag 讓髖偏離這條線（正＝往牆塌、負＝往後翹）。左手、左腳靠鏡頭，右側只往後偏一點（側拍兩側幾乎重疊）。
"""

from __future__ import annotations

import json
import math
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

EX = "wall_push_up"
FOLDER = EXERCISES_DIR / EX
ILLINOIS = "https://eat-move-save.extension.illinois.edu/move/exercise/wall-push-ups"
RJAH = "https://ourspace.rjah.nhs.uk/exercise/wall-press/"
RULE_IDS = ["shallow_bend", "body_line_break"]
CONTRACT = json.loads((REPO_ROOT / "contracts" / "mcp" / "standards.json").read_text("utf-8"))
MOUNTED = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in CONTRACT["resources"]}
POSES = ("mediapipe_full", "mediapipe_heavy", "movenet_thunder", "movenet_lightning")


def _json(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text(encoding="utf-8"))


# ---- 合成扶牆挺身 ----

ANKLE = np.array([0.30, 0.88])
WRIST = np.array([0.70, 0.40])  # 手掌貼牆、約肩高
LEG, TORSO = 0.34, 0.22  # 腳踝→髖、髖→肩
BODY = LEG + TORSO
UPPER_ARM, FOREARM = 0.13, 0.12


def _rot(v: np.ndarray, rad: float) -> np.ndarray:
    c, s = math.cos(rad), math.sin(rad)
    return np.array([c * v[0] - s * v[1], s * v[0] + c * v[1]])


def push_points(elbow_deg: float, sag: float = 0.0) -> dict[str, np.ndarray]:
    """2D 的 (x, y)。elbow_deg：肘角；sag：髖偏離肩-踝連線多少（正＝往牆、往下塌；負＝往後翹）。"""
    d = math.sqrt(
        UPPER_ARM**2 + FOREARM**2 - 2 * UPPER_ARM * FOREARM * math.cos(math.radians(elbow_deg))
    )
    aw = WRIST - ANKLE
    dist = float(np.linalg.norm(aw))
    u = aw / dist
    a = (BODY**2 - d**2 + dist**2) / (2 * dist)
    shoulder = ANKLE + a * u + math.sqrt(BODY**2 - a**2) * np.array([u[1], -u[0]])  # 朝左上那個交點
    beta = math.acos((UPPER_ARM**2 + d**2 - FOREARM**2) / (2 * UPPER_ARM * d))
    elbow = shoulder + UPPER_ARM * _rot((WRIST - shoulder) / d, beta)  # 手肘在肩-腕連線下方
    axis = (shoulder - ANKLE) / BODY  # 腳踝→肩
    toward_wall = np.array([-axis[1], axis[0]])  # 垂直身體、朝牆（右下）
    hip = ANKLE + axis * LEG + toward_wall * sag
    ear = shoulder + axis * 0.07
    return {
        "ankle": ANKLE,
        "knee": (ANKLE + hip) / 2,
        "hip": hip,
        "shoulder": shoulder,
        "elbow": elbow,
        "wrist": WRIST,
        "ear": ear,
        "eye": ear + axis * 0.01 + toward_wall * 0.02,
    }


def push_keypoints(elbow_deg: float, sag: float = 0.0, *, far_conf: float = 0.9) -> np.ndarray:
    """(17, 3) 的 (y, x, score)。左側靠鏡頭（信心 0.9），右側往後 0.02、信心 far_conf。"""
    kp = np.zeros((17, 3), dtype=np.float32)
    for joint, (x, y) in push_points(elbow_deg, sag).items():
        kp[KP[f"left_{joint}"]] = (y, x + 0.01, 0.9)
        kp[KP[f"right_{joint}"]] = (y, x - 0.01, far_conf)
    ex, ey = push_points(elbow_deg, sag)["eye"]
    kp[KP["nose"]] = (ey + 0.01, ex + 0.02, 0.9)
    return kp


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def pose_sequence(
    *,
    top: float = 165.0,
    bottom: float = 80.0,
    sag: float = 0.0,
    jitter: float = 0.0,
    reps: int = 3,
    rep_sec: float = 2.5,
    fps: int = 30,
    lead: float = 1.0,
    **kw,
) -> list[tuple[float, np.ndarray]]:
    """[(t, keypoints)]：前後各撐直 lead 秒，中間 reps 下。髖偏離隨下壓變大，最低點是 sag。

    jitter：每幀肘角加減這麼多（單數幀加、雙數幀減），模擬 2D 關鍵點的抖動。
    """
    out = []
    for k in range(round((2 * lead + reps * rep_sec) * fps)):
        t = k / fps
        tr = t - lead
        u = (tr % rep_sec) / rep_sec if 0 <= tr < reps * rep_sec else 0.0
        q = _smooth(u / 0.5) if u <= 0.5 else 1 - _smooth((u - 0.5) / 0.5)
        elbow = top + q * (bottom - top) + (jitter if k % 2 else -jitter)
        out.append((t, push_keypoints(elbow, sag * q, **kw)))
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


def _with_exit(exit_threshold: float) -> ExerciseRules:
    rules = load_exercise(EX, EXERCISES_DIR)
    rules.counter["exit_threshold"] = exit_threshold
    return rules


# ---- 外掛與規則 ----


def test_plugin_is_just_its_folder():
    assert EX in list_exercises(EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.folder == FOLDER and plugin.rules.exercise == EX
    assert plugin.joints == ("shoulder", "elbow", "wrist", "hip", "ankle")
    assert plugin.counter_joints == ("shoulder", "elbow", "wrist")
    assert plugin.concentric == "increasing"  # 推離牆時肘角變大
    assert plugin.set_boundary == "shoulder_travel_and_height"  # SET_BOUNDARY 用預設
    c = plugin.rules.counter
    assert (c["feature"], c["direction"], c["side_policy"]) == (
        "elbow_angle",
        "down_then_up",
        "deepest",
    )
    assert (c["enter_threshold"], c["exit_threshold"], c["min_frames_in_state"]) == (130, 140, 3)
    assert (c["conf_min"], c["pause_sec"], c["max_invisible_ratio"]) == (0.3, 1.5, 0.3)


def test_rules_cite_the_wall_push_up_pages_and_start_as_proposed():
    """每條都有出處（Illinois Extension／RJAH NHS 的扶牆挺身頁）和 value_status；只適用側拍與斜拍。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    for r in std.rules:
        assert r.source.url in (ILLINOIS, RJAH) and r.source.read_at == "2026-12-14"
        assert r.value_status == "proposed"
        assert r.applicable_views == ("side", "34")
    got = {r.rule_id: (r.feature, r.op, r.value) for r in std.rules}
    assert got == {
        "shallow_bend": ("min_elbow", ">", 110),
        "body_line_break": ("min_body_line", "<", 160),
    }
    assert {r.source.url for r in std.rules} == {ILLINOIS, RJAH}  # 兩個機構，不是單一來源
    assert {"spine_flexion", "lower_back_rounding", "scapular_elevation_detail"} <= set(
        std.unobservable
    )
    assert "elbow_flare_from_side" in std.unobservable
    assert std.questions == ()  # 沒有題庫（決策模型那站標跳過）


def test_rule_ids_do_not_reuse_another_exercises_id_with_a_new_meaning():
    """規則 id 在中文對照表是全域的鍵：新 id 不能和別的動作撞名。"""
    others = {
        fc["id"]
        for name in list_exercises(EXERCISES_DIR)
        if name != EX
        for fc in load_exercise(name, EXERCISES_DIR).form_checks
    }
    assert not set(RULE_IDS) & others


def test_rule_messages_avoid_unobservable_keywords():
    """規則自己的說法不能被 Verifier C2（看不到的項目）擋掉；講到看不到的項目才擋。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    ctx = CheckContext(session={}, rules=rules)
    for fc in rules.form_checks:
        for text in fc["message"].values():
            assert c2({"type": "form", "rule_id": fc["id"], "text": text}, ctx) is None, text
    for said in ("下背塌下去了", "你的肩胛骨聳起來", "Your spine rounds at the bottom"):
        assert c2({"type": "form", "rule_id": "body_line_break", "text": said}, ctx), said


def test_validate_all_and_no_catalog_yet():
    """D4 格式檢查通過；還沒有 catalog.json（上架在 PR5）：目錄列成即將推出、名稱是代號。"""
    assert validate_all(EXERCISES_DIR) == []
    assert not (FOLDER / "catalog.json").exists()
    assert catalog.load(EX, EXERCISES_DIR) is None
    entry = next(e for e in catalog.entries(EXERCISES_DIR) if e["id"] == EX)
    assert entry == catalog.coming_soon(EX)


def test_mcp_serves_rules_and_sources_with_an_empty_question_bank(monkeypatch, tmp_path):
    """經主 MCP server 讀扶牆挺身的規則、題目（空）、出處總表。"""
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
    assert by_url == {RJAH: ["shallow_bend"], ILLINOIS: ["body_line_break"]}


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
    assert got == (60, [60, 120], "proposed")
    advice = rest.compute_rest_advice(EX, "intermediate")
    assert advice["seconds"] == 60 and "fallback" not in advice["reason"]["en"]


# ---- 合成關鍵點：計次與每條規則 ----


def test_synthetic_model_measures_what_it_says():
    """合成模型自己先對：肘角、身體直線角量出來就是設定的值；側拍判 side。"""
    f = frame_features(FramePose(0, 0.0, push_keypoints(95.0), 480, 480), EX, 0.3)
    assert f["elbow_angle_left"] == pytest.approx(95.0, abs=0.01)
    assert f["body_line_left"] == pytest.approx(180.0, abs=0.01)
    sag = frame_features(FramePose(0, 0.0, push_keypoints(95.0, 0.07), 480, 480), EX, 0.3)
    assert sag["body_line_left"] == pytest.approx(150.8, abs=0.5)
    assert views_of(pose_sequence()) == "side"


def test_good_reps_count_and_raise_nothing():
    rows, feats = count(pose_sequence())
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    assert rows[0].min_elbow == pytest.approx(80.0, abs=1.0)
    assert feats[0]["min_body_line"] == pytest.approx(180.0, abs=0.5)
    assert rows[0].body_line_deg == pytest.approx(feats[0]["min_body_line"], abs=1e-3)
    assert {r.side for r in rows} <= {"left", "right"}
    assert set(rows[0].visible_joints) >= {"left_elbow", "left_hip", "left_ankle"}


@pytest.mark.parametrize(
    ("kw", "flag"),
    [
        ({"bottom": 118.0}, "shallow_bend"),  # 肘角只到 118：過了計次的 130，還不夠深
        ({"sag": 0.07}, "body_line_break"),  # 髖往牆塌，最低點身體直線約 151 度
        ({"sag": -0.07}, "body_line_break"),  # 臀部往後翹，一樣不是一直線
    ],
)
def test_each_error_raises_only_its_rule(kw, flag):
    rows, _ = count(pose_sequence(**kw))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[flag]] * 3


def test_small_hip_sag_is_not_flagged():
    """髖只偏 0.02（身體直線約 171 度）：還在 160 以上，不標。"""
    rows, feats = count(pose_sequence(sag=0.02))
    assert feats[0]["min_body_line"] == pytest.approx(171.4, abs=0.5)
    assert [r.flags for r in rows] == [[], [], []]


def test_half_bend_is_partial_range_and_shallow_bend():
    """只彎到 133 度（沒低於 130）：不計入（partial_range），規則照跑，標 shallow_bend。"""
    rows, _ = count(pose_sequence(bottom=133.0))
    assert [r.counted for r in rows] == [False, False, False]
    assert [r.flags for r in rows] == [["partial_range", "shallow_bend"]] * 3


@pytest.mark.parametrize("jitter", [0.0, 3.0])
def test_arms_that_read_152_degrees_at_the_top_still_count(jitter):
    """2D 量到的伸直手臂只有 152 度（真片可能只量到 150–165 度）：放開那端門檻 140，3 下都數到。

    Pūioio 原值 150：沒抖動時剛好過；每幀 ±3 度抖動時，頂端從來沒有連續 3 幀高於 150，
    一下都結束不了（數到 0 下）。所以 exit 用 140（docs/standards/wall_push_up.md「計次」）。
    """
    seq = pose_sequence(top=152.0, jitter=jitter)
    rows, _ = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    puioio, _ = count(seq, rules=_with_exit(150))
    assert sum(r.counted for r in puioio) == (3 if jitter == 0.0 else 0)


@pytest.mark.parametrize("top", [152.0, 165.0, 175.0])
def test_rep_window_closes_before_the_top_so_lockout_is_not_a_rule(top):
    """一下在肘角回到 140 以上第 3 幀就結束，頂端撐直那段不在這一下的幀裡：max_elbow 量不到推得多直。

    所以「沒推回手臂伸直」先不做規則（docs/standards/wall_push_up.md「沒有做的規則」）。
    計次引擎改成看得到頂端之前，這支鎖住現況：真的改了這裡會紅，提醒回頭補規則。
    """
    rows, _ = count(pose_sequence(top=top))
    assert [r.counted for r in rows] == [True, True, True]
    assert all(r.max_elbow is not None and 140 < r.max_elbow < 150 for r in rows)
    features = [fc["feature"] for fc in load_exercise(EX, EXERCISES_DIR).form_checks]
    assert "max_elbow" not in features


def test_hidden_ankles_make_the_body_line_rule_low_confidence():
    """腳踝看不到（信心 0.1）：身體直線量不到，那條規則是 unobservable／low_confidence、不標旗；計次照數。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence(sag=0.07)]
    for _, kp in seq:
        kp[[KP["left_ankle"], KP["right_ankle"]], 2] = 0.1
    rows, feats = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert all(f["min_body_line"] is None for f in feats)
    assert [r.flags for r in rows] == [[], [], []]
    for r in rows:
        check = next(c for c in r.rule_checks if c["rule_id"] == "body_line_break")
        assert (check["status"], check["reason"], check["value"]) == (
            "unobservable",
            "low_confidence",
            None,
        )
        assert next(c for c in r.rule_checks if c["rule_id"] == "shallow_bend")["status"] == "ok"
        assert not {"left_ankle", "right_ankle"} & set(r.visible_joints)


def test_hidden_arms_count_nothing():
    """兩隻手都看不到（信心 0.1）：沒有計次值，一下都不數，不亂數。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence()]
    for _, kp in seq:
        for j in ("elbow", "wrist"):
            kp[[KP[f"left_{j}"], KP[f"right_{j}"]], 2] = 0.1
    rows, _ = count(seq)
    assert rows == []


def test_far_arm_with_low_confidence_is_ignored():
    """遠側那隻手信心 0.5（像 MoveNet 側拍被身體擋）：deepest 只看信心差 0.1 以內的那側（近側），照數。"""
    rows, _ = count(pose_sequence(far_conf=0.5))
    assert [r.counted for r in rows] == [True, True, True]
    assert {r.side for r in rows} == {"left"} and [r.flags for r in rows] == [[], [], []]


def test_front_view_is_not_judged():
    """規則只適用側拍與斜拍；正面拍到的一下照數、不評。"""
    rows, _ = count(pose_sequence(bottom=118.0, sag=0.07), view="front")
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


# ---- 整條分析：analyze_video 選 wall_push_up ----


class PushFakePose:
    """第 k 次呼叫回第 k 幀的合成扶牆挺身（不看影像），座標是全幀的。"""

    input_size = 192

    def __init__(self, seq):
        self.seq = [kp for _, kp in seq]
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        k = min(self.calls, len(self.seq) - 1)
        self.calls += 1
        return self.seq[k]


class PushFakeBackend:
    """照 vision/backends/fake.py 的組法：假姿勢＋全幀 tracker（lost_frames=0）＋平滑。"""

    name = "fake_wall_push_up"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, seq):
        self.tracker = PrimaryPersonTracker(
            PushFakePose(seq), TrackerConfig(lost_frames=0), KeypointSmoother()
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
        frame = np.full((480, 480, 3), 40, np.uint8)
        cv2.circle(frame, (240, 240), 20 + i % 50, (200, 200, 200), -1)
        w.write(frame)
    w.release()
    return path


def test_analyze_video_with_wall_push_up(tmp_path):
    """動作選 wall_push_up 跑 analyze_video：2 下好、1 下彎不夠 ⇒ 數到 3 下，只有第 3 下標 shallow_bend。"""
    seq = pose_sequence(reps=2)
    t_end = seq[-1][0]
    seq += [(t_end + t, kp) for t, kp in pose_sequence(reps=1, bottom=118.0)]
    video = _blank_video(tmp_path / "wall_push_up.mp4", len(seq))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    res = analyze_video(video, EX, settings=settings, pose_model=PushFakeBackend(seq))
    s = res.session
    assert s["exercise"] == EX and s["summary"]["reps_counted"] == 3
    assert [r["flags"] for r in s["reps"]] == [[], [], ["shallow_bend"]]
    assert {r["view"] for r in s["reps"]} == {"side"}
    assert all(r["reject_reason"] is None for r in s["reps"])  # 計次界線（預設做法）沒有誤殺
    assert res.json_path is not None and res.json_path.is_file()
