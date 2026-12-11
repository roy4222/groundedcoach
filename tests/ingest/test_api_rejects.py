"""驗收 4（先紅後綠）：三個已知會被退回的上傳，經真的 HTTP 上傳後，工作是 failed 並帶明確代碼。

- 文字檔改名 .mp4 → not_a_video；61 秒 → video_too_long；中間截斷 → decode_failed。
- 站資料夾＝repo 的 05_ingest（有的話）＋假骨架站（OpenCV 讀幀，見 conftest）。
- 這個檔與 conftest 不 import groundedcoach.ingest：在還沒有這一站的 commit 上照樣跑得起來，
  那時三個檔會一路進到骨架站（紅），失敗訊息會印出骨架站收到什麼。
"""

from __future__ import annotations

import pytest

from tests.api.conftest import contract_errors, needs_zod, zod_errors
from tests.ingest.conftest import finish, needs_ffmpeg, pose_saw


@needs_ffmpeg
@pytest.mark.parametrize(
    ("clip", "code"),
    [
        ("text_as_mp4", "not_a_video"),
        ("too_long_61s", "video_too_long"),
        ("truncated", "decode_failed"),
    ],
)
def test_rejected_uploads_fail_with_clear_code(api, clips, clip, code):
    final, events = finish(api, getattr(clips, clip))
    saw = pose_saw(api.runs)
    assert saw == [], f"影片進了骨架站（沒有被擋下）：{saw}；工作 {final['state']} {final['error']}"
    assert final["state"] == "failed", final
    assert final["error"]["code"] == code
    stages = {s["id"]: s for s in final["stages"]}
    assert stages["ingest"]["state"] == "failed"
    assert stages["ingest"]["error"]["code"] == code
    assert stages["ingest"]["ms"] is not None
    assert stages["pose"]["state"] == "skipped"
    assert contract_errors("job_status", final) == []
    assert events[-1]["step_id"] == "done" and events[-1]["error"]["code"] == code


@needs_ffmpeg
@needs_zod
def test_rejected_job_passes_zod_contract(api, clips, tmp_path):
    """合約的跨欄位規則（failed 要有 error、不能留 running 的站…）用 Zod 正本驗。"""
    final, events = finish(api, clips.text_as_mp4)
    assert zod_errors("job_status", final, tmp_path / "zod") == []
    assert zod_errors("ProgressEventList", events, tmp_path / "zod") == []
