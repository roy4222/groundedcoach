"""T5 pipeline（spec §6.5；AC-30、AC-31、AC-32）。"""

from __future__ import annotations

import csv
import dataclasses
import json
import re
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.config import POSE_MODEL_SUBDIR, REPO_ROOT, Settings
from groundedcoach.counting.features import frame_features
from groundedcoach.counting.session import assert_no_image
from groundedcoach.pipeline import POSES_CSV_FIELDS, analyze_video, new_session_id
from groundedcoach.schema import (
    REP_ROW_FIELDS,
    SESSION_EXTRA_FIELDS,
    SESSION_FIELDS,
    FramePose,
)
from groundedcoach.vision.fake_pose import FakeSinePose, curl_keypoints
from groundedcoach.vision.settings import load_pose_settings

KIMMERLE = "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"
COACHMISCH = "squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4"


def make_synthetic_video(path: Path, seconds: float = 12.0, fps: int = 30) -> Path:
    """畫面內容不重要（FakeSinePose 不看影像）；只要幀數與 fps 對。"""
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (640, 480))
    for i in range(round(seconds * fps)):
        f = np.full((480, 640, 3), 40, np.uint8)
        cv2.circle(f, (320, 240), 20 + i % 50, (200, 200, 200), -1)
        w.write(f)
    w.release()
    return path


@pytest.fixture
def synthetic(tmp_path) -> Path:
    return make_synthetic_video(tmp_path / "synthetic.mp4")


@pytest.fixture
def fake_settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")


def _square_pose(kp: np.ndarray) -> FramePose:
    return FramePose(frame_idx=0, t_sec=0.0, keypoints=kp, frame_w=192, frame_h=192)


@pytest.mark.parametrize("deg", [40.0, 70.0, 105.0, 150.0, 170.0])
def test_fake_pose_keypoints_give_elbow_angle(deg):
    f = frame_features(_square_pose(curl_keypoints(deg)), "bicep_curl", 0.3)
    assert f["elbow_angle_left"] == pytest.approx(deg, abs=0.01)
    assert f["elbow_angle_right"] == pytest.approx(deg, abs=0.01)
    assert np.all(curl_keypoints(deg)[:, 2] == pytest.approx(0.9))


def test_fake_pose_counts_calls_as_frame_idx():
    fake = FakeSinePose(fps=30)
    img = np.zeros((192, 192, 3), np.uint8)
    seen = [fake.infer(img) for _ in range(len(fake.angles) + 5)]
    assert fake.calls == len(fake.angles) + 5
    f = [frame_features(_square_pose(kp), "bicep_curl", 0.3)["elbow_angle_right"] for kp in seen]
    assert f[0] == pytest.approx(170.0, abs=0.01)  # lead 停在 top
    assert min(f) == pytest.approx(40.0, abs=0.5)
    assert f[-1] == pytest.approx(170.0, abs=0.01)  # 序列結束後停在 top


def test_fake_pose_pipeline_counts_five(synthetic, fake_settings):
    res = analyze_video(synthetic, "bicep_curl", settings=fake_settings)
    s = json.loads(res.json_path.read_text())
    assert res.json_path == fake_settings.runs_dir / "sessions" / f"{s['session_id']}.json"
    # 期中 10 鍵在前；別的模組掛上的觀察者多出的鍵只能是允許清單裡的（ROY-684）
    assert tuple(s)[: len(SESSION_FIELDS)] == SESSION_FIELDS
    assert set(tuple(s)[len(SESSION_FIELDS) :]) <= set(SESSION_EXTRA_FIELDS)
    assert s["summary"]["reps_counted"] == 5
    assert s["summary"]["reps_rejected"] == 0
    assert s["counter_mode"] == "hysteresis"
    assert all(isinstance(s["perf"][k], float) for k in ("e2e_fps", "pose_ms_p50", "pose_ms_p95"))
    assert s["perf"]["e2e_fps"] > 0
    assert s["model"]["pose"] == "fake_sine"
    assert s["source"] == {"type": "upload", "path_or_url": "synthetic.mp4", "license": None}
    assert s["summary"]["dominant_view"] == "34"
    assert 0 <= s["summary"]["mean_keypoint_conf"] <= 1
    # 每一下的 view 來自 window 內 ratio 中位數；FakeSinePose 肩寬／軀幹長 0.5
    assert {r["view"] for r in s["reps"]} == {"34"}
    with res.csv_path.open() as fh:
        rows = list(csv.reader(fh))
    assert res.csv_path.name == f"{s['session_id']}.csv"
    header = rows[0]
    assert tuple(header[:18]) == REP_ROW_FIELDS[:18] and len(rows) == 1 + 5
    i = header.index("rule_checks")
    assert all(c.startswith("metrics.") for c in header[18:i])  # D13：metrics 展開成 metrics.<名>
    # D2d：rule_checks 後面接頂層證據值（規則條件用到的特徵）
    assert header[i + 1 :] == ["upper_arm_range_deg", "shoulder_shift_norm", "eccentric_sec"]
    assert res.poses_csv is None
    assert [r.rep for r in res.rows] == [1, 2, 3, 4, 5]


