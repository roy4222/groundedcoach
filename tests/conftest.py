"""共用 fixture：真影片／真模型不存在時 skip 並印原因（任務單邊界）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from groundedcoach.config import load_settings

FIXTURES = Path(__file__).parent / "fixtures"


def _require(path: Path, what: str) -> Path:
    if not path.exists():
        pytest.skip(
            f"{what} not found: {path}（設 GC_DATA_DIR／GC_VIDEO_DIR／GC_MODEL_DIR 指到資料）"
        )
    return path


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def pose_onnx(settings) -> Path:
    """MoveNet Lightning 的 onnx；沒有就 skip。"""
    return _require(settings.resolved_pose_onnx, "pose onnx")


@pytest.fixture(scope="session")
def video_path(settings):
    """用法：video_path("squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4")；沒有就 skip。"""

    def _get(rel: str) -> Path:
        return _require(settings.resolved_video_dir / rel, "test video")

    return _get


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES
