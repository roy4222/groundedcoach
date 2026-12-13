"""即時引擎測試的 fixture（共用件在 helpers.py）。"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def runs_dir(tmp_path) -> Path:
    return tmp_path / "runs"
