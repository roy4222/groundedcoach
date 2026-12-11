"""scripts/live_replay.py（ROY-630 X6b）的計算：來回時間跨過 2**32、分位數和診斷頁同一個算法、CPU、結果表。"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import numpy as np
import pytest

from groundedcoach.stream.probe.clock import MODULUS, decode_clock

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("live_replay", ROOT / "scripts/live_replay.py")
assert spec is not None and spec.loader is not None
live_replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live_replay)


def test_round_trip_survives_the_32_bit_wrap():
    assert live_replay.rtt_ms(MODULUS - 10, 30) == 40
    assert live_replay.rtt_ms(1000, 1080) == 80


def test_percentile_is_nearest_rank_like_the_page():
    xs = list(range(1, 101))
    assert live_replay.percentile(xs, 50) == 51
    assert live_replay.percentile(xs, 95) == 96
    assert live_replay.percentile([7], 95) == 7
    assert live_replay.percentile([], 50) is None
    page = (ROOT / "src/groundedcoach/stream/probe/static/probe.html").read_text(encoding="utf-8")
    assert "Math.min(s.length - 1, Math.floor(p / 100 * s.length))" in page
    assert live_replay.summarize([])["p50"] is None


def _echo(rec, t_encoded, cpu_s, t_done, at):
    rec.on_event(
        json.dumps(
            {
                "type": "probe_echo",
                "t_encoded": t_encoded,
                "t_recv": t_done - 0.002,
                "t_done": t_done,
                "cpu_s": cpu_s,
                "width": 640,
                "height": 480,
            }
        )
    )
    if t_encoded is not None:
        rec.echoes[-1]["at"] = at


def test_recorder_counts_unreadable_cpu_and_per_minute_p95():
    rec = live_replay.Recorder(120)
    rec.start = 0.0
    _echo(rec, 5, 10.0, 100.0, at=1.0)
    _echo(rec, None, 10.1, 100.5, at=2.0)
    _echo(rec, 6, 10.5, 102.0, at=70.0)
    rec.on_event('{"type": "closed", "reason": "idle"}')
    rec.on_event('{"type": "error", "code": "bad_frame", "message": "x"}')
    rec.on_event("not json")
    assert rec.unreadable == 1 and len(rec.echoes) == 2
    assert rec.cpu_pct() == 25.0  # 0.5 CPU 秒 / 2 秒
    assert len(rec.per_minute_p95()) == 2
    assert rec.closed == "idle" and rec.errors == ["bad_frame: x"]
    assert rec.events == {"probe_echo": 3, "closed": 1, "error": 1}


def test_synthetic_and_video_frames_carry_a_readable_clock(tmp_path):
    src = live_replay.FrameSource(1280, 720)
    for i in range(5):
        assert decode_clock(src.frame(i)) is not None
    cv2 = pytest.importorskip("cv2")
    video = tmp_path / "v.avi"
    out = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 15, (320, 240))
    for i in range(3):
        out.write(np.full((240, 320, 3), i * 40, np.uint8))
    out.release()
    vsrc = live_replay.FrameSource(640, 480, video)
    frames = [vsrc.frame(i) for i in range(5)]  # 3 幀的影片循環播放
    assert all(f.shape == (480, 640, 3) and decode_clock(f) is not None for f in frames)


def test_table_mode_prints_tbd_for_missing_numbers(tmp_path, capsys):
    good = {
        "transport": "webrtc",
        "codec": "h264",
        "width": 640,
        "height": 480,
        "fps_target": 15,
        "sent_fps": 15.0,
        "received_fps": 14.9,
        "latency_ms": {"p50": 80, "p95": 140},
        "frames_dropped": 0,
        "frames_lost": 1,
        "backend_cpu_pct": 55.2,
        "unreadable": 0,
    }
    (tmp_path / "pose_webrtc-h264_640x480_15.json").write_text(json.dumps(good))
    (tmp_path / "pose_ws_640x480_15.json").write_text(json.dumps({"transport": "ws"}))
    files = sorted(map(str, tmp_path.glob("*.json")))
    missing = str(tmp_path / "pose_ws_1280x720_30.json")  # 這一格失敗、沒寫出 JSON
    assert live_replay.main(["--table", *files, missing]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("| run | transport |")
    assert lines[2] == (
        "| pose_webrtc-h264_640x480_15 | webrtc | h264 | 640x480 | 15 | 15.0 | 14.9 | 80 | 140 "
        "| 0 | 1 | 55.2 | 0 |"
    )
    assert re.fullmatch(r"\| pose_ws_640x480_15 \| ws \|( TBD \|)+", lines[3])
    assert re.fullmatch(r"\| pose_ws_1280x720_30 \|( TBD \|)+", lines[4])


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--url", "http://x", "--fps", "0"],
        ["--url", "http://x", "--width", "64"],  # 時間碼最少要 100 像素寬
        ["--url", "http://x", "--seconds", "0"],
        ["--url", "http://x", "--clock", "--video", "a.mp4"],
        ["--url", "http://x", "--transport", "sctp"],
    ],
)
def test_bad_arguments_exit_2(argv):
    with pytest.raises(SystemExit) as e:
        live_replay.main(argv)
    assert e.value.code == 2


def test_unreachable_backend_exits_1(capsys):
    assert live_replay.main(["--url", "http://127.0.0.1:9", "--seconds", "1"]) == 1
    assert "live_replay:" in capsys.readouterr().err
