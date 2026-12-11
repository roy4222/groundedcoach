"""tests/ingest_retention 共用：在暫存資料夾裡排一份像真的 runs 目錄，用真的指令清。

所有檔都建在 pytest 的 tmp_path 底下；測試只刪自己建的東西。指令一律用子程序跑
`python -m groundedcoach.ingest.retention`（真的入口），環境變數只留這裡給的 GC_*。
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest


@dataclass
class CliRun:
    rc: int
    stdout: str
    stderr: str

    @property
    def lines(self) -> list[str]:
        return self.stdout.splitlines()


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    d = tmp_path / "runs"
    d.mkdir()
    return d


@pytest.fixture
def cli(tmp_path: Path, runs: Path):
    """cli("--older-than", "0s", env={"GC_RETENTION_HOURS": "2"}) → CliRun。"""

    def _run(*args: str, env: dict[str, str] | None = None) -> CliRun:
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GC_")}
        clean.update(
            GC_RUNS_DIR=str(runs),
            GC_ENV_FILE=str(tmp_path / "no-such.env"),  # 不讀任何 .env
        )
        clean.update(env or {})
        proc = subprocess.run(
            [sys.executable, "-m", "groundedcoach.ingest.retention", *args],
            cwd=tmp_path,
            env=clean,
            capture_output=True,
            text=True,
            timeout=60,
        )
        return CliRun(proc.returncode, proc.stdout, proc.stderr)

    return _run
