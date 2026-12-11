"""ROY-614 啞鈴划船：外掛、規則、題庫、目錄、校正紀錄，以及合成關鍵點走完整條分析。

大部分只用合成關鍵點（不算驗收證據）。檔尾的 slow 測試跑 Mendeley 公開資料集的真影片（驗收 (2)、(4)），
要設 GC_MENDELEY_DIR 和姿勢模型，沒有就 skip；挑片和人眼計次見 docs/standards/bent_over_row.md「真影片抽查與驗收」。

合成模型：3D 的人（X 往人的左、Y 往下、Z 往前），軀幹對垂直前傾 tau、左手是拉的那隻手
（肩關節從垂直往後抬 beta，前臂垂直向下）、右手垂著不動。再依鏡頭轉角 yaw 正交投影：
0 度＝側拍、90 度＝正面。
"""

from __future__ import annotations

import dataclasses
import json
import math
import os
from pathlib import Path
from typing import Any

import anyio
import cv2
import numpy as np
import pytest
from fastmcp import Client
from mcp.types import TextResourceContents

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT, Settings, load_settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.geometry import angle
from groundedcoach.counting.rep_table import build_rep_row, rep_features
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.session import write_session
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.exercises import list_exercises, load_plugin
from groundedcoach.mcp import build_main
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, FramePose
from groundedcoach.standards.loader import load_standards, validate_all
from groundedcoach.verifier.outcome import to_status
from groundedcoach.verifier.rules_verifier import verify_claim
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS, classify_view, shoulder_torso_ratio

EX = "bent_over_row"
FOLDER = EXERCISES_DIR / EX
NFPT = "https://nfpt.com/proper-form-for-a-one-arm-dumbbell-row/"
ACE_SINGLE_ARM = (
    "https://www.acefitness.org/resources/everyone/exercise-library/126/single-arm-row/"
)
RULE_IDS = ["torso_upright", "trunk_swing", "short_pull", "shrug"]
CONTRACT = json.loads((REPO_ROOT / "contracts" / "mcp" / "standards.json").read_text("utf-8"))
MOUNTED = {r["mounted_uri"].split("/")[3]: r["mounted_uri"] for r in CONTRACT["resources"]}


def _json(name: str) -> dict[str, Any]:
    return json.loads((FOLDER / name).read_text(encoding="utf-8"))


# ---- 合成划船 ----

TORSO, UPPER_ARM, FOREARM = 0.22, 0.12, 0.11
GAP0 = 0.30  # 耳朵沿軀幹超出肩膀幾個軀幹長（沒聳肩時）


def row_points(tau: float, beta: float, gap: float) -> dict[str, np.ndarray]:
    """3D 關鍵點。tau：軀幹對垂直前傾（度）；beta：左手上臂從垂直往後抬（度）；gap：耳-肩距離。"""
    t = math.radians(tau)
    axis = np.array([0.0, -math.cos(t), math.sin(t)])  # 髖→肩
    b = math.radians(beta)
    pull = np.array([0.0, math.cos(b), -math.sin(b)])  # 上臂方向：0 度垂下，90 度往後
    down = np.array([0.0, 1.0, 0.0])
    pts: dict[str, np.ndarray] = {}
    for side, sx in (("left", 1.0), ("right", -1.0)):
        hip = np.array([0.08 * sx, 0.0, 0.0])
        sh = np.array([0.10 * sx, 0.0, 0.0]) + axis * TORSO
        arm = pull if side == "left" else down
        elbow = sh + UPPER_ARM * arm
        knee = hip + np.array([0.0, 0.20, 0.04])
        ear = sh + axis * gap * TORSO + np.array([-0.05 * sx, 0.0, 0.0])
        pts |= {
            f"{side}_hip": hip,
            f"{side}_shoulder": sh,
            f"{side}_elbow": elbow,
            f"{side}_wrist": elbow + FOREARM * down,
            f"{side}_knee": knee,
            f"{side}_ankle": knee + np.array([0.0, 0.20, -0.04]),
            f"{side}_ear": ear,
            f"{side}_eye": ear + axis * 0.01 + np.array([0.0, 0.01, 0.03]),
        }
    pts["nose"] = (pts["left_eye"] + pts["right_eye"]) / 2 + np.array([0.0, 0.01, 0.02])
    return pts