def test_fake_pose_single_threshold_dump_poses(synthetic, fake_settings):
    res = analyze_video(
        synthetic,
        "bicep_curl",
        settings=fake_settings,
        counter_mode="single_threshold",
        dump_poses=True,
    )
    assert res.session["counter_mode"] == "single_threshold"
    assert res.poses_csv == res.json_path.with_name(f"{res.session['session_id']}.poses.csv")
    with res.poses_csv.open() as fh:
        rows = list(csv.DictReader(fh))
    assert tuple(rows[0]) == POSES_CSV_FIELDS
    assert len(rows) == 360  # 12 s × 30 fps，全部處理
    assert [int(r["frame_idx"]) for r in rows] == list(range(360))
    assert all(r["crop_y0"] == "" for r in rows)  # fake ⇒ lost_frames=0，永遠全幀
    assert {r["state"] for r in rows} >= {"TOP", "BOTTOM"}
    assert float(rows[0]["feature_value"]) == pytest.approx(170.0, abs=0.1)


def test_fake_pose_max_fps_skips_frames(synthetic, fake_settings):
    res = analyze_video(
        synthetic, "bicep_curl", settings=fake_settings, max_fps=15, dump_poses=True
    )
    with res.poses_csv.open() as fh:
        assert len(list(csv.DictReader(fh))) == 180


def test_fake_pose_progress_callback(synthetic, fake_settings):
    seen = []
    analyze_video(
        synthetic, "bicep_curl", settings=fake_settings, on_progress=lambda i, n: seen.append(i)
    )
    assert seen[0] == 1 and seen[-1] == 360


def test_source_path_is_relative_to_video_dir(tmp_path, fake_settings):
    vdir = tmp_path / "videos" / "bicep_curl"
    vdir.mkdir(parents=True)
    video = make_synthetic_video(vdir / "clip.mp4", seconds=2)
    s = dataclasses.replace(fake_settings, video_dir=tmp_path / "videos")
    res = analyze_video(video, "bicep_curl", settings=s)
    assert res.session["source"]["path_or_url"] == "bicep_curl/clip.mp4"
    assert str(tmp_path) not in res.json_path.read_text()


def test_no_reps_video_is_not_an_error(tmp_path, fake_settings):
    """1 s 的片：只有 lead 段，沒有完整一下 ⇒ reps 0、dominant_view 用全片（spec §9）。"""
    video = make_synthetic_video(tmp_path / "short.mp4", seconds=1)
    res = analyze_video(video, "bicep_curl", settings=fake_settings)
    assert res.session["summary"]["reps_counted"] == 0
    assert res.session["summary"]["dominant_view"] == "34"
    with res.csv_path.open() as fh:
        assert len(list(csv.reader(fh))) == 1


def test_new_session_id_format():
    for _ in range(50):
        sid = new_session_id(Path("/x/" + "a" * 60 + ".mp4"))
        assert re.fullmatch(r"[^/]{1,40}-\d{8}T\d{6}-[0-9a-f]{4}", sid)
        assert sid.startswith("a" * 40 + "-")


def test_new_session_id_unique(monkeypatch):
    """隨機碼確實放進 id：用依序不同的假 token_hex，不靠運氣（同一秒內真隨機 4 hex 會碰撞）。"""
    codes = iter(f"{i:04x}" for i in range(50))
    monkeypatch.setattr("groundedcoach.pipeline.secrets.token_hex", lambda n: next(codes))
    ids = {new_session_id(Path("/x/clip.mp4")) for _ in range(50)}
    assert len(ids) == 50


