"""ROY-674：姿勢後端用一個設定切換，加後端只加一個檔。

subprocess 測試把 GC_* 環境變數全清掉，結果不受跑測試的人設了什麼影響。
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose
from groundedcoach.vision import backends
from groundedcoach.vision.backends import available_backends, make_backend
from groundedcoach.vision.settings import PoseSettings, load_pose_settings
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS, ViewThresholds, classify_view
from tests.test_golden_fake_curl import GOLDEN, drop_new_fields
from tests.test_pipeline import make_synthetic_video

POSE_ENV = (
    "GC_POSE_BACKEND",
    "GC_POSE_MODEL",
    "GC_MOVENET_VARIANT",
    "GC_FAKE_REPS",
    "GC_POSE_ONNX",
    "GC_MEDIAPIPE_MODEL",
)


@pytest.fixture
def clean_pose_env(monkeypatch):
    for k in POSE_ENV:
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def _pose(monkeypatch, **env) -> PoseSettings:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return load_pose_settings(Settings(data_dir=Path("/nonexistent")))


# ---- 設定 ----


def test_default_is_mediapipe_and_movenet_variant_thunder(clean_pose_env):
    """ROY-670 把預設後端改成 mediapipe；MoveNet 備援的版本仍預設 thunder。"""
    ps = _pose(clean_pose_env)
    assert (ps.backend, ps.movenet_variant, ps.fake_reps) == ("mediapipe", "thunder", 5)


def test_backend_and_variant_from_env(clean_pose_env):
    ps = _pose(clean_pose_env, GC_POSE_BACKEND="fake", GC_FAKE_REPS="3")
    assert (ps.backend, ps.fake_reps) == ("fake", 3)
    ps = _pose(clean_pose_env, GC_POSE_BACKEND="movenet", GC_MOVENET_VARIANT="lightning")
    assert (ps.backend, ps.movenet_variant) == ("movenet", "lightning")


@pytest.mark.parametrize(
    ("legacy", "backend", "variant"),
    [("fake", "fake", "thunder"), ("lightning", "movenet", "lightning"),
     ("thunder", "movenet", "thunder")],
)  # fmt: skip
def test_legacy_pose_model_wins(clean_pose_env, legacy, backend, variant):
    """舊變數 GC_POSE_MODEL 有設就以它為準，蓋過 GC_POSE_BACKEND／GC_MOVENET_VARIANT。"""
    other = "movenet" if backend == "fake" else "fake"
    ps = _pose(clean_pose_env, GC_POSE_BACKEND=other, GC_POSE_MODEL=legacy)
    assert (ps.backend, ps.movenet_variant) == (backend, variant)


def test_settings_pose_model_set_in_code_counts_as_legacy(clean_pose_env):
    """期中測試直接建 Settings(pose_model="fake")，不設環境變數。"""
    ps = load_pose_settings(Settings(data_dir=Path("/nonexistent"), pose_model="fake"))
    assert ps.backend == "fake"


@pytest.mark.parametrize(
    ("env", "msg"),
    [
        ({"GC_POSE_MODEL": "lightning2"}, "unknown GC_POSE_MODEL: lightning2 (known: fake, "),
        ({"GC_MOVENET_VARIANT": "large"}, "unknown GC_MOVENET_VARIANT: large (known: thunder, "),
        ({"GC_FAKE_REPS": "three"}, "GC_FAKE_REPS must be a non-negative integer"),
        ({"GC_FAKE_REPS": "-1"}, "GC_FAKE_REPS must be a non-negative integer"),
    ],
)
def test_bad_settings_are_gcerror(clean_pose_env, env, msg):
    with pytest.raises(GCError, match=msg.replace("(", r"\(")):
        _pose(clean_pose_env, **env)


# ---- 後端清單與加後端 ----


def test_available_backends():
    assert available_backends() == ["fake", "mediapipe", "movenet"]


def test_unknown_backend_lists_available(clean_pose_env):
    with pytest.raises(GCError) as ei:
        make_backend("nope", settings=_pose(clean_pose_env))
    assert str(ei.value) == (
        "unknown pose backend: nope (available: fake, mediapipe, movenet; set GC_POSE_BACKEND)"
    )


@pytest.fixture
def extra_backend_dir(tmp_path, monkeypatch):
    """多一個放後端檔的資料夾；測完把 import 進來的模組清掉。"""
    monkeypatch.setattr(backends, "__path__", [*backends.__path__, str(tmp_path)])
    yield tmp_path
    for name in ("dummy", "broken"):
        sys.modules.pop(f"{backends.__name__}.{name}", None)
        if hasattr(backends, name):
            delattr(backends, name)


DUMMY = """
from groundedcoach.vision.backends.fake import FakeBackend

NAME = "dummy"


class DummyBackend(FakeBackend):
    name = "dummy_sine"


def create(settings, fps):
    return DummyBackend(settings, fps)