def row_keypoints(
    tau: float, beta: float, gap: float = GAP0, *, yaw: float = 0.0, far_conf: float = 0.5
) -> np.ndarray:
    """(17, 3) 的 (y, x, score)。yaw 0＝從人的左側拍（左手靠鏡頭）、90＝正面；遠側信心 far_conf。"""
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    kp = np.zeros((17, 3), dtype=np.float32)
    for name, (x, y, z) in row_points(tau, beta, gap).items():
        far = name.startswith("right_") and yaw < 60
        kp[KP[name]] = (0.45 + y, 0.5 + z * c + x * s, far_conf if far else 0.9)
    return kp


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def pose_sequence(
    *,
    tau0: float = 70.0,
    beta_top: float = 100.0,
    beta_rest: float = 0.0,
    swing: float = 0.0,
    shrug: float = 0.0,
    reps: int = 3,
    rep_sec: float = 2.5,
    fps: int = 30,
    lead: float = 1.0,
    **kw,
) -> list[tuple[float, np.ndarray]]:
    """[(t, keypoints)]：前後各垂手 lead 秒，中間 reps 下。拉到頂時軀幹抬 swing 度、耳-肩少 shrug。

    聳肩只發生在拉的後半段（拉到一半以前耳-肩距離不變）。
    beta_rest：放下時上臂仍往後抬幾度（手臂沒完全打直，肘角＝180－beta_rest）。
    """
    out = []
    for k in range(round((2 * lead + reps * rep_sec) * fps)):
        t = k / fps
        tr = t - lead
        u = (tr % rep_sec) / rep_sec if 0 <= tr < reps * rep_sec else 0.0
        q = _smooth(u / 0.5) if u <= 0.5 else 1 - _smooth((u - 0.5) / 0.5)
        beta = beta_rest + q * (beta_top - beta_rest)
        hike = _smooth((q - 0.5) / 0.5)
        kp = row_keypoints(tau0 - q * swing, beta, GAP0 - hike * shrug, **kw)
        out.append((t, kp))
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


def views_of(seq) -> str:
    ratios = [shoulder_torso_ratio(kp, 480, 480) for _, kp in seq]
    return classify_view(ratios, DEFAULT_VIEW_THRESHOLDS)[0]


# ---- 外掛與規則 ----


def test_plugin_is_just_its_folder():
    assert EX in list_exercises(EXERCISES_DIR)
    plugin = load_plugin(EX, EXERCISES_DIR)
    assert plugin.folder == FOLDER and plugin.rules.exercise == EX
    assert plugin.joints == ("shoulder", "elbow", "wrist", "hip", "ear")
    assert plugin.counter_joints == ("shoulder", "elbow", "wrist")
    assert plugin.concentric == "decreasing"
    c = plugin.rules.counter
    assert (c["feature"], c["direction"], c["side_policy"]) == (
        "elbow_angle",
        "down_then_up",
        "min",
    )
    assert (c["enter_threshold"], c["exit_threshold"], c["min_frames_in_state"]) == (120, 140, 2)


def test_rules_have_a_source_and_start_as_proposed():
    """每條都有出處（NFPT／ACE 的單手啞鈴划船頁）和 value_status；只適用側拍與斜拍。"""
    std = load_standards(EX, EXERCISES_DIR)
    assert [r.rule_id for r in std.rules] == RULE_IDS
    for r in std.rules:
        assert r.source.url in (NFPT, ACE_SINGLE_ARM) and r.source.read_at == "2026-12-11"
        assert r.value_status == "proposed"
        assert r.applicable_views == ("side", "34")
    got = {r.rule_id: (r.feature, r.op, r.value) for r in std.rules}
    assert got == {
        "torso_upright": ("trunk_tilt_median", "<", 45),
        "trunk_swing": ("trunk_swing_deg", ">", 20),
        "short_pull": ("max_elbow_lift", "<", 0),
        "shrug": ("shrug_norm", ">", 0.25),
    }
    assert {r.source.url for r in std.rules} == {NFPT, ACE_SINGLE_ARM}  # 兩個機構，不是單一來源


