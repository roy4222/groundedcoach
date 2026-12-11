"""normalize：各種手機影片轉成 h264／yuv420p／轉正／不超過 720p／沒聲音沒中繼資料；壞的回明確代碼。"""

from __future__ import annotations

import asyncio
import importlib
import os
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from groundedcoach.ingest import IngestError, VideoFacts, normalize, normalize_async, probe
from groundedcoach.ingest.normalize import (
    _check_output,
    _ffmpeg_failure,
    target_size,
    transcode_reasons,
)
from tests.ingest.conftest import (
    LOCATION,
    ffprobe_text,
    first_frame,
    needs_ffmpeg,
    slow_ffmpeg,
    ssim,
)

# 套件把函式 normalize 匯出到 groundedcoach.ingest.normalize 這個名字上，模組本身要從 sys.modules 拿
normalize_mod = importlib.import_module("groundedcoach.ingest.normalize")


def _facts(**kw) -> VideoFacts:
    base = dict(codec="h264", width=1280, height=720, fps=30.0, duration_sec=10.0, rotation=0,
                bit_depth=8, pix_fmt="yuv420p", has_audio=False, format_name="mov",
                stream_index=0)  # fmt: skip
    return VideoFacts(**{**base, **kw})


# ---- 判斷（不用 ffmpeg）----


@pytest.mark.parametrize(
    ("kw", "want"),
    [
        ({}, ()),  # 1280×720 h264 8-bit 沒旋轉 → 快速路徑
        ({"width": 720, "height": 1280}, ()),  # 直的 720p 也是
        (
            {"codec": "hevc", "pix_fmt": "yuv420p10le", "bit_depth": 10},
            ("codec hevc", "pix_fmt yuv420p10le"),
        ),
        ({"rotation": 90}, ("rotation 90",)),
        ({"width": 1920, "height": 1080}, ("size 1920x1080",)),
        ({"pix_fmt": "yuv422p"}, ("pix_fmt yuv422p",)),
    ],
    ids=["720p-h264", "portrait-720p", "hevc-10bit", "rotated", "1080p", "422"],
)
def test_transcode_reasons(kw, want):
    assert transcode_reasons(_facts(**kw), 720) == want


@pytest.mark.parametrize(
    ("kw", "want"),
    [
        ({"width": 1920, "height": 1080}, (1280, 720)),
        ({"width": 1920, "height": 1080, "rotation": 90}, (720, 1280)),  # iPhone 直拍
        ({"width": 1280, "height": 720}, (1280, 720)),  # 不放大
        ({"width": 640, "height": 360, "rotation": 270}, (360, 640)),
        ({"width": 3840, "height": 2160}, (1280, 720)),
        ({"width": 1081, "height": 1921}, (720, 1278)),  # 寬高一律偶數
        ({"width": 1284, "height": 2778}, (720, 1558)),  # 浮點誤差不能讓短邊掉到 718
    ],
)
def test_target_size_upright_720p_even(kw, want):
    w, h = target_size(_facts(**kw), 720)
    assert (w, h) == want and w % 2 == 0 and h % 2 == 0


def test_output_much_shorter_than_source_is_decode_failed():
    """截在封包邊界時 ffmpeg 不報錯；靠比對秒數抓（ticket 已知的坑）。"""
    with pytest.raises(IngestError) as e:
        _check_output(_facts(duration_sec=10.0), _facts(duration_sec=5.0), max_side=720,
                      max_duration_sec=60)  # fmt: skip
    assert e.value.code == "decode_failed"
    _check_output(_facts(duration_sec=10.0), _facts(duration_sec=9.8), max_side=720,
                  max_duration_sec=60)  # fmt: skip


@pytest.mark.parametrize(
    ("stderr", "code"),
    [
        ("Decoder (codec av1) not found for input stream #0:0", "unsupported_codec"),
        (
            "[av1 @ 0x1] Your platform doesn't support hardware accelerated AV1 decoding.",
            "unsupported_codec",
        ),
        ("Unknown encoder 'libx264'", "internal"),
        ("av_interleaved_write_frame(): No space left on device", "internal"),
        ("corrupt input packet in stream 0\nError while filtering: Invalid data", "decode_failed"),
        ("", "decode_failed"),
    ],
)
def test_ffmpeg_failure_codes(stderr, code):
    assert _ffmpeg_failure(183, stderr, _facts(codec="av1")).code == code


# ---- 真的轉檔 ----


def _norm(src: Path, tmp_path: Path, **kw):
    dst = tmp_path / "normalized.mp4"
    kw = {"max_side": 720, "timeout_sec": 120, "max_duration_sec": 60, **kw}
    return normalize(src, dst, **kw), dst


def _assert_normalized(dst: Path, max_side: int = 720) -> str:
    f = probe(dst)
    assert f.codec == "h264" and f.pix_fmt == "yuv420p" and f.bit_depth == 8
    assert f.rotation == 0 and not f.has_audio
    assert min(f.width, f.height) <= max_side
    text = ffprobe_text(dst)
    assert "rotation" not in text and "Display Matrix" not in text
    assert "codec_type=audio" not in text
    assert "TAG:location" not in text and "ISO6709" not in text and LOCATION not in text
    return text


