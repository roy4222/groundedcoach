"""經真的 HTTP 上傳：各種手機影片都轉得成功（驗收 1、3、5、6），工作進度看得到 ingest 這一站（驗收 8）。"""

from __future__ import annotations

import importlib
import json

import httpx
import pytest

from groundedcoach.ingest import probe
from tests.api.conftest import contract_errors, needs_zod, zod_errors
from tests.ingest.conftest import UPLOAD_USER, finish, needs_ffmpeg, pose_saw

normalize_mod = importlib.import_module("groundedcoach.ingest.normalize")


def _ingest_stage(final: dict) -> dict:
    return next(s for s in final["stages"] if s["id"] == "ingest")


@needs_ffmpeg
def test_iphone_like_upload_done_and_ingest_visible(api, clips):
    final, events = finish(api, clips.iphone_like)
    assert final["state"] == "done", final
    assert contract_errors("job_status", final) == []
    # 驗收 8：ingest 這一站的狀態、毫秒、進度
    st = _ingest_stage(final)
    assert st["state"] == "done" and isinstance(st["ms"], int) and st["started_at"]
    assert st["progress"] == {"current": 100, "total": 100}
    assert [s["id"] for s in final["stages"]][:3] == ["upload", "ingest", "pose"]
    ingest_events = [e for e in events if e["step_id"] == "ingest"]
    assert {e["phase"] for e in ingest_events} == {"start", "progress", "end"}
    # 驗收 6：上傳資料夾裡只剩正規化後的檔；骨架站拿到的就是它
    up = api.runs / "uploads" / final["job_id"]
    assert sorted(p.name for p in up.iterdir()) == ["normalized.mp4"]
    saw = pose_saw(api.runs)
    assert saw == [
        {"job_id": final["job_id"], "video_ref": f"uploads/{final['job_id']}/normalized.mp4",
         "frames": 30}
    ]  # fmt: skip
    out = probe(up / "normalized.mp4")
    assert (out.codec, out.pix_fmt, out.width, out.height) == ("h264", "yuv420p", 720, 1280)
    assert out.rotation == 0 and not out.has_audio
    # 報告經 D1e 的 ReportStore 存給送出工作的使用者（upload 送 user_id=demo），API 讀得回來
    sid = final["session_id"]
    saved = json.loads((api.data / "users" / UPLOAD_USER / "reports" / f"{sid}.json").read_text())
    assert (saved["user_id"], saved["session_id"]) == (UPLOAD_USER, sid)
    r = httpx.get(f"{api.url}/api/sessions/{sid}/report", timeout=5)
    assert r.status_code == 200 and r.json()["user_id"] == UPLOAD_USER


@needs_ffmpeg
@pytest.mark.parametrize("clip", ["h264_1080p_rotated", "webm_vp9", "av1"])
def test_other_formats_upload_done(api, clips, clip):
    """驗收 3：每支不是轉成功，就是回明確的 unsupported_codec；不能卡住或回 500。這台都轉得成功。"""
    final, _ = finish(api, getattr(clips, clip))
    assert final["state"] == "done", final
    assert _ingest_stage(final)["state"] == "done"
    assert pose_saw(api.runs)[0]["frames"] == 30


@needs_ffmpeg
def test_no_decoder_upload_fails_with_unsupported_codec(api, clips, monkeypatch):
    monkeypatch.setattr(
        normalize_mod, "decodable_codecs", lambda ffmpeg="ffmpeg": frozenset({"h264"})
    )
    final, _ = finish(api, clips.webm_vp9)
    assert final["state"] == "failed" and final["error"]["code"] == "unsupported_codec"
    assert pose_saw(api.runs) == []


@needs_ffmpeg
def test_passthrough_upload_logs(api, clips, capfd):
    """驗收 5：H.264 720p 沒旋轉 → log 有 `ingest: passthrough`。"""
    final, _ = finish(api, clips.h264_720p)
    assert final["state"] == "done"
    assert "ingest: passthrough" in capfd.readouterr().err


@needs_ffmpeg
@needs_zod
def test_done_job_with_ingest_passes_zod_contract(api, clips, tmp_path):
    final, events = finish(api, clips.iphone_like)
    assert final["state"] == "done"
    assert zod_errors("job_status", final, tmp_path / "zod") == []
    assert zod_errors("ProgressEventList", events, tmp_path / "zod") == []