"""


def test_adding_a_backend_is_adding_one_file(extra_backend_dir, clean_pose_env):
    before = available_backends()
    (extra_backend_dir / "dummy.py").write_text(DUMMY, encoding="utf-8")
    (extra_backend_dir / "_helper.py").write_text("X = 1\n", encoding="utf-8")  # 底線開頭不算
    after = available_backends()
    assert after == sorted([*before, "dummy"])
    clean_pose_env.setenv("GC_POSE_BACKEND", "dummy")
    b = make_backend(settings=load_pose_settings(Settings(data_dir=Path("/nonexistent"))))
    assert b.meta()["pose"] == "dummy_sine"


def test_backend_file_without_name_is_rejected(extra_backend_dir, clean_pose_env):
    (extra_backend_dir / "broken.py").write_text("def create(s, fps):\n    return None\n")
    with pytest.raises(GCError, match=r"broken\.py must define NAME = 'broken'"):
        make_backend("broken", settings=_pose(clean_pose_env))


# ---- 假後端 ----


def test_fake_backend_interface(clean_pose_env):
    ps = _pose(clean_pose_env, GC_POSE_BACKEND="fake")
    b = make_backend(settings=ps, fps=30)
    assert b.name == "fake_sine"
    assert b.conf_min == 0.3
    assert b.view_thresholds == DEFAULT_VIEW_THRESHOLDS
    assert b.meta() == {"pose": "fake_sine", "onnx": None, "threads": ps.base.ort_intra_threads}
    p = b.process(np.zeros((480, 640, 3), np.uint8), 0, 0.0)
    b.close()
    assert isinstance(p, FramePose)
    assert p.keypoints.shape == (17, 3) and (p.frame_w, p.frame_h) == (640, 480)
    assert p.crop_box is None  # 永遠全幀
    assert p.extra_keypoints is None and p.in_frame is None


# ---- 視角門檻可傳入 ----


def test_classify_view_thresholds_are_passable():
    assert classify_view([0.5]) == classify_view([0.5], DEFAULT_VIEW_THRESHOLDS)
    assert classify_view([0.5])[0] == "34"  # 預設值不變
    assert classify_view([0.5], ViewThresholds(front_min=0.45))[0] == "front"
    assert classify_view([0.5], ViewThresholds(side_max=0.55))[0] == "side"


# ---- gc analyze（subprocess） ----


def _gc(tmp_path: Path, video: Path, **env: str) -> subprocess.CompletedProcess:
    e = {k: v for k, v in os.environ.items() if not k.startswith("GC_")}
    e.pop("OPENROUTER_API_KEY", None)
    e.update(GC_RUNS_DIR=str(tmp_path / "runs"), GC_ENV_FILE="/nonexistent", **env)
    cmd = [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video),
           "--exercise", "bicep_curl", "--json"]  # fmt: skip
    return subprocess.run(cmd, env=e, cwd=tmp_path, capture_output=True, text=True, timeout=120)


@pytest.fixture(scope="module")
def synth13(tmp_path_factory) -> Path:
    return make_synthetic_video(tmp_path_factory.mktemp("v") / "synth13.mp4", seconds=13.0)


@pytest.mark.parametrize(("reps", "expected"), [(None, 5), ("3", 3)])
def test_cli_fake_backend_counts(tmp_path, synth13, reps, expected):
    env = {"GC_POSE_BACKEND": "fake"} | ({"GC_FAKE_REPS": reps} if reps else {})
    r = _gc(tmp_path, synth13, **env)
    assert r.returncode == 0, r.stderr
    s = json.loads(r.stdout)
    assert s["summary"]["reps_counted"] == expected
    assert s["model"] == {"pose": "fake_sine", "onnx": None, "threads": 4}


def test_cli_fake_backend_matches_golden(tmp_path, synth13):
    """新變數 GC_POSE_BACKEND=fake 的輸出和基準檔（ROY-635）逐鍵相同。

    舊變數 GC_POSE_MODEL=fake 的那一條在 test_golden_fake_curl.py。
    """
    r = _gc(tmp_path, synth13, GC_POSE_BACKEND="fake")
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    # ROY-662：登記的序列觀察者另寫逐幀序列檔，series_ref 路徑每次不同（含 session_id）
    assert got.pop("series_ref") == f"sessions/{got['session_id']}.series.json"
    del got["session_id"], got["perf"]
    drop_new_fields(got)  # 期中的鍵和基準檔比；期末新增的鍵與欄另外測
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert got == golden
    assert list(got) == list(golden)  # key 順序也一樣


def test_cli_unknown_backend_one_line_exit_2(tmp_path, synth13):
    r = _gc(tmp_path, synth13, GC_POSE_BACKEND="nope")
    assert r.returncode == 2
    lines = [ln for ln in r.stderr.splitlines() if ln.strip() and "onnxruntime" not in ln]
    assert lines == [
        "GCError: unknown pose backend: nope (available: fake, mediapipe, movenet; set GC_POSE_BACKEND)"
    ]


# ---- MoveNet（要模型檔；沒有就 skip） ----


def _require_onnx(path: Path) -> None:
    if not path.is_file():
        pytest.skip(f"pose onnx not found: {path}（設 GC_DATA_DIR／GC_MODEL_DIR 指到資料）")


@pytest.mark.slow
@pytest.mark.parametrize(
    ("env", "pose", "onnx"),
    [({"GC_POSE_BACKEND": "movenet"}, "movenet_thunder", "115T/model_float32.onnx"),
     ({"GC_POSE_BACKEND": "movenet", "GC_MOVENET_VARIANT": "lightning"}, "movenet_lightning",
      "115L/model_float32.onnx"),
     ({"GC_POSE_MODEL": "lightning"}, "movenet_lightning", "115L/model_float32.onnx")],
    ids=["default-thunder", "variant-lightning", "legacy-lightning"],
)  # fmt: skip
def test_movenet_backend_variants(clean_pose_env, env, pose, onnx):
    """選 movenet、不設 GC_POSE_MODEL ⇒ movenet_thunder；兩種切到 lightning 的寫法都行。"""
    for k, v in env.items():
        clean_pose_env.setenv(k, v)
    base = load_settings()  # 不設 GC_POSE_MODEL 時 pose_model 是期中預設 "lightning"
    base = dataclasses.replace(base, runs_dir=Path("/nonexistent"))
    _require_onnx(base.resolved_model_dir / onnx)
    b = make_backend(settings=load_pose_settings(base))
    assert b.meta() == {"pose": pose, "onnx": onnx, "threads": base.ort_intra_threads}
    assert b.name == pose and b.conf_min == 0.3
    p = b.process(np.zeros((480, 640, 3), np.uint8), 0, 0.0)
    b.close()
    assert p.keypoints.shape == (17, 3) and p.in_frame is None and p.extra_keypoints is None


# ---- 缺陷案例的重跑指令要重現同一個後端（eval/flaw_run.py） ----


def _rerun_pose_env(cmd: str) -> dict[str, str]:
    import shlex

    return {
        k: v
        for k, _, v in (t.partition("=") for t in shlex.split(cmd))
        if k.startswith("GC_") and k != "GC_DATA_DIR" and k != "GC_RUNS_DIR"
    }


@pytest.mark.parametrize(
    ("env", "want"),
    [
        # ROY-670 的新預設 mediapipe：後端自己帶 GC_MEDIAPIPE_MODEL
        ({}, {"GC_POSE_MODEL": "", "GC_POSE_BACKEND": "mediapipe", "GC_MEDIAPIPE_MODEL": "full"}),
        ({"GC_POSE_BACKEND": "movenet"}, {"GC_POSE_MODEL": "thunder"}),  # 期中這裡寫死 lightning
        ({"GC_POSE_BACKEND": "fake"}, {"GC_POSE_MODEL": "fake", "GC_FAKE_REPS": "5"}),
        (
            {"GC_POSE_BACKEND": "fake", "GC_FAKE_REPS": "3"},
            {"GC_POSE_MODEL": "fake", "GC_FAKE_REPS": "3"},
        ),
        (
            {"GC_POSE_BACKEND": "movenet", "GC_MOVENET_VARIANT": "lightning"},
            {"GC_POSE_MODEL": "lightning"},
        ),
        ({"GC_POSE_MODEL": "fake"}, {"GC_POSE_MODEL": "fake", "GC_FAKE_REPS": "5"}),
    ],
)
def test_flaw_rerun_command_reproduces_backend(clean_pose_env, tmp_path, env, want):
    from groundedcoach.eval.flaw_run import rerun_command

    for k, v in env.items():
        clean_pose_env.setenv(k, v)
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "r")
    first = load_pose_settings(s)
    cmd = rerun_command("F5", s, fake=True, lang="en", video=None)
    got = _rerun_pose_env(cmd)
    assert got == want
    # 照重跑指令的環境變數再讀一次設定 ⇒ 同一個後端
    for k in POSE_ENV:
        clean_pose_env.delenv(k, raising=False)
    for k, v in got.items():
        clean_pose_env.setenv(k, v)
    again = load_pose_settings(Settings(data_dir=tmp_path))
    assert (again.backend, again.movenet_variant, again.fake_reps) == (
        first.backend, first.movenet_variant, first.fake_reps
    )  # fmt: skip


@pytest.mark.slow
def test_real_video_legacy_lightning_still_uses_115l(clean_pose_env, video_path, tmp_path):
    """舊模型路徑還要被測到：GC_POSE_MODEL=lightning 跑整支真影片 ⇒ 115L。"""
    from groundedcoach.pipeline import analyze_video

    clean_pose_env.setenv("GC_POSE_MODEL", "lightning")
    s = dataclasses.replace(load_settings(), runs_dir=tmp_path / "runs")
    _require_onnx(s.resolved_model_dir / "115L" / "model_float32.onnx")
    rel = "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"
    sess = analyze_video(video_path(rel), "bicep_curl", settings=s).session
    assert sess["model"]["pose"] == "movenet_lightning"
    assert sess["model"]["onnx"] == "115L/model_float32.onnx"
    assert sess["summary"]["reps_counted"] >= 1
