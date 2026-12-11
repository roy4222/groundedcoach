"""真影片＋真姿勢模型（slow；檔案或模型不在就 skip，skip 不算通過）。

- 驗收 5：期中的 CC BY 彎舉片（1280×720 H.264、沒旋轉）走快速路徑，影片封包不變。
- 驗收 2：同一支片做成「像 iPhone 直拍」（橫向儲存＋旋轉資訊＋HEVC 10-bit＋聲音＋定位），
  正規化後再分析，次數和原片直接分析相同（同一個姿勢後端）。
固定測試片（fixed_clip）的路徑不能進 repo，這裡用 repo 已經在用的 CC BY 彎舉片；
fixed_clip 的那次由主腦在 Mac mini 依票面指令跑。
"""

from __future__ import annotations

import dataclasses

import pytest

from groundedcoach.ingest import normalize, probe
from groundedcoach.pipeline import analyze_video
from tests.ingest.conftest import LOCATION, ff, need_encoder, needs_ffmpeg, set_rotation
from tests.test_pipeline import KIMMERLE, _real_video_skip_reason

pytestmark = [pytest.mark.slow, needs_ffmpeg]


@pytest.fixture
def curl_clip(video_path):
    return video_path(KIMMERLE)


@pytest.fixture
def real_settings(settings, tmp_path):
    s = dataclasses.replace(settings, runs_dir=tmp_path / "runs")
    reason = _real_video_skip_reason(s)
    if reason:
        pytest.skip(reason)
    return s


def test_ccby_curl_is_passthrough(curl_clip, tmp_path):
    res = normalize(curl_clip, tmp_path / "normalized.mp4", max_duration_sec=600)
    assert res.mode == "passthrough", res.reasons
    assert (res.output.width, res.output.height) == (res.source.width, res.source.height)


def test_iphone_like_counts_match_original(curl_clip, real_settings, tmp_path):
    need_encoder("libx265")
    base = tmp_path / "base.mov"
    ff("-i", str(curl_clip), "-an", "-vf", "transpose=2", "-c:v", "libx265",
       "-x265-params", "log-level=error", "-preset", "fast", "-pix_fmt", "yuv420p10le",
       "-tag:v", "hvc1", str(base), timeout=1800)  # fmt: skip
    rotated = set_rotation(base, tmp_path / "rot.mov", 90)
    iphone = tmp_path / "iphone_like.mov"
    ff("-i", str(rotated), "-f", "lavfi", "-i", "sine", "-map", "0:v", "-map", "1:a",
       "-c:v", "copy", "-c:a", "aac", "-shortest", "-metadata", f"location={LOCATION}",
       str(iphone))  # fmt: skip
    res = normalize(iphone, tmp_path / "normalized.mp4", max_duration_sec=600, timeout_sec=1800)
    assert res.mode == "transcode" and res.source.rotation == 90
    src = probe(curl_clip)
    assert (res.output.width, res.output.height) == (src.width, src.height)  # 轉回原片的方向

    original = analyze_video(curl_clip, "bicep_curl", settings=real_settings)
    normalized = analyze_video(tmp_path / "normalized.mp4", "bicep_curl", settings=real_settings)
    want = original.session["summary"]["reps_counted"]
    got = normalized.session["summary"]["reps_counted"]
    print(f"\nreps: original={want} normalized={got} ({res.ms} ms to normalize)")
    assert got == want
