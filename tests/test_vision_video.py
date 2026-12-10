"""AC-09 影片讀取：時間戳、降採樣、開不了就一行錯。"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from groundedcoach.errors import GCError
from groundedcoach.vision.video import iter_frames, probe


@pytest.fixture
def synth_mp4(tmp_path):
    """2 秒 30 fps 160×120；每幀左上角像素 R 通道＝幀號×4（看 BGR→RGB 用）。"""
    path = tmp_path / "synth.mp4"
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (160, 120))
    assert vw.isOpened()
    for i in range(60):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        frame[:, :, 2] = 200  # BGR 的 R
        frame[:, :, 0] = 20
        cv2.putText(frame, str(i), (40, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 2)
        vw.write(frame)
    vw.release()
    return path


def test_probe(synth_mp4):
    info = probe(synth_mp4)
    assert info.fps == pytest.approx(30.0, abs=0.01)
    assert abs(info.n_frames - 60) <= 1
    assert info.duration_sec == pytest.approx(2.0, abs=1 / 30 + 1e-6)
    assert (info.width, info.height) == (160, 120)


def test_iter_all_frames_rgb(synth_mp4):
    frames = list(iter_frames(synth_mp4))
    assert abs(len(frames) - 60) <= 1
    idx, t, rgb = frames[0]
    assert (idx, t) == (0, 0.0)
    assert rgb.shape == (120, 160, 3)
    assert rgb[5, 5, 0] > 150 and rgb[5, 5, 2] < 60  # RGB：R 大、B 小
    _, _, bgr = next(iter_frames(synth_mp4, bgr=True))
    assert bgr[5, 5, 2] > 150 and bgr[5, 5, 0] < 60


def test_iter_max_fps_skips_frames(synth_mp4):
    frames = list(iter_frames(synth_mp4, max_fps=10))
    assert abs(len(frames) - 20) <= 1
    ts = [t for _, t, _ in frames]
    assert all(b > a for a, b in zip(ts, ts[1:], strict=False))
    assert ts[1] == pytest.approx(0.1, abs=1e-6)
    assert [i for i, _, _ in frames[:3]] == [0, 3, 6]


def test_max_fps_above_source_keeps_all(synth_mp4):
    assert abs(len(list(iter_frames(synth_mp4, max_fps=60))) - 60) <= 1


def test_missing_path_one_line_error(tmp_path):
    p = tmp_path / "missing.mp4"
    with pytest.raises(GCError, match="cannot open video") as ei:
        probe(p)
    assert str(p) in str(ei.value) and "\n" not in str(ei.value)
    with pytest.raises(GCError, match=str(p)):
        next(iter_frames(p))


def test_garbage_file_one_line_error(tmp_path):
    p = tmp_path / "bad.mp4"
    p.write_bytes(b"not a video")
    with pytest.raises(GCError, match="cannot open video"):
        probe(p)
