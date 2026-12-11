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

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.schema import REP_ROW_FIELDS, SESSION_EXTRA_FIELDS, SESSION_FIELDS
from tests.test_pipeline import make_synthetic_video

GOLDEN = REPO_ROOT / "tests" / "fixtures" / "golden" / "fake_curl_session.json"


def drop_new_rep_fields(session: dict) -> None:
    """基準檔只有期中 18 欄；之後每一下在後面多了新欄（D2d：rule_checks 與頂層證據值）。

    先確認新欄接在 18 欄後面、順序照 REP_ROW_FIELDS，再拿掉，比那 18 欄。
    """
    for rep in session["reps"]:
        assert list(rep)[18 : len(REP_ROW_FIELDS)] == list(REP_ROW_FIELDS[18:])
        for k in list(rep)[18:]:
            del rep[k]


@pytest.mark.parametrize("pose_env", ["GC_POSE_MODEL", "GC_POSE_BACKEND"])  # 舊名、新名（ROY-674）
def test_fake_curl_session_matches_golden(tmp_path: Path, pose_env: str):
    video = make_synthetic_video(tmp_path / "synth13.mp4", seconds=13.0)
    env = {
        k: v for k, v in os.environ.items() if not k.startswith("GC_") and k != "OPENROUTER_API_KEY"
    }
    env.update({pose_env: "fake"}, GC_RUNS_DIR=str(tmp_path / "runs"), GC_ENV_FILE="/nonexistent")
    cmd = [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video), "--exercise",
           "bicep_curl", "--json"]  # fmt: skip
    r = subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    del got["session_id"], got["perf"]
    # 期末新增的鍵（觀察者掛上去的）不比：除 session_id、perf、新增的鍵以外逐鍵相同（ROY-684 驗收 2）
    assert set(got) - set(SESSION_FIELDS) <= set(SESSION_EXTRA_FIELDS)
    for k in SESSION_EXTRA_FIELDS:
        got.pop(k, None)
    drop_new_rep_fields(got)
    assert got == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert list(got) == list(json.loads(GOLDEN.read_text(encoding="utf-8")))  # key 順序也一樣
