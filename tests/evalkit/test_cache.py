"""evalkit.cache：關鍵點快取，每個姿勢模型各一份；第二次直接讀快取、不跑模型。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.evalkit.cache import load_or_compute
from groundedcoach.schema import FramePose
from tests.test_pipeline import make_synthetic_video


class StubBackend:
    """關鍵點＝frame_idx／100，好核對；記錄被呼叫幾次。"""

    def __init__(self, offset: float = 0.0):
        self.offset = offset
        self.calls = 0

    def process(self, rgb: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        self.calls += 1
        kp = np.full((17, 3), frame_idx / 100 + self.offset, np.float32)
        return FramePose(frame_idx, t_sec, kp, frame_w=rgb.shape[1], frame_h=rgb.shape[0])


class Factory:
    def __init__(self, offset: float = 0.0):
        self.offset = offset
        self.made: list[StubBackend] = []

    def __call__(self, fps: float) -> StubBackend:
        b = StubBackend(self.offset)
        self.made.append(b)
        return b


@pytest.fixture
def video(tmp_path) -> Path:
    return make_synthetic_video(tmp_path / "subject_1_squat_good_side.mp4", seconds=1.0, fps=10)


def test_first_run_computes_every_frame_second_run_reads_cache(video, tmp_path):
    cache_dir = tmp_path / "cache"
    first = Factory()

    track, hit = load_or_compute(video, cache_dir, "stub", first)

    assert hit is False
    assert [b.calls for b in first.made] == [10]
    assert track.frame_idx.tolist() == list(range(10))
    assert track.t_sec.tolist() == pytest.approx([i / 10 for i in range(10)])
    assert track.keypoints.shape == (10, 17, 3)
    assert track.keypoints[3, 0, 0] == pytest.approx(0.03)
    assert (track.frame_w, track.frame_h) == (640, 480)

    again = Factory()
    cached, hit = load_or_compute(video, cache_dir, "stub", again)

    assert hit is True
    assert again.made == []  # 沒建模型
    np.testing.assert_array_equal(cached.keypoints, track.keypoints)
    np.testing.assert_array_equal(cached.frame_idx, track.frame_idx)


def test_each_pose_model_has_its_own_cache(video, tmp_path):
    cache_dir = tmp_path / "cache"
    load_or_compute(video, cache_dir, "movenet_thunder", Factory())

    other = Factory(offset=0.5)
    track, hit = load_or_compute(video, cache_dir, "mediapipe_full", other)

    assert hit is False
    assert track.keypoints[0, 0, 0] == pytest.approx(0.5)
    assert sorted(p.name for p in cache_dir.iterdir()) == ["mediapipe_full", "movenet_thunder"]


def test_changed_video_content_is_recomputed(video, tmp_path):
    cache_dir = tmp_path / "cache"
    load_or_compute(video, cache_dir, "stub", Factory())
    make_synthetic_video(video, seconds=0.5, fps=10)  # 同一個檔名、內容不同

    track, hit = load_or_compute(video, cache_dir, "stub", Factory())

    assert hit is False
    assert len(track.frame_idx) == 5


def test_different_max_fps_is_a_different_cache_entry(video, tmp_path):
    cache_dir = tmp_path / "cache"
    load_or_compute(video, cache_dir, "stub", Factory())

    track, hit = load_or_compute(video, cache_dir, "stub", Factory(), max_fps=5)

    assert hit is False
    assert track.frame_idx.tolist() == [0, 2, 4, 6, 8]


def test_corrupt_cache_file_is_recomputed_not_fatal(video, tmp_path):
    cache_dir = tmp_path / "cache"
    load_or_compute(video, cache_dir, "stub", Factory())
    (cache_file,) = (cache_dir / "stub").iterdir()
    cache_file.write_bytes(b"not an npz")

    track, hit = load_or_compute(video, cache_dir, "stub", Factory())

    assert hit is False
    assert len(track.frame_idx) == 10
    _, hit = load_or_compute(video, cache_dir, "stub", Factory())
    assert hit is True


def test_unreadable_video_raises_gcerror(tmp_path):
    bad = tmp_path / "subject_1_squat_good_side.mp4"
    bad.write_bytes(b"not a video")

    with pytest.raises(GCError):
        load_or_compute(bad, tmp_path / "cache", "stub", Factory())
