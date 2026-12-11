"""probe：讀出編碼、寬高、fps、秒數、旋轉角、位元深度、有沒有聲音；讀不出影片軌就是 not_a_video。"""

from __future__ import annotations

import re

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.ingest import IngestError, probe
from groundedcoach.ingest.probe import INGEST_ERROR_CODES, facts_from_ffprobe
from tests.ingest.conftest import needs_ffmpeg

ERRORS_TS = REPO_ROOT / "contracts" / "src" / "errors.ts"


def contract_error_codes() -> set[str]:
    """C1c 錯誤代碼表（contracts/src/errors.ts 的 ERROR_CODES 鍵）。"""
    text = ERRORS_TS.read_text(encoding="utf-8")
    block = re.search(r"export const ERROR_CODES = \{(.*?)\n\} as const", text, re.S)
    assert block, f"{ERRORS_TS} 裡找不到 ERROR_CODES"
    return set(re.findall(r"^\s+([a-z_]+): \{", block.group(1), re.M))


def test_ingest_error_codes_are_in_contract():
    """這一站丟得出的代碼都要在 C1c 的表裡（前端照表顯示訊息、api:check 照表認代碼）。"""
    codes = contract_error_codes()
    assert {"not_a_video", "internal"} <= codes  # 解析本身沒壞
    assert set(INGEST_ERROR_CODES) <= codes, set(INGEST_ERROR_CODES) - codes


def test_unknown_ingest_error_code_cannot_be_raised():
    with pytest.raises(ValueError, match="missing_video"):
        IngestError("missing_video", "x")


# ---- 純解析（不用 ffmpeg）----


def _info(video: dict, fmt: dict | None = None, extra: list | None = None) -> dict:
    stream = {"index": 0, "codec_type": "video", "codec_name": "h264", "width": 1280,
              "height": 720, "pix_fmt": "yuv420p", "avg_frame_rate": "30/1", **video}  # fmt: skip
    return {"streams": [stream, *(extra or [])], "format": {"format_name": "mov", **(fmt or {})}}


@pytest.mark.parametrize(
    ("video", "want"),
    [
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]}, 90),
        ({"side_data_list": [{"rotation": 90}]}, 270),
        ({"side_data_list": [{"rotation": 180}]}, 180),
        ({"tags": {"rotate": "90"}}, 90),  # 舊版 ffprobe（Pi 上可能是 5.x）
        ({}, 0),
    ],
    ids=["iphone-portrait", "ccw", "upside-down", "legacy-tag", "none"],
)
def test_rotation_is_clockwise_degrees(video, want):
    assert facts_from_ffprobe(_info(video)).rotation == want


@pytest.mark.parametrize(
    ("video", "want"),
    [
        ({"pix_fmt": "yuv420p10le"}, 10),
        ({"pix_fmt": "p010le"}, 10),
        ({"pix_fmt": "yuv420p"}, 8),
        ({"pix_fmt": "yuv420p", "bits_per_raw_sample": "10"}, 10),
    ],
)
def test_bit_depth(video, want):
    assert facts_from_ffprobe(_info(video)).bit_depth == want


def test_duration_prefers_video_stream_then_format_then_none():
    assert (
        facts_from_ffprobe(_info({"duration": "12.5"}, {"duration": "13.0"})).duration_sec == 12.5
    )
    assert facts_from_ffprobe(_info({}, {"duration": "13.0"})).duration_sec == 13.0
    assert facts_from_ffprobe(_info({}, {"duration": "13.0"})).duration_from_container
    assert not facts_from_ffprobe(_info({"duration": "12.5"}, {})).duration_from_container
    assert facts_from_ffprobe(_info({"duration": "N/A"}, {"duration": "N/A"})).duration_sec is None


def test_matroska_duration_tag_beats_container_duration():
    """mkv／webm 的影片軌秒數在標籤 DURATION；容器秒數含較長的聲音軌，不能拿來比。"""
    info = _info({"tags": {"DURATION": "00:00:04.000000000"}}, {"duration": "4.808"})
    assert facts_from_ffprobe(info).duration_sec == 4.0
    info = _info({"tags": {"DURATION": "01:02:03.5"}})
    assert facts_from_ffprobe(info).duration_sec == 3723.5


def test_cover_art_is_not_a_video():
    """音樂檔的封面圖也是一條 video 軌（attached_pic），不能當成影片。"""
    info = _info({"disposition": {"attached_pic": 1}, "codec_name": "mjpeg"})
    with pytest.raises(IngestError) as e:
        facts_from_ffprobe(info)
    assert e.value.code == "not_a_video"


def test_audio_flag_and_display_size():
    info = _info({"side_data_list": [{"rotation": -90}]}, extra=[{"codec_type": "audio"}])
    facts = facts_from_ffprobe(info)
    assert facts.has_audio is True
    assert facts.display_size == (720, 1280)
    assert facts.fps == 30.0


# ---- 真的跑 ffprobe ----


@needs_ffmpeg
def test_probe_iphone_like(clips):
    f = probe(clips.iphone_like)
    assert (f.codec, f.width, f.height, f.rotation, f.bit_depth) == ("hevc", 1920, 1080, 90, 10)
    assert f.has_audio is True
    assert f.display_size == (1080, 1920)
    assert f.duration_sec == pytest.approx(2.0, abs=0.1)
    assert f.fps == pytest.approx(15.0)


@needs_ffmpeg
def test_probe_browser_webm_has_no_duration(clips):
    f = probe(clips.webm_vp9)
    assert f.codec == "vp9" and f.duration_sec is None


@needs_ffmpeg
@pytest.mark.parametrize(
    "clip", ["text_as_mp4", "audio_only", "image_as_mp4", "playlist_as_mp4", "truncated_tail_index"]
)
def test_not_a_video(clips, clip):
    with pytest.raises(IngestError) as e:
        probe(getattr(clips, clip))
    assert e.value.code == "not_a_video"
    assert "/" not in e.value.message  # 訊息會進事件，不放路徑


@needs_ffmpeg
def test_truncated_with_index_up_front_still_probes_full_length(clips):
    """票面已知的坑：索引在檔頭的截斷檔，ffprobe 照樣回完整長度、結束碼 0（要靠轉檔抓）。"""
    f = probe(clips.truncated)
    assert f.duration_sec == pytest.approx(4.0, abs=0.1)