def test_fake_pose_synth_loaded_by_path():
    """合成序列在套件裡（ROY-674 從 tests/ 搬進來），裝成 wheel 後假模型也讀得到。"""
    from groundedcoach.vision import fake_pose

    assert fake_pose.SYNTH_PATH == REPO_ROOT / "src" / "groundedcoach" / "vision" / "_synth.py"
    assert fake_pose.SYNTH_PATH.is_file()


def _real_video_skip_reason(s: Settings) -> str | None:
    """真影片冒煙要不要 skip：回原因，不用 skip 回 None。

    照實際要載入的 onnx 檢查（conftest 的 pose_onnx 只看 GC_POSE_MODEL，沒設＝Lightning）。
    """
    ps = load_pose_settings(s)
    if ps.backend != "movenet":  # fake 後端看不到真影片，跑了只會 0 下
        return f"真影片冒煙要 movenet 後端，現在是 {ps.backend}"
    onnx = dataclasses.replace(s, pose_model=ps.movenet_variant).resolved_pose_onnx  # 同 movenet.py
    if not onnx.is_file():
        return f"pose onnx not found: {onnx}（設 GC_DATA_DIR／GC_MODEL_DIR 指到資料）"
    return None


@pytest.mark.parametrize(
    ("env", "has_115t", "want"),
    [
        ({"GC_POSE_MODEL": "fake"}, True, "要 movenet 後端，現在是 fake"),
        ({"GC_POSE_BACKEND": "fake"}, True, "要 movenet 後端，現在是 fake"),
        ({}, True, "要 movenet 後端，現在是 mediapipe"),  # ROY-670：預設改成 mediapipe
        ({"GC_POSE_BACKEND": "movenet"}, False, "115T/model_float32.onnx"),
        ({"GC_POSE_MODEL": "lightning"}, True, "115L/model_float32.onnx"),
        ({"GC_POSE_BACKEND": "movenet"}, True, None),
    ],
    ids=[
        "legacy-fake",
        "backend-fake",
        "default-mediapipe",
        "no-115t",
        "lightning-missing",
        "thunder-present",
    ],
)
def test_real_video_smoke_skip_reason(monkeypatch, tmp_path, env, has_115t, want):
    """選了 fake 後端時，真影片冒煙要 skip，不能拿 fake 跑真影片再 fail。"""
    for k in ("GC_POSE_BACKEND", "GC_POSE_MODEL", "GC_MOVENET_VARIANT", "GC_POSE_ONNX"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if has_115t:
        (tmp_path / "115T").mkdir()
        (tmp_path / "115T" / "model_float32.onnx").write_bytes(b"")
    reason = _real_video_skip_reason(Settings(data_dir=tmp_path, model_dir=tmp_path))
    if want is None:
        assert reason is None
    else:
        assert reason is not None and want in reason


@pytest.mark.slow
@pytest.mark.parametrize(
    ("rel", "exercise"),
    [(KIMMERLE, "bicep_curl"), (COACHMISCH, "squat")],
    ids=["kimmerle", "coachmisch"],
)
def test_real_video_smoke(rel, exercise, video_path, settings, tmp_path, monkeypatch):
    # 這條驗期中的 MoveNet；預設已改成 mediapipe（ROY-670），所以明講後端。
    # GC_POSE_MODEL 有設時照舊以它為準。MediaPipe 的真影片冒煙在 tests/vision/test_mediapipe_backend.py。
    monkeypatch.setenv("GC_POSE_BACKEND", "movenet")
    s = dataclasses.replace(settings, runs_dir=tmp_path / "runs")
    reason = _real_video_skip_reason(s)
    if reason:
        pytest.skip(reason)
    variant = load_pose_settings(s).movenet_variant  # 預設 thunder；GC_POSE_MODEL=lightning ⇒ 115L
    res = analyze_video(video_path(rel), exercise, settings=s)
    text = res.json_path.read_text()
    sess = json.loads(text)
    assert sess["summary"]["reps_counted"] >= 1
    assert 0 <= sess["summary"]["mean_keypoint_conf"] <= 1
    assert sess["model"]["onnx"] == f"{POSE_MODEL_SUBDIR[variant]}/model_float32.onnx"
    assert sess["source"]["path_or_url"] == rel
    assert not sess["source"]["path_or_url"].startswith("/")
    assert "base64" not in text and "/Volumes" not in text
    assert sess["perf"]["e2e_fps"] > 0
    assert sess["perf"]["pose_ms_p50"] > 0
    assert_no_image(sess)
