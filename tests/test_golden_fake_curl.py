"""基準檔：13 秒合成影片＋假姿勢模型跑 `gc analyze --json`，去掉 session_id 與 perf 後要一字不差。

基準檔 tests/fixtures/golden/fake_curl_session.json 在 ROY-635 由期中與新 repo 各跑一次、diff 為空後存下。
之後的票拿它當行為基準；要改它，PR 要寫明為什麼行為變了。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from groundedcoach.config import REPO_ROOT
from tests.test_pipeline import make_synthetic_video

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "fake_curl_session.json"


def test_fake_curl_session_matches_golden(tmp_path: Path):
    video = make_synthetic_video(tmp_path / "synth13.mp4", seconds=13.0)
    env = {
        k: v for k, v in os.environ.items() if not k.startswith("GC_") and k != "OPENROUTER_API_KEY"
    }
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path / "runs"), GC_ENV_FILE="/nonexistent")
    cmd = [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video), "--exercise",
           "bicep_curl", "--json"]  # fmt: skip
    r = subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    # ROY-662：登記的序列觀察者另寫逐幀序列檔，series_ref 路徑每次不同（含 session_id）
    assert got.pop("series_ref") == f"sessions/{got['session_id']}.series.json"
    del got["session_id"], got["perf"]
    assert got == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert list(got) == list(json.loads(GOLDEN.read_text(encoding="utf-8")))  # key 順序也一樣
