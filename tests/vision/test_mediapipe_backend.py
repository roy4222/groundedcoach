"""ROY-670：MediaPipe 姿勢後端。

不需要模型檔的測試用假的 landmarker；要真模型、真影片的標 slow，檔案不在就 skip。
subprocess 測試把姿勢相關的 GC_* 環境變數清掉，結果不受跑測試的人設了什麼影響。
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT, Settings, load_settings
from groundedcoach.errors import GCError
from groundedcoach.schema import KEYPOINT_NAMES
from groundedcoach.vision import settings as vision_settings
from groundedcoach.vision.backends import available_backends, make_backend
from groundedcoach.vision.backends import mediapipe as mpb
from groundedcoach.vision.keypoint_adapter import EXTRA_NAMES, MP_NAMES
from groundedcoach.vision.settings import load_pose_settings, rerun_env

POSE_ENV = (
    "GC_POSE_BACKEND",
    "GC_POSE_MODEL",
    "GC_MOVENET_VARIANT",
    "GC_FAKE_REPS",
    "GC_POSE_ONNX",
    "GC_MEDIAPIPE_MODEL",
)
KIMMERLE = "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"
AMANDAKING = "bicep_curl/bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4"  # 正面


@pytest.fixture
def clean_pose_env(monkeypatch):
    for k in POSE_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(vision_settings, "_warned", set())
    return monkeypatch


def _settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path, model_dir=tmp_path / "models", runs_dir=tmp_path / "runs")


def _fake_model(tmp_path: Path, size: str = "full") -> Path:
    p = tmp_path / "models" / "mediapipe" / f"pose_landmarker_{size}.task"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"not a real model")
    return p


def _clean_env(**extra) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in POSE_ENV}
    env.update(extra)
    return env


# ---- 設定 ----


def test_default_backend_is_mediapipe_full(clean_pose_env, tmp_path):
    ps = load_pose_settings(_settings(tmp_path))
    assert ps.backend == "mediapipe"
    assert mpb.model_size() == "full"
    assert "mediapipe" in available_backends()


@pytest.mark.parametrize("size", ["heavy", "full", "lite"])
def test_model_size_from_env(clean_pose_env, size):
    clean_pose_env.setenv("GC_MEDIAPIPE_MODEL", size)
    assert mpb.model_size() == size
    assert mpb.model_relpath(size) == f"mediapipe/pose_landmarker_{size}.task"


def test_bad_model_size_is_gcerror(clean_pose_env):
    clean_pose_env.setenv("GC_MEDIAPIPE_MODEL", "medium")
    with pytest.raises(GCError, match=r"unknown GC_MEDIAPIPE_MODEL: medium \(known: heavy, full"):
        mpb.model_size()


def test_rerun_env_carries_backend_own_setting(clean_pose_env, tmp_path):
    clean_pose_env.setenv("GC_MEDIAPIPE_MODEL", "heavy")
    env = rerun_env(load_pose_settings(_settings(tmp_path)))
    assert env == {
        "GC_POSE_MODEL": "",
        "GC_POSE_BACKEND": "mediapipe",
        "GC_MEDIAPIPE_MODEL": "heavy",
    }


def test_flaw_rerun_command_reproduces_mediapipe(clean_pose_env, tmp_path):
    """缺陷案例的重跑指令照實際用的後端與大小寫環境變數；照它再讀一次是同一個設定。"""
    import shlex

    from groundedcoach.eval.flaw_run import rerun_command

    clean_pose_env.setenv("GC_MEDIAPIPE_MODEL", "heavy")
    s = _settings(tmp_path)
    cmd = rerun_command("F5", s, fake=True, lang="en", video=None)
    got = {k: v for k, _, v in (t.partition("=") for t in shlex.split(cmd)) if k in POSE_ENV}
    assert got == {
        "GC_POSE_MODEL": "",
        "GC_POSE_BACKEND": "mediapipe",
        "GC_MEDIAPIPE_MODEL": "heavy",
    }
    for k in POSE_ENV:
        clean_pose_env.delenv(k, raising=False)
    for k, v in got.items():
        clean_pose_env.setenv(k, v)
    assert load_pose_settings(Settings(data_dir=tmp_path)).backend == "mediapipe"
    assert mpb.model_size() == "heavy"


def test_conf_min_reproduces_d2b2_tables():
    """ROY-684 起特徵用後端的 conf_min；0.3 ＝ D2b2 結果頁當時用的值（改它要重跑三張表）。"""
    assert mpb.MediaPipeBackend.conf_min == 0.3


def test_view_thresholds_are_mediapipe_own():
    """D2b2 表 3：MediaPipe 的比值比 MoveNet 小，正面門檻另外校（0.58），不沿用 MoveNet 的 0.66。"""
    from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS, classify_view

    th = mpb.MediaPipeBackend.view_thresholds
    assert (th.front_min, th.side_max) == (0.58, 0.26)
    # D2b2 實測：MediaPipe 正面影片中位數最低 0.628、非正面最高 0.541
    assert classify_view([0.628], th)[0] == "front"
    assert classify_view([0.628], DEFAULT_VIEW_THRESHOLDS)[0] == "34"  # 用 MoveNet 的門檻會判錯
    assert classify_view([0.541], th)[0] == "34"


# ---- 舊變數蓋過新設定時要出聲（ROY-674 審查建議 2） ----


def test_legacy_overriding_new_backend_warns_once(clean_pose_env, tmp_path, capsys):
    clean_pose_env.setenv("GC_POSE_MODEL", "lightning")
    clean_pose_env.setenv("GC_POSE_BACKEND", "mediapipe")
    ps = load_pose_settings(_settings(tmp_path))
    load_pose_settings(_settings(tmp_path))  # 第二次不重印
    assert (ps.backend, ps.movenet_variant) == ("movenet", "lightning")  # 舊變數仍以它為準
    err = capsys.readouterr().err.strip().splitlines()
    assert err == [
        "warning: GC_POSE_MODEL=lightning overrides GC_POSE_BACKEND=mediapipe; "
        "unset GC_POSE_MODEL (check .env) to use the new settings"
    ]


def test_legacy_overriding_variant_warns(clean_pose_env, tmp_path, capsys):
    clean_pose_env.setenv("GC_POSE_MODEL", "lightning")
    clean_pose_env.setenv("GC_MOVENET_VARIANT", "thunder")
    load_pose_settings(_settings(tmp_path))
    assert "overrides GC_MOVENET_VARIANT=thunder" in capsys.readouterr().err


@pytest.mark.parametrize(
    "env",
    [
        {"GC_POSE_MODEL": "lightning"},  # 只有舊變數：沒有被蓋掉的新設定
        {"GC_POSE_MODEL": "thunder", "GC_POSE_BACKEND": "movenet"},  # 兩邊一致
        {"GC_POSE_BACKEND": "movenet"},  # 只有新變數
    ],
)
def test_no_warning_when_nothing_is_overridden(clean_pose_env, tmp_path, capsys, env):
    for k, v in env.items():
        clean_pose_env.setenv(k, v)
    load_pose_settings(_settings(tmp_path))
    assert capsys.readouterr().err == ""


# ---- 擋下的輸入：一行錯誤，不是 traceback ----


def test_missing_model_names_fetch_script(clean_pose_env, tmp_path):
    with pytest.raises(GCError) as ei:
        make_backend(settings=load_pose_settings(_settings(tmp_path)))
    msg = str(ei.value)
    assert msg.startswith("mediapipe model not found: ")
    assert "pose_landmarker_full.task" in msg
    assert "scripts/fetch_pose_models.sh full" in msg
    assert "\n" not in msg


def test_cli_missing_model_one_line_exit_2(tmp_path):
    from tests.test_pipeline import make_synthetic_video

    video = tmp_path / "v.mp4"
    make_synthetic_video(video, seconds=0.2)
    r = subprocess.run(
        [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video),
         "--exercise", "bicep_curl"],
        capture_output=True, text=True, cwd=REPO_ROOT,
        env=_clean_env(GC_POSE_BACKEND="mediapipe", GC_MODEL_DIR=str(tmp_path / "empty"),
                       GC_RUNS_DIR=str(tmp_path / "runs")),
    )  # fmt: skip
    assert r.returncode == 2, r.stderr
    # 去掉 onnxruntime 自己啟動時印的警告（CI 的 Linux runner 會印 GetPciBusId；同 tests/test_cli.py 的 _err_lines）
    lines = [ln for ln in r.stderr.splitlines() if ln.strip() and "onnxruntime" not in ln]
    assert len(lines) == 1, r.stderr
    assert lines[0].startswith("GCError: mediapipe model not found: ")
    assert "scripts/fetch_pose_models.sh" in lines[0]


def test_mediapipe_not_installed_is_one_line(clean_pose_env, tmp_path, monkeypatch, capsys):
    """沒裝 mediapipe 的環境選 mediapipe ⇒ CLI 一行錯誤、結束碼 2。"""
    from groundedcoach import cli
    from tests.test_pipeline import make_synthetic_video

    _fake_model(tmp_path)
    video = tmp_path / "v.mp4"
    make_synthetic_video(video, seconds=0.2)
    monkeypatch.setitem(sys.modules, "mediapipe", None)  # import mediapipe ⇒ ImportError
    clean_pose_env.setenv("GC_MODEL_DIR", str(tmp_path / "models"))
    clean_pose_env.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    rc = cli.main(["analyze", str(video), "--exercise", "bicep_curl"])
    err = capsys.readouterr().err.strip().splitlines()
    assert rc == 2
    assert len(err) == 1
    assert err[0].startswith("GCError: mediapipe is not installed")
    assert "GC_POSE_BACKEND=movenet" in err[0]


def test_missing_system_library_is_one_line(clean_pose_env, tmp_path, monkeypatch):
    """乾淨的 Linux（例：python:3.13-slim）缺 libEGL／libGLESv2：建 landmarker 時 OSError ⇒ 一行 GCError。"""

    def boom(options):
        raise OSError("libEGL.so.1: cannot open shared object file: No such file or directory")

    vision = SimpleNamespace(
        PoseLandmarker=SimpleNamespace(create_from_options=boom),
        PoseLandmarkerOptions=lambda **kw: kw,
        RunningMode=SimpleNamespace(VIDEO="video"),
    )
    tasks = SimpleNamespace(
        vision=vision,
        BaseOptions=type("BaseOptions", (), {
            "__init__": lambda self, **kw: None,
            "Delegate": SimpleNamespace(CPU="cpu"),
        }),
    )  # fmt: skip
    monkeypatch.setattr(mpb, "_import_mediapipe", lambda: SimpleNamespace(tasks=tasks))
    _fake_model(tmp_path)
    with pytest.raises(GCError) as ei:
        make_backend(settings=load_pose_settings(_settings(tmp_path)))
    msg = str(ei.value)
    assert msg.startswith("mediapipe could not load its native library: libEGL.so.1")
    assert "apt install libegl1 libgles2" in msg and "GC_POSE_BACKEND=movenet" in msg
    assert "\n" not in msg


def test_other_backends_work_without_mediapipe(clean_pose_env, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "mediapipe", None)
    assert "mediapipe" in available_backends()  # 只列檔名，不 import
    b = make_backend("fake", settings=load_pose_settings(_settings(tmp_path)))
    assert b.meta()["pose"] == "fake_sine"


# ---- 用假的 landmarker 測轉換、平滑、時間戳（不需要模型檔） ----


def _lm33(dx: float = 0.0, vis: float = 0.9) -> list[SimpleNamespace]:
    """33 個假 NormalizedLandmark：x 隨編號遞增，整體可平移 dx。"""
    return [
        SimpleNamespace(x=0.2 + i * 0.01 + dx, y=0.1 + i * 0.02, z=0.0, visibility=vis,
                        presence=0.95)
        for i in range(33)
    ]  # fmt: skip


class _FakeLandmarker:
    def __init__(self, frames):
        self.frames = list(frames)  # 每幀回的 33 點；None ＝ 沒抓到人
        self.ts: list[int] = []
        self.closed = False

    def detect_for_video(self, image, ts_ms):
        self.ts.append(ts_ms)
        lms = self.frames.pop(0)
        return SimpleNamespace(pose_landmarks=[] if lms is None else [lms])

    def close(self):
        self.closed = True


def _backend_with(frames) -> mpb.MediaPipeBackend:
    from groundedcoach.vision.smoothing import KeypointSmoother

    b = mpb.MediaPipeBackend.__new__(mpb.MediaPipeBackend)
    b._mp = SimpleNamespace(
        Image=lambda image_format, data: data, ImageFormat=SimpleNamespace(SRGB="srgb")
    )
    b._landmarker = _FakeLandmarker(frames)
    b._smoother = KeypointSmoother()
    b._last_ts = -1
    b.name = "mediapipe_full"
    b._meta = {"pose": b.name, "onnx": "mediapipe/pose_landmarker_full.task", "threads": None}
    return b


def test_process_outputs_midterm_format():
    b = _backend_with([_lm33()])
    p = b.process(np.zeros((40, 60, 3), np.uint8), 7, 0.25)
    assert (p.frame_idx, p.t_sec, p.frame_w, p.frame_h) == (7, 0.25, 60, 40)
    assert p.keypoints.shape == (17, 3) and p.keypoints.dtype == np.float32
    ls = KEYPOINT_NAMES.index("left_shoulder")
    assert p.keypoints[ls, 1] == pytest.approx(0.2 + 11 * 0.01)  # x ← MediaPipe 11
    assert p.keypoints[ls, 0] == pytest.approx(0.1 + 11 * 0.02)  # y
    assert p.keypoints[ls, 2] == pytest.approx(0.9)  # visibility
    assert p.in_frame is not None and p.in_frame.dtype == bool
    assert set(p.extra_keypoints) == set(EXTRA_NAMES)
    assert p.crop_box is None and p.pose_ms >= 0


def test_process_marks_points_outside_frame():
    lms = _lm33()
    lms[MP_NAMES.index("right_ankle")].y = 1.3
    p = _backend_with([lms]).process(np.zeros((40, 60, 3), np.uint8), 0, 0.0)
    out = {KEYPOINT_NAMES[i] for i in np.flatnonzero(~p.in_frame)}
    assert out == {"right_ankle"}


def test_no_person_gives_zero_scores_and_restarts_smoothing():
    """沒抓到人的幀：17 點全 0；平滑重新開始，人回來後不拿消失前的位置算中位數。"""
    b = _backend_with([_lm33(dx=0.0), _lm33(dx=0.0), None, _lm33(dx=0.3), _lm33(dx=0.3)])
    frame = np.zeros((40, 60, 3), np.uint8)
    first = b.process(frame, 0, 0.0)
    b.process(frame, 1, 1 / 30)
    lost = b.process(frame, 2, 2 / 30)
    assert not lost.keypoints.any() and not lost.in_frame.any() and lost.extra_keypoints is None
    back = b.process(frame, 3, 3 / 30)
    again = b.process(frame, 4, 4 / 30)
    ls = KEYPOINT_NAMES.index("left_shoulder")
    # 沒有重新開始的話，緩衝是 [0, 0, 0.3] ⇒ 中位數還在舊位置
    assert back.keypoints[ls, 1] == pytest.approx(first.keypoints[ls, 1] + 0.3)
    assert again.keypoints[ls, 1] == pytest.approx(first.keypoints[ls, 1] + 0.3)


def test_smoothing_uses_recent_frames_while_tracked():
    b = _backend_with([_lm33(dx=0.0), _lm33(dx=0.1)])
    frame = np.zeros((40, 60, 3), np.uint8)
    first = b.process(frame, 0, 0.0)
    second = b.process(frame, 1, 1 / 30)
    ls = KEYPOINT_NAMES.index("left_shoulder")
    assert second.keypoints[ls, 1] == pytest.approx(
        first.keypoints[ls, 1] + 0.05
    )  # [0, 0.1] 的中位數


def test_timestamps_strictly_increase():
    b = _backend_with([_lm33()] * 4)
    frame = np.zeros((4, 4, 3), np.uint8)
    for i, t in enumerate((0.0, 0.0004, 0.0004, 0.5)):  # 前三幀四捨五入都是 0 毫秒
        b.process(frame, i, t)
    assert b._landmarker.ts == [0, 1, 2, 500]


def test_close_is_idempotent():
    b = _backend_with([])
    lm = b._landmarker
    b.close()
    b.close()
    assert lm.closed


# ---- 真模型（slow；模型檔或影片不在就 skip） ----


def _real_settings(tmp_path: Path, size: str = "full") -> Settings:
    s = dataclasses.replace(load_settings(), runs_dir=tmp_path / "runs")
    model = s.resolved_model_dir / mpb.model_relpath(size)
    if not model.is_file():
        pytest.skip(f"mediapipe model not found: {model}（scripts/fetch_pose_models.sh {size}）")
    return s


@pytest.mark.slow
def test_real_model_interface(clean_pose_env, tmp_path):
    s = _real_settings(tmp_path)
    b = make_backend(settings=load_pose_settings(s))
    assert b.meta() == {
        "pose": "mediapipe_full",
        "onnx": "mediapipe/pose_landmarker_full.task",
        "threads": None,
    }
    assert b.name == "mediapipe_full" and b.conf_min == mpb.CONF_MIN
    p = b.process(np.zeros((480, 640, 3), np.uint8), 0, 0.0)  # 黑畫面：沒有人
    b.close()
    assert p.keypoints.shape == (17, 3) and not p.keypoints.any()


@pytest.mark.slow
@pytest.mark.parametrize("size", ["full", "heavy"])
def test_real_video_mediapipe(clean_pose_env, video_path, tmp_path, size):
    from groundedcoach.pipeline import analyze_video

    clean_pose_env.setenv("GC_MEDIAPIPE_MODEL", size)
    s = _real_settings(tmp_path, size)
    res = analyze_video(video_path(KIMMERLE), "bicep_curl", settings=s)
    text = res.json_path.read_text()
    sess = json.loads(text)
    assert sess["model"] == {
        "pose": f"mediapipe_{size}",
        "onnx": f"mediapipe/pose_landmarker_{size}.task",
        "threads": None,
    }
    assert sess["summary"]["reps_counted"] >= 1
    assert 0 <= sess["summary"]["mean_keypoint_conf"] <= 1
    assert sess["perf"]["pose_ms_p50"] > 0
    assert "/Volumes" not in text and "base64" not in text


@pytest.mark.slow
def test_real_lite_warns_but_runs(tmp_path, video_path):
    from tests.test_pipeline import make_synthetic_video

    s = _real_settings(tmp_path, "lite")
    video = tmp_path / "v.mp4"
    make_synthetic_video(video, seconds=0.2)
    r = subprocess.run(
        [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video),
         "--exercise", "bicep_curl"],
        capture_output=True, text=True, cwd=REPO_ROOT,
        env=_clean_env(GC_MEDIAPIPE_MODEL="lite", GC_MODEL_DIR=str(s.resolved_model_dir),
                       GC_RUNS_DIR=str(tmp_path / "runs")),
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    warns = [ln for ln in r.stderr.splitlines() if ln.startswith("warning: GC_MEDIAPIPE_MODEL")]
    assert warns == [
        "warning: GC_MEDIAPIPE_MODEL=lite was inaccurate in the 12/10 test "
        "(8 reps counted for 6); prefer full or heavy"
    ]
    assert "reps_counted=" in r.stdout


@pytest.mark.slow
@pytest.mark.parametrize("t_sec", [5.0, 10.0, 20.0])
def test_real_frame_left_right_match_movenet(clean_pose_env, video_path, tmp_path, t_sec):
    """同一幀：MediaPipe 和 MoveNet 的左右肩、左右髖，每組一左一右的 x 大小關係都相同。"""
    import importlib.util

    path = REPO_ROOT / "experiments" / "D2b2_pose_backend_compare" / "lr_check.py"
    spec = importlib.util.spec_from_file_location("d2b2_lr_check", path)
    lr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lr)
    s = _real_settings(tmp_path)
    onnx = dataclasses.replace(s, pose_model="thunder").resolved_pose_onnx
    if not onnx.is_file():
        pytest.skip(f"pose onnx not found: {onnx}")
    r = lr.check(video_path(AMANDAKING), s, t_sec)
    assert r["lr_consistent"] is True, r
    # 正面拍：被拍的人的左肩在畫面右邊（x 比右肩大），兩個後端都一樣
    for name in ("mediapipe", "movenet"):
        assert r[name]["x"]["left_shoulder"] > r[name]["x"]["right_shoulder"], r


@pytest.mark.slow
def test_real_video_frame_by_frame_equals_analyze_video(clean_pose_env, video_path, tmp_path):
    """預設後端 MediaPipe：逐幀餵 FrameProcessor（即時）和 analyze_video（上傳）逐下完全相同（ROY-684 的等價）。"""
    from groundedcoach.analysis.frame_processor import FrameProcessor
    from groundedcoach.counting.rules import load_exercise
    from groundedcoach.pipeline import analyze_video
    from groundedcoach.vision.video import iter_frames, probe

    s = _real_settings(tmp_path)
    video = video_path(KIMMERLE)
    batch = analyze_video(video, "bicep_curl", settings=s, rep_gates=[])
    assert batch.session["model"]["pose"] == "mediapipe_full"

    backend = make_backend(settings=load_pose_settings(s), fps=probe(video).fps)
    rules = load_exercise("bicep_curl", s.exercises_dir)
    proc = FrameProcessor("bicep_curl", rules, backend, "hysteresis", (), ())
    try:
        for idx, t, rgb in iter_frames(video):
            proc.push(rgb, idx, t)
    finally:
        backend.close()
    res = proc.finish(batch.session["source"], batch.session["summary"]["duration_sec"])
    assert res.session["summary"]["reps_counted"] >= 1
    assert [r.to_dict() for r in res.rows] == [r.to_dict() for r in batch.rows]