@needs_ffmpeg
def test_iphone_like_becomes_upright_h264_720p(clips, tmp_path):
    """驗收 1：HEVC 10-bit、橫向儲存帶旋轉、有聲音與定位 → h264 yuv420p、轉正、沒旋轉沒聲音沒定位。"""
    progress: list[tuple[int, int]] = []
    res, dst = _norm(clips.iphone_like, tmp_path, on_progress=lambda c, t: progress.append((c, t)))
    assert res.mode == "transcode"
    assert set(res.reasons) >= {"codec hevc", "rotation 90"}
    _assert_normalized(dst)
    out = probe(dst)
    assert (out.width, out.height) == (720, 1280)
    assert out.duration_sec == pytest.approx(2.0, abs=0.15)
    # 人（畫面）是頭上腳下：和原片第一幀比 SSIM ≥ 0.9；方向給反時遠低於 0.9（確認這個比法分得出來）
    orig = first_frame(clips.iphone_upright_png, tmp_path / "orig.png", (720, 1280))
    got = first_frame(dst, tmp_path / "got.png")
    assert ssim(orig, got) >= 0.9
    flipped = tmp_path / "flipped.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(got), "-vf", "vflip,hflip",
                    str(flipped)], check=True, timeout=60)  # fmt: skip
    assert ssim(orig, flipped) < 0.9
    # 進度：整數百分比、遞增、最後一則 100/100
    assert progress and progress[-1] == (100, 100)
    assert all(isinstance(c, int) and 0 <= c <= t == 100 for c, t in progress)
    assert [c for c, _ in progress] == sorted(c for c, _ in progress)


@needs_ffmpeg
@pytest.mark.parametrize("clip", ["h264_1080p_rotated", "webm_vp9", "av1"])
def test_other_phone_formats_convert(clips, tmp_path, clip):
    """驗收 3：1080p H.264 帶旋轉、WebM（VP9）、AV1 都轉得成功。"""
    res, dst = _norm(getattr(clips, clip), tmp_path)
    assert res.mode == "transcode"
    _assert_normalized(dst)
    assert probe(dst).duration_sec == pytest.approx(2.0, abs=0.2)


@needs_ffmpeg
def test_rotated_1080p_is_upright(clips, tmp_path):
    _, dst = _norm(clips.h264_1080p_rotated, tmp_path)
    out = probe(dst)
    assert (out.width, out.height) == (720, 1280)
    orig = first_frame(clips.iphone_upright_png, tmp_path / "orig.png", (720, 1280))
    assert ssim(orig, first_frame(dst, tmp_path / "got.png")) >= 0.9


@needs_ffmpeg
def test_720p_h264_is_passthrough_without_reencoding(clips, tmp_path):
    """驗收 5：已是 H.264、720p、沒旋轉 → 不重新編碼（影片封包逐一相同），只去掉聲音與定位。"""
    src = clips.h264_720p
    assert probe(src).has_audio and LOCATION in ffprobe_text(src)
    res, dst = _norm(src, tmp_path)
    assert res.mode == "passthrough" and res.reasons == ()
    _assert_normalized(dst)

    def packets(p: Path) -> str:
        return subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(p), "-map", "0:v", "-c", "copy", "-f",
             "framemd5", "-"], capture_output=True, text=True, timeout=60, check=True,
        ).stdout.split("\n", 4)[-1]  # fmt: skip

    assert packets(src) == packets(dst)


@needs_ffmpeg
@pytest.mark.parametrize(
    ("clip", "code"),
    [
        ("text_as_mp4", "not_a_video"),
        ("too_long_61s", "video_too_long"),
        ("too_long_61s_webm", "video_too_long"),  # 檔頭沒秒數：轉到上限才知道
        ("truncated", "decode_failed"),
        ("truncated_tail_index", "not_a_video"),  # 票面已知：索引在檔尾的截斷檔 ffprobe 直接失敗
        ("playlist_as_mp4", "not_a_video"),
    ],
)
def test_rejected_inputs_have_clear_codes_and_leave_nothing(clips, tmp_path, clip, code):
    """驗收 4：退回的檔有明確代碼；不留半成品。"""
    with pytest.raises(IngestError) as e:
        _norm(getattr(clips, clip), tmp_path)
    assert e.value.code == code
    assert "/" not in e.value.message
    assert sorted(p.name for p in tmp_path.iterdir()) == []


@needs_ffmpeg
def test_mkv_with_longer_audio_is_not_short(clips, tmp_path):
    """mkv 的聲音軌比影片長 0.8 秒：不能因為容器秒數較長就判成沒解完。"""
    res, dst = _norm(clips.mkv_longer_audio, tmp_path)
    assert res.source.duration_sec == pytest.approx(4.0, abs=0.05)
    _assert_normalized(dst)


