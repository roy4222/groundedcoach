"""Offline tests for live_load.py (fake pose backend, synthetic clip; no model, no Pi).

uv run pytest experiments/X4c_pi_pose/e2e/test_live_load.py -q
"""

from __future__ import annotations

import csv
import importlib.util
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

_PATH = Path(__file__).with_name("live_load.py")
_spec = importlib.util.spec_from_file_location("live_load", _PATH)
ll = importlib.util.module_from_spec(_spec)
sys.modules["live_load"] = ll
_spec.loader.exec_module(ll)


def test_slot_keeps_only_the_newest_frame():
    slot = ll.LatestSlot()
    for k in range(3):
        slot.put(ll.Item(k, k / 15, None, 0.0))
    got = slot.take()
    assert got.k == 2 and slot.offered == 3 and slot.dropped == 2
    slot.close()
    assert slot.take() is None


def fake_frames(n: int, fps: float = 15.0):
    def frames(_video, _max_fps):
        for i in range(n):
            yield i, i / fps, object()

    return frames


def test_producer_paces_on_the_clip_clock_and_loops():
    slot, stop, stats = ll.LatestSlot(), threading.Event(), {}
    got: list = []
    t = threading.Thread(target=ll.produce, args=(Path("x"), 15.0, 1.0, slot, stop, stats),
                         kwargs={"frames": fake_frames(5)})  # fmt: skip
    t0 = time.perf_counter()
    t.start()
    while (item := slot.take()) is not None:
        got.append(item)
    t.join(5)
    elapsed = time.perf_counter() - t0
    # 1 s of stream at 15 fps = 15 frames; the 5-frame clip loops 3 times
    assert slot.offered == 15 and [i.k for i in got] == sorted(i.k for i in got)
    ts = [i.t_sec for i in got]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)  # strictly increasing across loops
    assert 0.85 <= elapsed <= 2.0  # paced, not as fast as possible
    assert "error" not in stats and stats["producer_max_lag_ms"] >= 0


def test_slow_consumer_drops_frames():
    slot, stop, stats = ll.LatestSlot(), threading.Event(), {}
    t = threading.Thread(target=ll.produce, args=(Path("x"), 30.0, 1.0, slot, stop, stats),
                         kwargs={"frames": fake_frames(30, 30.0)})  # fmt: skip
    t.start()
    processed = 0
    while slot.take() is not None:
        processed += 1
        time.sleep(0.1)  # 10 fps consumer vs 30 fps feed
    t.join(5)
    assert slot.offered == 30 and processed <= 14
    assert slot.dropped >= 30 - processed - 1


@dataclass
class Row:
    counted: bool
    t_start: float
    t_end: float


def test_frames_per_rep_counts_processed_frames_inside_counted_reps():
    times = [i / 10 for i in range(50)]  # 10 fps for 5 s
    rows = [Row(True, 0.0, 1.0), Row(False, 1.0, 2.0), Row(True, 2.0, 2.45)]
    assert ll.frames_per_rep(times, rows) == [11, 5]


@pytest.mark.slow
def test_end_to_end_with_fake_backend(tmp_path: Path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from tests.test_pipeline import make_synthetic_video

    video = make_synthetic_video(tmp_path / "secret_clip_name.mp4", seconds=2.0)
    for k in ("GC_POSE_BACKEND", "GC_MEDIAPIPE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GC_POSE_MODEL", "fake")
    monkeypatch.setenv("GC_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    out = tmp_path / "live.csv"
    args = ["--video", str(video), "--label", "clip_a", "--fps", "15", "--seconds", "3",
            "--out", str(out)]  # fmt: skip
    assert ll.main(args) == 0
    (row,) = list(csv.DictReader(out.open()))
    assert list(row) == ll.LIVE_FIELDS
    assert row["video"] == "clip_a" and row["backend"] == "fake" and row["status"] == "ok"
    assert int(row["offered"]) == 45 and int(row["processed"]) + int(row["dropped"]) == 45
    assert float(row["processed_fps"]) > 10
    assert "secret_clip_name" not in out.read_text()
    if not os.path.exists("/proc/self/stat"):
        assert row["proc_cpu_pct"] == row["sys_idle_pct"] == row["cores"] == "TBD"


def test_failure_mid_run_still_writes_an_error_row(tmp_path: Path, monkeypatch):
    """推到一半出錯：照樣寫一列 status=error（原因在列裡），結束碼 1，不是 traceback。"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from groundedcoach.analysis import frame_processor as fp
    from tests.test_pipeline import make_synthetic_video

    video = make_synthetic_video(tmp_path / "clip.mp4", seconds=1.0)
    for k in ("GC_POSE_BACKEND", "GC_MEDIAPIPE_MODEL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GC_POSE_MODEL", "fake")
    monkeypatch.setenv("GC_ENV_FILE", "/nonexistent")
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))

    def boom(self, *a, **k):
        raise ValueError("timestamp went backwards, frame 3")

    monkeypatch.setattr(fp.FrameProcessor, "push", boom)
    out = tmp_path / "live.csv"
    args = ["--video", str(video), "--label", "clip_a", "--fps", "15", "--seconds", "1",
            "--out", str(out)]  # fmt: skip
    assert ll.main(args) == 1
    (row,) = list(csv.DictReader(out.open()))
    assert row["status"] == "error: consumer: ValueError: timestamp went backwards; frame 3"
    assert row["reps_counted"] == "TBD" and row["processed"] == "0"


_SPATH = Path(__file__).with_name("summarize.py")
_sspec = importlib.util.spec_from_file_location("x4c_summarize", _SPATH)
sm = importlib.util.module_from_spec(_sspec)
_sspec.loader.exec_module(sm)


def _live(**kw) -> dict:
    row = {"drop_pct": "0.0", "processed_fps": "14.98", "feed_fps": "15.0", "status": "ok",
           "min_frames_per_rep": "40"}  # fmt: skip
    row.update(kw)
    return row


def test_live_rule_matches_result_page():
    assert sm.holds(_live()) == (True, "ok")
    assert sm.holds(_live(drop_pct="1.0"))[0] is True  # ≤ 1 % still holds
    assert sm.holds(_live(drop_pct="1.2"))[0] is False
    assert sm.holds(_live(processed_fps="14.6"))[0] is False  # < 0.98 × 15 = 14.7
    assert sm.holds(_live(min_frames_per_rep="14"))[0] is False  # ROY-627 floor
    assert sm.holds(_live(min_frames_per_rep="TBD"))[0] is True  # no counted rep: floor n/a
    assert sm.holds(_live(status="error: x"))[0] is None


def test_rule_checks_say_tbd_when_a_video_row_is_missing(capsys):
    live = [dict(_live(), video="a", spec="mediapipe:full", cores="2")]
    up = [{"video": "a", "spec": "mediapipe:full", "cores_req": "4", "e2e_fps": "30"}]
    sm.print_rules(up, live, {"a": {}, "b": {}})
    out = capsys.readouterr().out
    assert "TBD (no row: b)" in out
    assert "| yes |" not in out and "| MediaPipe full | 2 | yes |" not in out


@pytest.mark.slow
def test_feed_rate_above_clip_fps_is_refused(tmp_path: Path, monkeypatch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from tests.test_pipeline import make_synthetic_video

    video = make_synthetic_video(tmp_path / "v.mp4", seconds=1.0, fps=10)
    monkeypatch.setenv("GC_POSE_MODEL", "fake")
    monkeypatch.setenv("GC_ENV_FILE", "/nonexistent")
    assert ll.main(["--video", str(video), "--label", "a", "--fps", "15", "--seconds", "1"]) == 2
