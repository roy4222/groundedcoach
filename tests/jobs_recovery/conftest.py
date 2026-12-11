"""tests/jobs_recovery 共用（D7a3 步驟 2，ROY-634）：中斷與逾時的工作標 failed、可以重送。

用 D1e（ROY-682）的真入口：子程序跑 `python -m groundedcoach.api` 的 main()，或同一程序裡
用 uvicorn 開真埠；一律用 httpx 打 HTTP。所有檔都在 pytest 的 tmp_path 底下。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.fixtures.llm.synth_video import write_synth_mp4


@pytest.fixture(autouse=True)
def _api_env(monkeypatch, tmp_path):
    """沒有守門模組也准啟動；報告存檔層的資料夾放暫存區；不讀本機 .env。"""
    monkeypatch.setenv("GC_API_OPEN", "1")
    monkeypatch.setenv("GC_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GC_ENV_FILE", "/dev/null")
    for name in ("GC_ORCH_STATION_TIMEOUT", "GC_ORCH_MODE", "GC_API_RUNNER"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def clip(tmp_path) -> Path:
    """上傳用的小影片（合成的，不是真人）；重送時再上傳同一個檔。"""
    return write_synth_mp4(tmp_path / "clip.mp4", seconds=0.5, fps=10, w=160, h=120)