def test_spine_is_not_judged():
    """不做：脊椎有沒有彎（2D 單鏡頭看不到）。沒有規則、沒有題目，列在看不到的項目，Verifier 擋。"""
    std = load_standards(EX, EXERCISES_DIR)
    words = ("spine", "spinal", "lumbar", "round", "脊", "腰")
    texts = [r.feature + r.message["en"] + r.message["zh"] for r in std.rules]
    texts += [q.question_id + q.instructions for q in std.questions]
    assert not [t for t in texts if any(w in t.lower() for w in words)]
    assert {"spine_flexion", "lower_back_rounding", "torso_rotation"} <= set(std.unobservable)
    rules = load_exercise(EX, EXERCISES_DIR)
    session = {"summary": {"reps_counted": 3, "dominant_view": "side"}, "reps": []}
    for text in ("Your lower back rounds on rep 2", "第 2 下脊椎彎了"):
        v = verify_claim({"id": "c", "type": "form", "text": text}, session, rules)
        assert (v.verdict, v.check) == ("unobservable", "unobservable_topic"), text


def test_rule_messages_do_not_hit_unobservable_words():
    """規則自己的說法不能踩到「看不到」的關鍵字（例：「彎腰」會被當成講下背）。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    session = {"summary": {"reps_counted": 3, "dominant_view": "side"}, "reps": []}
    for fc in rules.form_checks:
        for lang in ("zh", "en"):
            claim = {"id": "c", "type": "form", "rule_id": fc["id"], "text": fc["message"][lang]}
            assert verify_claim(claim, session, rules).check != "unobservable_topic", fc["id"]


def test_question_bank_passes_the_d4_check():
    """1 題可見性（是非題、不對到規則）＋每條規則 1 題判斷（單選、含 cannot_tell）。"""
    assert validate_all(EXERCISES_DIR) == []
    std = load_standards(EX, EXERCISES_DIR)
    visibility = [q for q in std.questions if q.type == "noul" and q.maps_to_rule is None]
    judged = [q for q in std.questions if q.maps_to_rule is not None]
    assert [q.question_id for q in visibility] == ["row_side_visible"]
    assert len(visibility) + len(judged) == len(std.questions)
    assert [q.maps_to_rule for q in judged] == RULE_IDS
    rules = {r.rule_id: r for r in std.rules}
    for q in judged:
        assert q.maps_to_rule is not None
        rule = rules[q.maps_to_rule]
        assert q.type == "choice" and "cannot_tell" in q.criteria and len(q.criteria) >= 3
        assert q.source == rule.source
        assert set(q.applicable_views) <= set(rule.applicable_views)
    # 正面拍：只剩可見性題，判斷題一題都不問
    assert [q.question_id for q in std.questions if "front" in q.applicable_views] == [
        "row_side_visible"
    ]


def test_mcp_serves_rules_questions_and_sources(monkeypatch, tmp_path):
    """驗收 (3)：經主 MCP server（D1a build_main）讀划船的規則、題目、出處總表。"""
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
    assert all(r["source"]["url"] in (NFPT, ACE_SINGLE_ARM) for r in rules["rules"])
    assert [q["question_id"] for q in docs["questions"]["questions"]] == [
        "row_side_visible",
        *RULE_IDS,
    ]
    by_url = {s["url"]: s for s in docs["sources"]["sources"]}
    assert by_url[NFPT]["rule_ids"] == ["torso_upright", "trunk_swing", "short_pull"]
    assert by_url[ACE_SINGLE_ARM]["rule_ids"] == ["shrug"]
    assert by_url[ACE_SINGLE_ARM]["question_ids"] == ["row_side_visible", "shrug"]


# ---- 目錄、校正紀錄 ----


def test_catalog_follows_the_c1c_shape():
    """C1c 的 catalog 一筆（strictObject：不多塞鍵）；常見錯誤都對到規則。"""
    c = _json("catalog.json")
    keys = {"id", "name", "status", "camera", "cues", "common_errors", "rest_sec_by_level"}
    assert set(c) == keys | {"motion_id"}
    # motion_id 指向 3D 示範的動作檔 motions/bent_over_row.json（ROY-641）
    assert c["id"] == EX and c["status"] == "available" and c["motion_id"] == EX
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
    reminder = [cue for cue in c["cues"] if "reminder only" in cue["en"]]
    assert len(reminder) == 1 and "只提醒" in reminder[0]["zh"]


def _check_calibration(cal: dict[str, Any], rules: dict[str, Any]) -> None:
    """PM 12/11：校正值只寫 calibration.json；rules.json 永遠是提案值、狀態 proposed。
    和高腳杯深蹲（#31）、X2 的 check_calibration 同樣的條件。"""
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
    """PM 12/11：X2 校正後只在 calibration.json 填 calibrated（X2 的格式），rules.json 不動。"""
    cal, rules = _json("calibration.json"), _json("rules.json")
    cal["rules"][0]["calibrated"] = {
        "value": 50.0,
        "value_status": "calibrated",
        "n_train_reps": 300,
        "method": "x2",
    }
    cal["rules"][1]["not_calibrated_reason"] = "too few train reps"  # 沒校正的那條，X2 寫理由
    _check_calibration(cal, rules)  # rules.json 不動：過
    moved = json.loads(json.dumps(rules))
    moved["form_checks"][0].update(value=50.0, value_status="calibrated")
    with pytest.raises(AssertionError):  # 校正值寫進 rules.json：擋
        _check_calibration(cal, moved)
    cal["rules"][2]["calibrated"] = {"value": "0"}
    with pytest.raises(AssertionError):  # calibrated 沒有數字 value：擋
        _check_calibration(cal, rules)


