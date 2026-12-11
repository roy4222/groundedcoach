"""evalkit.segment：快取的關鍵點重播進 ROY-684 的 FrameProcessor，切出每一下。"""

from __future__ import annotations

import numpy as np
import pytest

from groundedcoach.analysis.frame_processor import FrameProcessor
from groundedcoach.config import Settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.evalkit.cache import load_or_compute
from groundedcoach.evalkit.segment import ReplayBackend, count_reps
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.video import iter_frames
from tests.test_pipeline import make_synthetic_video


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs", pose_model="fake")


def _key(rows):
    return [(r.rep, r.side, r.t_start, r.t_end, r.counted, r.reject_reason) for r in rows]


def test_replaying_cache_gives_exactly_the_reps_of_live_analysis(tmp_path, settings):
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=13.0, fps=10)
    ps = load_pose_settings(settings)
    rules = load_exercise("bicep_curl", settings.exercises_dir)

    live_backend = make_backend(settings=ps, fps=10.0)
    live = FrameProcessor("bicep_curl", rules, live_backend, exercises_dir=settings.exercises_dir)
    for idx, t, rgb in iter_frames(video):
        live.push(rgb, idx, t)
    live_backend.close()

    track, _ = load_or_compute(
        video, tmp_path / "cache", "fake_sine", lambda fps: make_backend(settings=ps, fps=fps)
    )
    replayed = count_reps(track, "bicep_curl", rules, live_backend, settings.exercises_dir)

    assert sum(r.counted for r in replayed) == 5  # 假後端固定 5 下（GC_FAKE_REPS 預設）
    assert _key(replayed) == _key(live.rows)


def test_replay_backend_refuses_frames_that_are_not_in_the_cache(tmp_path, settings):
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=1.0, fps=10)
    ps = load_pose_settings(settings)
    track, _ = load_or_compute(
        video, tmp_path / "cache", "fake_sine", lambda fps: make_backend(settings=ps, fps=fps)
    )
    replay = ReplayBackend(track, like=make_backend(settings=ps, fps=10.0))

    with pytest.raises(GCError, match="99"):
        replay.process(np.zeros((1, 1, 3), np.uint8), 99, 9.9)
