"""T3：Baseline 抽幀、上傳警語、影像不進 log（AC-23）。"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.llm.baseline import BASELINE_UPLOAD_WARNING, baseline_coach, sample_frames
from groundedcoach.llm.client import FakeClient
from tests.fixtures.llm.synth_video import write_synth_mp4


@pytest.fixture(scope="module")
def video10s(tmp_path_factory):
    p = tmp_path_factory.mktemp("bl") / "synth10s.mp4"
    return write_synth_mp4(p, seconds=10.0, fps=30, w=1280, h=720)


def test_sample_frames(video10s):
    frames = sample_frames(video10s, n=8, max_side=512)
    assert len(frames) == 8
    for b in frames:
        assert isinstance(b, bytes) and b[:2] == b"\xff\xd8"
        img = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
        assert max(img.shape[:2]) <= 512
    assert len(set(frames)) == 8  # 移動方塊 ⇒ 每張都不同（真的是不同時間點）


def test_sample_frames_small_video_not_upscaled(tmp_path):
    p = write_synth_mp4(tmp_path / "small.mp4", seconds=0.2, fps=30, w=320, h=180)
    frames = sample_frames(p, n=8)
    assert len(frames) == 6  # 只有 6 幀 ⇒ 全拿
    img = cv2.imdecode(np.frombuffer(frames[0], np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (180, 320)


def test_sample_frames_bad_path(tmp_path):
    with pytest.raises(GCError, match="nope.mp4"):
        sample_frames(tmp_path / "nope.mp4")


def test_baseline_coach(video10s, tmp_path, capsys):
    s = Settings(runs_dir=tmp_path)
    fc = FakeClient(settings=s)
    res = baseline_coach(video10s, "bicep_curl", "en", fc)
    assert res.text == "FAKE"
    assert BASELINE_UPLOAD_WARNING["en"] in capsys.readouterr().err
    (msgs,) = fc.calls
    parts = msgs[1]["content"]
    assert sum(p["type"] == "image_url" for p in parts) == 8
    log_text = (tmp_path / "llm_calls.jsonl").read_text()
    row = fc.logger.read_all()[0]
    assert row["n_images"] == 8 and row["mode"] == "baseline"
    assert row["prompt_ref"] == "baseline_v1"
    assert "data:image" not in log_text and "base64" not in log_text


def test_baseline_warning_zh(video10s, tmp_path, capsys):
    baseline_coach(video10s, "squat", "zh", FakeClient(settings=Settings(runs_dir=tmp_path)), 2)
    assert BASELINE_UPLOAD_WARNING["zh"] in capsys.readouterr().err