# ---- 每幀特徵的幾何 ----


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize(("tau", "beta"), [(70, 100), (70, 60), (45, 90), (85, 80)])
def test_elbow_lift_sign_follows_the_back(tau, beta, mirror):
    """手肘高過軀幹線（beta > tau）是正的、低於是負的；人面向左或右都一樣。"""
    kp = row_keypoints(tau, beta)
    if mirror:
        kp[:, 1] = 1.0 - kp[:, 1]
    f = frame_features(FramePose(0, 0.0, kp, 480, 480), EX, 0.3)
    expect = UPPER_ARM / TORSO * math.sin(math.radians(beta - tau))
    assert f["elbow_lift_left"] == pytest.approx(expect, abs=1e-4)  # 關鍵點是 float32
    assert f["elbow_angle_left"] == pytest.approx(180 - beta, abs=1e-4)  # 前臂垂直時
    assert f["ear_gap_left"] == pytest.approx(GAP0, abs=1e-4)


def test_elbow_lift_is_none_when_standing_up():
    """軀幹接近直立時分不出背在哪一側：不給值（由 torso_upright 規則處理）。"""
    f = frame_features(FramePose(0, 0.0, row_keypoints(10, 100), 480, 480), EX, 0.3)
    assert f["elbow_lift_left"] is None and f["elbow_angle_left"] is not None


# ---- 合成關鍵點：計次與每條規則 ----


def test_good_reps_count_and_raise_nothing():
    seq = pose_sequence()
    assert views_of(seq) == "side"
    rows, feats = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]
    assert {r.side for r in rows} == {"left"}  # 拉的那隻手（靠鏡頭）；遠側垂著的手不影響
    assert rows[0].min_elbow == pytest.approx(80.0, abs=1.0)
    assert feats[0]["trunk_tilt_median"] == pytest.approx(70.0, abs=0.5)
    assert feats[0]["max_elbow_lift"] == pytest.approx(UPPER_ARM / TORSO * 0.5, abs=0.01)
    assert feats[0]["shrug_norm"] == pytest.approx(0.0, abs=1e-6)
    assert feats[0]["trunk_swing_deg"] == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize(
    ("kw", "flag"),
    [
        ({"tau0": 30.0}, "torso_upright"),  # 上身只前傾 30 度
        (
            {"tau0": 85.0, "swing": 40.0},
            "trunk_swing",
        ),  # 拉起時上身抬 40 度借力（每下量到約 25 度）
        ({"beta_top": 65.0}, "short_pull"),  # 手肘停在背的下方（肘角 115，還數得到）
        ({"shrug": 0.28}, "shrug"),  # 拉起時肩膀往耳朵靠 0.28 個軀幹長（門檻高，見 doc）
    ],
)
def test_each_error_raises_only_its_rule(kw, flag):
    rows, _ = count(pose_sequence(**kw))
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[flag]] * 3


def test_half_pull_is_partial_range_and_short_pull():
    """只拉到一半（肘角 125 度，沒低於 120）：不計入（partial_range），規則照跑，標 short_pull。"""
    rows, _ = count(pose_sequence(beta_top=55.0))
    assert [r.counted for r in rows] == [False, False, False]
    assert [r.flags for r in rows] == [["partial_range", "short_pull"]] * 3


