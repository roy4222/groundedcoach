"""Offline tests for bench_infer.py's pure helpers (no model, no video, no Pi).

uv run pytest experiments/X4c_pi_pose/infer/test_bench_infer.py -q
"""

from __future__ import annotations

import importlib.util
import math
import platform
import socket
import sys
from pathlib import Path

import numpy as np
import pytest

_PATH = Path(__file__).with_name("bench_infer.py")
_spec = importlib.util.spec_from_file_location("bench_infer", _PATH)
bi = importlib.util.module_from_spec(_spec)
sys.modules["bench_infer"] = bi
_spec.loader.exec_module(bi)

MP_ARMS = bi.ARMS["mediapipe"]


def arm_pose(angle_deg: float, vis: float = 0.9) -> np.ndarray:
    """33 MediaPipe points; left arm bent at the elbow by angle_deg, right arm invisible."""
    pts = np.zeros((33, 3))
    sh, el, wr = MP_ARMS[0]
    pts[sh] = (0.0, 0.0, vis)
    pts[el] = (0.0, 100.0, vis)
    a = math.radians(angle_deg)  # angle between elbow->shoulder (0,-1) and elbow->wrist
    pts[wr] = (100.0 * math.sin(a), 100.0 - 100.0 * math.cos(a), vis)
    return pts


def feed(counter, angles, vis: float = 0.9) -> None:
    for i, ang in enumerate(angles):
        counter.push(arm_pose(ang, vis), i / 30.0)


def test_elbow_angle_matches_construction():
    for ang in (30.0, 90.0, 160.0):
        p = arm_pose(ang)
        sh, el, wr = MP_ARMS[0]
        assert bi.elbow_angle(p[sh, :2], p[el, :2], p[wr, :2]) == pytest.approx(ang, abs=1e-6)


def test_counter_counts_bottom_to_top_cycles():
    c = bi.CurlCounter(MP_ARMS)
    feed(c, [160] * 5 + [40] * 5 + [160] * 5 + [40] * 5 + [160] * 5)
    assert c.reps == 2
    assert len(c.rep_t) == 2


def test_counter_needs_three_consecutive_frames():
    c = bi.CurlCounter(MP_ARMS)
    feed(c, [160] * 5 + [40, 40] + [100] + [40, 40] + [160] * 5)  # top never held 3 frames
    assert c.reps == 0


def test_counter_ignores_low_visibility():
    c = bi.CurlCounter(MP_ARMS)
    feed(c, [160] * 5 + [40] * 5 + [160] * 5, vis=0.2)
    assert c.reps == 0


def test_parse_videos_and_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    env = tmp_path / "bench.env"
    env.write_text(
        '# comment\nGC_BENCH_LABEL=fixed_clip\nGC_BENCH_VIDEOS="a=$HOME/x.mp4,b=~/y.mp4"\n',
        encoding="utf-8",
    )
    got = bi.read_env_file(env)
    assert got["GC_BENCH_LABEL"] == "fixed_clip"
    assert bi.parse_videos(got["GC_BENCH_VIDEOS"]) == {
        "a": f"{tmp_path}/x.mp4",
        "b": f"{tmp_path}/y.mp4",
    }
    assert bi.read_env_file(tmp_path / "missing.env") == {}


def test_scrub_hides_video_model_and_home_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    video = tmp_path / "private" / "clip.mp4"
    models = tmp_path / "gc-final" / "models"
    msg = f"failed {video} and {models}/pose_landmarker_heavy.task under {tmp_path}/x"
    out = bi.scrub(msg, video, "fixed_clip", models)
    assert str(tmp_path) not in out
    assert "<fixed_clip>" in out
    assert "<models>/pose_landmarker_heavy.task" in out


def test_status_exit_codes():
    assert bi.rc_for_status("ok") == 0
    assert bi.rc_for_status("error") == 3
    assert bi.rc_for_status("short") == 4  # run_all.sh must not print OK on a short row


def test_csv_rows_use_lf(tmp_path):
    out = tmp_path / "t.csv"
    row = dict.fromkeys(bi.FIELDS, "x")
    bi.write_row(out, row)
    bi.write_row(out, row)
    data = out.read_bytes()
    assert b"\r" not in data
    assert data.count(b"\n") == 3  # header + 2 rows


def test_host_label_never_uses_the_real_hostname(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "secret-host.local")
    monkeypatch.setattr(platform, "node", lambda: "secret-host.local")
    monkeypatch.delenv("GC_BENCH_HOST", raising=False)
    assert "secret-host" not in bi.host_label()
    monkeypatch.setenv("GC_BENCH_HOST", "pi5")
    assert bi.host_label() == "pi5"
