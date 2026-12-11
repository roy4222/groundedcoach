"""05_ingest 站：在流程總管裡排在骨架站之前，換掉 video_ref、刪原始檔、失敗時帶錯誤代碼擋住後面的站。"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest

from groundedcoach.agents import JobContext, job_state, load_stations, run_stations
from tests.ingest.conftest import make_stations, needs_ffmpeg, pose_saw, slow_ffmpeg

JOB = "job_20261211000000_abcd1234"


@pytest.fixture
def runs(tmp_path, monkeypatch) -> Path:
    runs = tmp_path / "runs"
    monkeypatch.setenv("GC_RUNS_DIR", str(runs))
    for k in ("GC_UPLOAD_MAX_DURATION_SEC", "GC_UPLOAD_MAX_BYTES", "GC_UPLOAD_ACCEPTED_TYPES",
              "GC_INGEST_MAX_SIDE", "GC_INGEST_TIMEOUT_SEC", "GC_INGEST_KEEP_ORIGINAL"):  # fmt: skip
        monkeypatch.delenv(k, raising=False)
    return runs


def _upload(runs: Path, clip: Path) -> str:
    """照 D1e 的放法：uploads/<job_id>/source<副檔名>；回 video_ref（相對 runs）。"""
    d = runs / "uploads" / JOB
    d.mkdir(parents=True)
    shutil.copy(clip, d / f"source{clip.suffix}")
    return f"uploads/{JOB}/source{clip.suffix}"


def _run(tmp_path: Path, video_ref: str | None, **options):
    stations = make_stations(tmp_path / "stations")
    ctx = JobContext(job_id=JOB, user_id="demo", exercise="bicep_curl", video_ref=video_ref,
                     options=options)  # fmt: skip
    seen: list[dict] = []
    records = asyncio.run(
        run_stations(ctx, stations_dir=stations, mode="sequential", on_event=seen.append)
    )
    return ctx, {r.name: r for r in records}, seen


def test_default_stations_dir_has_ingest_first():
    loaded = load_stations()
    ingest = next(s for s in loaded if s.name == "ingest")
    assert ingest.stage == 5 and ingest.station.required is True
    assert loaded[0].name == "ingest"  # 排在骨架（30）與其他所有站之前


@needs_ffmpeg
def test_transcode_swaps_video_ref_and_deletes_original(clips, runs, tmp_path, capfd):
    ref = _upload(runs, clips.iphone_like)
    ctx, rec, events = _run(tmp_path, ref)
    assert job_state(rec.values()) == "done"
    assert rec["ingest"].status == "done" and rec["ingest"].ms is not None
    assert rec["ingest"].progress == {"current": 100, "total": 100}
    # 驗收 6：上傳資料夾裡只剩正規化後的檔
    assert ctx.video_ref == f"uploads/{JOB}/normalized.mp4"
    assert sorted(p.name for p in (runs / "uploads" / JOB).iterdir()) == ["normalized.mp4"]
    # 骨架站拿到的是正規化後的檔（2 秒 × 15 fps）
    assert pose_saw(runs) == [{"job_id": JOB, "video_ref": ctx.video_ref, "frames": 30}]
    assert ctx.data["ingest"]["mode"] == "transcode"
    assert "/" not in str(ctx.data["ingest"])  # 沒有路徑
    # 驗收 8：事件看得到 ingest 的開始、進度、結束（含毫秒）
    ingest_ev = [e for e in events if e["step_id"] == "ingest"]
    phases = [e["phase"] for e in ingest_ev]
    assert phases[0] == "start" and phases[-1] == "end" and "progress" in phases
    assert ingest_ev[-1]["state"] == "done" and isinstance(ingest_ev[-1]["ms"], int)
    assert "ingest: transcode" in capfd.readouterr().err


@needs_ffmpeg
def test_passthrough_logs_and_keeps_frames(clips, runs, tmp_path, capfd):
    """驗收 5：H.264 720p 沒旋轉 → log 有 `ingest: passthrough`。"""
    ref = _upload(runs, clips.h264_720p)
    ctx, rec, _ = _run(tmp_path, ref)
    assert rec["ingest"].status == "done"
    assert ctx.data["ingest"]["mode"] == "passthrough"
    assert pose_saw(runs)[0]["frames"] == 30
    assert "ingest: passthrough" in capfd.readouterr().err


@needs_ffmpeg
def test_keep_original_flag(clips, runs, tmp_path, monkeypatch):
    monkeypatch.setenv("GC_INGEST_KEEP_ORIGINAL", "1")
    _run(tmp_path, _upload(runs, clips.h264_720p))
    assert sorted(p.name for p in (runs / "uploads" / JOB).iterdir()) == [
        "normalized.mp4",
        "source.mp4",
    ]


@needs_ffmpeg
@pytest.mark.parametrize(
    ("clip", "code"),
    [
        ("text_as_mp4", "not_a_video"),
        ("too_long_61s", "video_too_long"),
        ("truncated", "decode_failed"),
    ],  # fmt: skip
)
def test_rejected_upload_stops_before_pose(clips, runs, tmp_path, clip, code):
    ref = _upload(runs, getattr(clips, clip))
    ctx, rec, events = _run(tmp_path, ref)
    assert job_state(rec.values()) == "failed"
    assert (rec["ingest"].status, rec["ingest"].error_code) == ("failed", code)
    assert (rec["pose"].status, rec["pose"].error_code) == ("skipped", "upstream_failed")
    assert pose_saw(runs) == []  # 沒進骨架分析
    assert ctx.video_ref == ref  # 沒換
    # 原始檔留著（給 D7a3 清），不留半成品
    assert sorted(p.name for p in (runs / "uploads" / JOB).iterdir()) == [Path(ref).name]
    end = next(e for e in events if e["step_id"] == "ingest" and e["phase"] == "end")
    assert end["error"]["code"] == code and "/" not in end["error"]["message"]


@needs_ffmpeg
def test_timeout_setting(clips, runs, tmp_path, monkeypatch):
    """GC_INGEST_TIMEOUT_SEC 到了 → 砍掉 ffmpeg，這一站 failed、error.code=timeout。"""
    fake, pid_file = slow_ffmpeg(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GC_INGEST_TIMEOUT_SEC", "1.5")
    _, rec, _ = _run(tmp_path, _upload(runs, clips.iphone_like))
    assert (rec["ingest"].status, rec["ingest"].error_code) == ("failed", "timeout")
    assert rec["pose"].status == "skipped" and pose_saw(runs) == []
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_missing_video(runs, tmp_path):
    """上傳檔不見或 video_ref 指到 runs 外面：後端自己出錯，代碼用 C1c 表裡的 internal。"""
    _, rec, _ = _run(tmp_path, f"uploads/{JOB}/source.mp4")
    assert (rec["ingest"].status, rec["ingest"].error_code) == ("failed", "internal")
    _, rec, _ = _run(tmp_path, "../../etc/hostname")
    assert rec["ingest"].error_code == "internal"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GC_UPLOAD_MAX_DURATION_SEC", "sixty"),
        ("GC_UPLOAD_MAX_BYTES", "100000000"),  # 上傳限制設錯：/api/limits 回 500，工作也不收
        ("GC_INGEST_MAX_SIDE", "0"),
    ],
)
def test_bad_setting_fails_the_station(runs, tmp_path, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    _, rec, _ = _run(tmp_path, f"uploads/{JOB}/source.mp4")
    assert (rec["ingest"].status, rec["ingest"].error_code) == ("failed", "internal")
    assert name in rec["ingest"].error


@needs_ffmpeg
def test_duration_limit_follows_upload_limits(clips, runs, tmp_path, monkeypatch):
    """站擋的秒數＝GET /api/limits 的 max_duration_sec（同一個變數）。"""
    monkeypatch.setenv("GC_UPLOAD_MAX_DURATION_SEC", "1")
    _, rec, _ = _run(tmp_path, _upload(runs, clips.h264_720p))
    assert (rec["ingest"].status, rec["ingest"].error_code) == ("failed", "video_too_long")


def test_skipped_when_starting_from_session(runs, tmp_path):
    _, rec, _ = _run(tmp_path, None, start_from_session="s_x")
    assert rec["ingest"].status == "skipped"