def test_hanging_arm_that_reads_148_degrees_still_counts():
    """真影片上垂著的手 2D 量起來只有 150–165 度（Mendeley）：放下那端門檻 140，148 度也算放下。"""
    seq = pose_sequence(beta_rest=32.0)
    rest = frame_features(FramePose(0, 0.0, seq[0][1], frame_w=480, frame_h=480), EX, 0.3)
    assert rest["elbow_angle_left"] == pytest.approx(148.0, abs=0.5)
    rows, _ = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


def test_quick_pull_at_15_fps_still_counts():
    """拉得快（約 1 秒一下）：15 fps 下肘角低於 130 度只有 4 幀，也要數到（min_frames_in_state 2；
    3 的話 TOP→ATTEMPT、ATTEMPT→BOTTOM 各要 3 幀，會判成 partial_range）。"""
    betas = [0.0] * 6 + [20.0, 40.0, 55.0, 95.0, 95.0, 95.0, 55.0, 40.0, 20.0]
    seq = [(k / 15, row_keypoints(70.0, b)) for k, b in enumerate(betas * 3 + [0.0] * 6)]
    rows, _ = count(seq)
    assert [r.counted for r in rows] == [True, True, True]


def test_pulling_arm_with_lower_confidence_still_counts():
    """拉的手信心比不動的手低（被身體擋、在動）也照數：side_policy 是 min，不是 best。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence()]
    for _, kp in seq:
        kp[KP["left_elbow"], 2], kp[KP["left_wrist"], 2] = 0.5, 0.4
        for j in ("shoulder", "elbow", "wrist"):
            kp[KP[f"right_{j}"], 2] = 0.7
    rows, _ = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert {r.side for r in rows} == {"left"} and [r.flags for r in rows] == [[], [], []]


def test_confidence_dip_at_the_top_does_not_split_a_rep():
    """拉到頂時拉的手信心掉 2 幀（被身體擋）：不會讀到直的那隻手、把一下拆成兩下。
    `best` 加上 min_frames_in_state 2 會：信心一低就換讀直的手（約 180 度），2 幀就算放下。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence()]
    px = lambda kp, n: kp[KP[n], 1::-1]  # noqa: E731 — (y, x) → (x, y)
    for k, (_, kp) in enumerate(seq):
        kp[[KP["right_shoulder"], KP["right_elbow"], KP["right_wrist"]], 2] = 0.6
        elbow = angle(px(kp, "left_shoulder"), px(kp, "left_elbow"), px(kp, "left_wrist"))
        prev = angle(*(px(seq[k - 1][1], f"left_{j}") for j in ("shoulder", "elbow", "wrist")))
        if elbow < 85 or (k and prev < 85 and elbow < 90):  # 拉到頂那 2–3 幀
            kp[[KP["left_shoulder"], KP["left_elbow"], KP["left_wrist"]], 2] = 0.5
    rows, _ = count(seq)
    assert [r.counted for r in rows] == [True, True, True]


