"""ROY-627 驗收 6：真模型、真影片，以每秒 15 幀送進即時引擎，次數等於同一支片的離線分析。

影片不進 repo、測試不寫檔名：用環境變數帶「代稱=路徑」，分號隔開，例：
  GC_LIVE_REPLAY_CLIPS="fixed_clip=<路徑>;ccby_curl_1=<路徑>" uv run pytest tests/stream_engine -m slow
姿勢後端用產品預設（GC_POSE_BACKEND）；模型檔要找得到（GC_DATA_DIR／GC_MODEL_DIR）。
單支片要看完整數字，用 `python -m tests.stream_engine.replay`。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.stream_engine.replay import compare

pytestmark = pytest.mark.slow


def _clips() -> list[tuple[str, Path]]:
    raw = os.environ.get("GC_LIVE_REPLAY_CLIPS", "").strip()
    out = []
    for item in filter(None, (x.strip() for x in raw.split(";"))):
        alias, _, path = item.partition("=")
        out.append((alias.strip(), Path(path.strip()).expanduser()))
    return out


@pytest.mark.parametrize("alias_path", _clips() or [None], ids=lambda c: c[0] if c else "none")
def test_live_count_equals_offline_on_real_clip(alias_path):
    if alias_path is None:
        pytest.skip("沒有設 GC_LIVE_REPLAY_CLIPS（代稱=路徑;…）")
    alias, path = alias_path
    if not path.is_file():
        pytest.skip(f"{alias}: 影片不存在")
    out = compare(alias, path, fps=15.0)
    print(out)
    # 基準＝同一批 15fps 幀的離線分析（待 PM 確認；整支 30fps 的次數一起印出來）。
    # 丟幀多時即時看到的幀和離線不同，卡在門檻邊的片會不一樣：先確認丟幀不多。
    assert out["dropped"] <= 0.05 * out["received"], out
    assert out["live_reps_counted"] == out["offline_reps_counted_same_frames"], out