def test_decoder_lookup_failure_is_not_remembered(tmp_path, monkeypatch):
    """查解碼器清單失敗（例：Pi 忙到超時）不能記住，否則之後每份工作都失敗到重開。"""
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd, 30)
        return subprocess.CompletedProcess(cmd, 0, stdout=" DEV.L. vp9   Google VP9\n", stderr="")

    monkeypatch.setattr(normalize_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(normalize_mod, "_CODECS", {})
    with pytest.raises(IngestError) as e:
        normalize_mod.decodable_codecs("fake-ffmpeg")
    assert e.value.code == "timeout"
    assert normalize_mod.decodable_codecs("fake-ffmpeg") == frozenset({"vp9"})
    assert normalize_mod.decodable_codecs("fake-ffmpeg") == frozenset({"vp9"})
    assert len(calls) == 2  # 成功之後才記住


@needs_ffmpeg
def test_too_long_message_has_numbers(clips, tmp_path):
    with pytest.raises(IngestError) as e:
        _norm(clips.too_long_61s, tmp_path)
    assert "61.0s" in e.value.message and "60s" in e.value.message


def test_output_longer_than_limit_is_too_long():
    """檔頭寫的秒數比實際短：轉出來的片超過上限也要擋（不是只看檔頭）。"""
    with pytest.raises(IngestError) as e:
        _check_output(_facts(duration_sec=5.0), _facts(duration_sec=61.0), max_side=720,
                      max_duration_sec=60)  # fmt: skip
    assert e.value.code == "video_too_long"


@pytest.mark.parametrize(("has_audio", "code"), [(True, None), (False, "decode_failed")])
def test_container_duration_with_audio_is_not_used_for_short_output(has_audio, code):
    """影片軌沒寫秒數、拿容器的秒數時，那個數可能是聲音的長度：有聲音軌就不比「少太多」。"""
    src = _facts(duration_sec=33.0, duration_from_container=True, has_audio=has_audio)
    if code is None:
        _check_output(src, _facts(duration_sec=30.0), max_side=720, max_duration_sec=60)
        return
    with pytest.raises(IngestError) as e:
        _check_output(src, _facts(duration_sec=30.0), max_side=720, max_duration_sec=60)
    assert e.value.code == code


@needs_ffmpeg
def test_header_shorter_than_video_is_capped(clips, tmp_path, monkeypatch):
    """檔頭說 1 秒、其實 2 秒：只轉到上限再多 1 秒，轉完量到超過上限 → video_too_long。"""
    real_probe = normalize_mod.probe

    def lying_probe(path, **kw):
        f = real_probe(path, **kw)
        return f if Path(path).name.startswith(".") else replace(f, duration_sec=1.0)

    monkeypatch.setattr(normalize_mod, "probe", lying_probe)
    with pytest.raises(IngestError) as e:
        _norm(clips.h264_1080p_rotated, tmp_path, max_duration_sec=1)
    assert e.value.code == "video_too_long"
    assert not list(tmp_path.glob("*normalized*"))


@needs_ffmpeg
def test_limit_follows_max_duration(clips, tmp_path):
    res, _ = _norm(clips.too_long_61s, tmp_path, max_duration_sec=90)
    assert res.source.duration_sec == pytest.approx(61, abs=0.2)


@needs_ffmpeg
def test_no_decoder_is_unsupported_codec(clips, tmp_path, monkeypatch):
    """驗收 3 的另一條路：這台 ffmpeg 沒有 VP9 解碼器 → unsupported_codec（不卡住、不是 500）。"""
    monkeypatch.setattr(
        normalize_mod, "decodable_codecs", lambda ffmpeg="ffmpeg": frozenset({"h264"})
    )
    with pytest.raises(IngestError) as e:
        _norm(clips.webm_vp9, tmp_path)
    assert e.value.code == "unsupported_codec" and "vp9" in e.value.message


# ---- 逾時與取消：一定砍掉 ffmpeg ----


def _gone(pid: int, wait: float = 5) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@needs_ffmpeg
def test_timeout_kills_ffmpeg(clips, tmp_path):
    ffmpeg, pid_file = slow_ffmpeg(tmp_path / "bin")
    dst = tmp_path / "out" / "normalized.mp4"
    dst.parent.mkdir()
    t0 = time.monotonic()
    with pytest.raises(IngestError) as e:
        asyncio.run(normalize_async(clips.iphone_like, dst, timeout_sec=1.5, ffmpeg=str(ffmpeg)))
    assert e.value.code == "timeout"
    assert time.monotonic() - t0 < 10
    assert _gone(int(pid_file.read_text()))
    assert list(dst.parent.iterdir()) == []


@needs_ffmpeg
def test_cancel_kills_ffmpeg(clips, tmp_path):
    """流程總管判這一站逾時會取消它：ffmpeg 不能留著繼續吃 CPU。"""
    ffmpeg, pid_file = slow_ffmpeg(tmp_path / "bin")

    async def main() -> None:
        task = asyncio.create_task(
            normalize_async(clips.iphone_like, tmp_path / "n.mp4", timeout_sec=60,
                            ffmpeg=str(ffmpeg))
        )  # fmt: skip
        while not pid_file.exists():
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(main(), 30))
    assert _gone(int(pid_file.read_text()))