def test_shrug_is_not_judged_without_a_baseline():
    """這一下開頭看不到耳朵：聳肩不判（None），不拿後面已經聳起來的位置當基準、算成沒聳肩。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence(shrug=0.15)]
    px = lambda kp, n: kp[KP[n], 1::-1]  # noqa: E731 — (y, x) → (x, y)
    for _, kp in seq:
        elbow = angle(px(kp, "left_shoulder"), px(kp, "left_elbow"), px(kp, "left_wrist"))
        if elbow > 100:  # 拉到肘角 100 度以前耳朵都被頭髮擋住；之後已經聳起約 0.1 了
            kp[[KP["left_ear"], KP["right_ear"]], 2] = 0.1
    rows, feats = count(seq)
    assert [r.counted for r in rows] == [True, True, True]
    assert [f["shrug_norm"] for f in feats] == [None, None, None]
    assert [r.flags for r in rows] == [[], [], []]


def test_far_working_arm_counts_nothing_rather_than_guessing():
    """拉的手在遠側、被身體擋住（信心 < 0.3）：只看得到垂著的手 ⇒ 一下都不數，不亂數。"""
    seq = [(t, kp.copy()) for t, kp in pose_sequence()]
    for _, kp in seq:  # 左右對調：拉的手變遠側、信心 0.2；垂著的手在近側
        left = [KP[n] for n in KP if n.startswith("left_")]
        right = [KP[n.replace("left_", "right_")] for n in KP if n.startswith("left_")]
        kp[left + right] = kp[right + left]
        kp[left, 2] = 0.9
        kp[right, 2] = 0.2
    rows, _ = count(seq)
    assert rows == []


def test_view_classifier_on_a_bent_over_torso():
    """俯身時軀幹在正面會縮短：側拍判 side、斜 30 度判 34；斜 45 度以上就判成正面（不評）。"""
    assert views_of(pose_sequence(yaw=0.0)) == "side"
    assert views_of(pose_sequence(yaw=30.0)) == "34"
    assert views_of(pose_sequence(yaw=45.0)) == "front"
    assert views_of(pose_sequence(yaw=90.0)) == "front"
    rows, _ = count(pose_sequence(yaw=30.0), view="34")
    assert [r.counted for r in rows] == [True, True, True]
    assert [r.flags for r in rows] == [[], [], []]


def test_front_view_is_not_judged():
    """正面拍：上身看起來是直的（硬判的話會說「上身太直」），所以四條規則都不評。"""
    seq = pose_sequence(yaw=90.0)
    assert views_of(seq) == "front"
    rows, feats = count(seq, view="front")
    assert feats and all(f["trunk_tilt_median"] < 45 for f in feats)  # 硬判就會錯
    assert all(f["max_elbow_lift"] is None for f in feats)
    assert [r.flags for r in rows] == [[]] * len(rows)


# ---- 整條分析：analyze_video 選 bent_over_row ----


class RowFakePose:
    """第 k 次呼叫回第 k 幀的合成划船（不看影像），座標是全幀的。"""

    input_size = 192

    def __init__(self, seq):
        self.seq = [kp for _, kp in seq]
        self.calls = 0

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        k = min(self.calls, len(self.seq) - 1)
        self.calls += 1
        return self.seq[k]


class RowFakeBackend:
    """照 vision/backends/fake.py 的組法：假姿勢＋全幀 tracker（lost_frames=0）＋平滑。"""

    name = "fake_row"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, seq):
        self.tracker = PrimaryPersonTracker(
            RowFakePose(seq), TrackerConfig(lost_frames=0), KeypointSmoother()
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


def _analyze(tmp_path: Path, seq, name: str):
    video = _blank_video(tmp_path / f"{name}.mp4", len(seq))
    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")
    return analyze_video(video, EX, settings=settings, pose_model=RowFakeBackend(seq))


def test_analyze_video_with_bent_over_row(tmp_path):
    """驗收 (2) 的合成版：2 下好、1 下拉不夠高 ⇒ 數到 3 下，只有第 3 下標 short_pull。"""
    seq = pose_sequence(reps=2)
    t_end = seq[-1][0]
    seq += [(t_end + t, kp) for t, kp in pose_sequence(reps=1, beta_top=65.0)]
    s = _analyze(tmp_path, seq, "row_side").session
    assert s["exercise"] == EX and s["summary"]["reps_counted"] == 3
    assert [r["flags"] for r in s["reps"]] == [[], [], ["short_pull"]]
    assert {r["view"] for r in s["reps"]} == {"side"}


def test_front_video_says_this_angle_cannot_be_judged(tmp_path):
    """驗收 (4) 的合成版：正面拍 ⇒ 主要視角 front、每下都沒有旗標；
    講任何一條規則的句子，Verifier 都回「看不到」（規則要求側拍），報告只能寫無法判斷。"""
    res = _analyze(tmp_path, pose_sequence(yaw=90.0), "row_front")
    s = res.session
    assert s["summary"]["dominant_view"] == "front"
    assert s["reps"] and all(r["view"] == "front" and r["flags"] == [] for r in s["reps"])
    rules = load_exercise(EX, EXERCISES_DIR)
    for rule_id in RULE_IDS:
        claim = {"id": rule_id, "type": "form", "rule_id": rule_id, "text": "x", "evidence": []}
        v = verify_claim(claim, s, rules)
        assert (v.verdict, v.check) == ("unobservable", "view"), rule_id
        assert v.detail == f"{rule_id}: required side/34, got front"
        assert to_status(v).reason_code == "view_unobservable"


# ---- Form Judge（ROY-606）：題庫接上 judge_ask_rep（假模型） ----

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60 + b"\xff\xd9"  # 假的小 JPEG；假模型不解碼


def _ask_judge(monkeypatch, runs_dir: Path, session: dict, rep: int = 1) -> list[dict[str, Any]]:
    """幫第 rep 下補三張關鍵幀（假圖），存回 session，經主 MCP server 呼叫 judge_ask_rep。"""
    session["keyframes"] = []
    for role in ("bottom", "mid", "top"):
        ref = f"keyframes/{session['session_id']}/rep{rep}_{role}.jpg"
        (runs_dir / ref).parent.mkdir(parents=True, exist_ok=True)
        (runs_dir / ref).write_bytes(JPEG)
        session["keyframes"].append(
            {"id": f"rep{rep}_{role}", "rep": rep, "role": role, "ref": ref}
        )
    write_session(session, runs_dir)
    for var in ("GC_MCP_SERVERS_DIR", "GC_EXERCISES_DIR", "GC_JUDGE_FAKE_SCRIPT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "fake")
    monkeypatch.setenv("GC_RUNS_DIR", str(runs_dir))
    args = {
        "session_id": session["session_id"],
        "exercise": EX,
        "rep": rep,
        "keyframe_ids": [k["id"] for k in session["keyframes"]],
    }

    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool("judge_ask_rep", args, raise_on_error=False)

    res = anyio.run(go)
    assert not res.is_error, res.content[0].text
    return res.structured_content["result"]


def test_form_judge_asks_every_question_on_a_side_rep(monkeypatch, tmp_path):
    """側拍的一下：可見性題＋4 題判斷題都問；假模型選每題第一個選項（＝沒毛病）。"""
    s = _analyze(tmp_path, pose_sequence(reps=1), "row_judge_side").session
    out = _ask_judge(monkeypatch, tmp_path / "runs", s)
    assert [r["question_id"] for r in out] == ["row_side_visible", *RULE_IDS]
    assert all(r["judgeable"] for r in out)
    assert [r["choice"] for r in out] == [
        "true",
        "near_parallel",
        "still",
        "above_back",
        "stays_down",
    ]


def test_form_judge_skips_judgement_questions_on_a_front_rep(monkeypatch, tmp_path):
    """驗收 (4) 的合成版（模型那一側）：正面拍的一下，判斷題都回 view_not_supported、不可判。"""
    s = _analyze(tmp_path, pose_sequence(reps=1, yaw=90.0), "row_judge_front").session
    assert s["reps"][0]["view"] == "front"
    out = _ask_judge(monkeypatch, tmp_path / "runs", s)
    by_q = {r["question_id"]: r for r in out}
    assert by_q["row_side_visible"]["judgeable"] is True
    for rule_id in RULE_IDS:
        r = by_q[rule_id]
        assert (r["judgeable"], r["reason"], r["choice"]) == (False, "view_not_supported", None)


# ---- 真影片（Mendeley 公開資料集，只讀；沒資料就 skip） ----
# 挑片：X0 清單裡 mean_kp_conf ≥ 0.5、沒被排除、人眼數得出來、編號最小（見 doc）。人眼計次是看縮圖數的。

MENDELEY_GOOD_SIDE = "back/good/side/subject_003_back_good_side.mp4"  # 人眼約 19 下
MENDELEY_BAD_SIDE = (
    "back/bad/side/subject_003_back_bad_side.mp4"  # 人眼 26 下完整（片尾第 27 下沒放下）
)
MENDELEY_GOOD_FRONT = (
    "back/good/front/subject_001_back_good_front.mp4"  # 人眼 16 下（另有開頭拿啞鈴）
)


def _mendeley_video(rel: str) -> Path:
    """GC_MENDELEY_DIR＝含 back/ 的資料夾（也接受它的上一層 extracted/）；沒設或沒檔就 skip。"""
    root = os.environ.get("GC_MENDELEY_DIR")
    if not root:
        pytest.skip("GC_MENDELEY_DIR 沒設（Mendeley 資料集含 back/ 的資料夾）")
    base = Path(root).expanduser()
    if not (base / "back").is_dir() and (base / "Dataset Exercise Quality-wise" / "back").is_dir():
        base = base / "Dataset Exercise Quality-wise"
    path = base / rel
    if not path.is_file():
        pytest.skip(f"Mendeley 影片不存在：{path}")
    return path


def _pose_skip_reason(s: Settings) -> str | None:
    """同 tests/test_pipeline.py：真影片要 movenet 後端和它的 onnx。"""
    ps = load_pose_settings(s)
    if ps.backend != "movenet":
        return f"真影片要 movenet 後端，現在是 {ps.backend}"
    onnx = dataclasses.replace(s, pose_model=ps.movenet_variant).resolved_pose_onnx
    if not onnx.is_file():
        return f"pose onnx not found: {onnx}（設 GC_DATA_DIR／GC_MODEL_DIR 指到資料）"
    return None


class _RepFeatures:
    """觀察者：每完成一下記下 rep row 和外掛算的每下特徵（規則看的就是這些值）。"""

    def __init__(self) -> None:
        self.rules = load_exercise(EX, EXERCISES_DIR)
        self.rows: list[tuple[Any, dict[str, Any]]] = []

    def on_frame(self, rgb, out) -> None:
        """每幀不用做事。"""

    def on_rep(self, event, row) -> None:
        self.rows.append((row, rep_features(event, self.rules, EX)))

    def finish(self) -> dict:
        return {}


def _run_mendeley(rel: str, tmp_path: Path) -> tuple[dict, str]:
    video = _mendeley_video(rel)
    s = dataclasses.replace(load_settings(), runs_dir=tmp_path / "runs")
    reason = _pose_skip_reason(s)
    if reason:
        pytest.skip(reason)
    feats = _RepFeatures()
    # 只換觀察者（它們只加 session 的附加鍵，不影響計次和旗標）；把關（rep_gates）照預設，和 gc analyze 一樣。
    session = analyze_video(video, EX, settings=s, observers=[feats]).session
    keys = ("trunk_tilt_median", "trunk_swing_deg", "max_elbow_lift", "shrug_norm")
    lines = [
        f"{rel}: counted={session['summary']['reps_counted']} "
        f"view={session['summary']['dominant_view']}",
        "rep t_start-t_end counted reject min_elbow " + " ".join(keys) + " flags",
    ]
    for row, f in feats.rows:
        vals = " ".join("-" if f.get(k) is None else f"{f[k]:.2f}" for k in keys)
        lines.append(
            f"{row.rep} {row.t_start:.2f}-{row.t_end:.2f} {row.counted} "
            f"{row.reject_reason or '-'} {row.min_elbow} {vals} {';'.join(row.flags) or '-'}"
        )
    table = "\n".join(lines)
    print(table)  # pytest -s 看得到；失敗時也附在輸出裡
    return session, table


@pytest.mark.slow
def test_mendeley_good_side_counts_like_a_human(tmp_path):
    """驗收 (2) 好的側拍：程式和人眼（約 19 下）差 3 下以內。"""
    session, table = _run_mendeley(MENDELEY_GOOD_SIDE, tmp_path)
    assert session["summary"]["dominant_view"] == "side", table
    assert abs(session["summary"]["reps_counted"] - 19) <= 3, table


@pytest.mark.slow
def test_mendeley_bad_side_counts_and_raises_a_rule(tmp_path):
    """驗收 (2) 壞的側拍：候選下數和人眼（26 下）差 3 下以內、至少七成計入；計入的下至少一下觸發規則。

    沒計入的幾下是資料集的臉部馬賽克蓋到手臂（partial_range、low_confidence），見 doc。
    """
    session, table = _run_mendeley(MENDELEY_BAD_SIDE, tmp_path)
    reps = session["reps"]
    assert session["summary"]["dominant_view"] == "side", table
    assert abs(len(reps) - 26) <= 3, table
    assert 18 <= session["summary"]["reps_counted"] <= 26, table
    assert any(set(r["flags"]) & set(RULE_IDS) for r in reps if r["counted"]), table


@pytest.mark.slow
def test_mendeley_front_says_this_angle_cannot_be_judged(tmp_path):
    """驗收 (4) 正面：主要視角 front、每下沒有旗標、Verifier 對每條規則回 view_unobservable；
    計次照數（人眼 16 下，加上開頭拿啞鈴的一下）。"""
    session, table = _run_mendeley(MENDELEY_GOOD_FRONT, tmp_path)
    assert session["summary"]["dominant_view"] == "front", table
    assert all(r["flags"] == [] for r in session["reps"]), table
    assert abs(session["summary"]["reps_counted"] - 17) <= 2, table
    rules = load_exercise(EX, EXERCISES_DIR)
    for rule_id in RULE_IDS:
        claim = {"id": rule_id, "type": "form", "rule_id": rule_id, "text": "x", "evidence": []}
        v = verify_claim(claim, session, rules)
        print(rule_id, v.verdict, v.detail, to_status(v).reason_code)
        assert to_status(v).reason_code == "view_unobservable", rule_id
