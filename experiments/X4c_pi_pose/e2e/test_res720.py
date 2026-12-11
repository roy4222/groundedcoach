"""res720.sh（PM 12/11 選項 1）：做短邊 720 的副本、兩個尺寸各跑一次、比計次。

用假姿勢後端和合成影片跑，只驗流程與輸出格式，不驗數字。
uv run pytest experiments/X4c_pi_pose/e2e/test_res720.py -q
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT

SCRIPT = REPO_ROOT / "experiments" / "X4c_pi_pose" / "e2e" / "res720.sh"
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")


def _video(path: Path, w: int, h: int, frames: int = 10, fps: int = 10) -> Path:
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    for i in range(frames):
        f = np.full((h, w, 3), 40, np.uint8)
        cv2.circle(f, (w // 2, h // 2), 20 + i, (200, 200, 200), -1)
        vw.write(f)
    vw.release()
    return path


def _env(tmp_path: Path, video: Path, rel: bool = False) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GC_")}
    env.pop("OPENROUTER_API_KEY", None)
    env.update(
        GC_RES720_OUT=str(tmp_path / "out"),
        GC_RES720_RAW=str(tmp_path / "raw"),
        GC_RES720_MODELS="fake",
        GC_RES720_CORES="1",
        GC_BENCH_VIDEOS=f"other=/nope.mp4,fixed_clip={video.name if rel else video}",
        GC_ENV_FILE="/nonexistent",
        GC_PYTHON=sys.executable,
    )
    if rel:  # 相對路徑照 pi_bench 的規則接在 GC_VIDEO_DIR 後面
        env["GC_VIDEO_DIR"] = str(video.parent)
    return env


def _run(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=300
    )


def test_res720_makes_copy_compares_reps_and_reuses_it(tmp_path: Path):
    video = _video(tmp_path / "private_name_xyz.mp4", 960, 1280)  # 直式，短邊 960
    env = _env(tmp_path, video, rel=True)
    r = _run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("res720: backend=fake"))
    assert "reps_orig=" in line and "reps_720p=" in line and "est_60s_720p_s=" in line
    assert "verdict=adopt_720p" in line or "verdict=report_to_pm" in line
    copy = tmp_path / "out" / "fixed_clip_720p.mp4"
    cap = cv2.VideoCapture(str(copy))
    size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    cap.release()
    assert size == (720, 960)
    raw = tmp_path / "raw"
    names = sorted(p.name.split(".", 1)[1] for p in raw.iterdir())
    assert names == ["res720.csv", "res720.env.txt", "res720.log", "res720.proc.jsonl",
                     "res720.vcgencmd.txt", "res720.videos.txt"]  # fmt: skip
    texts = [p.read_text() for p in raw.iterdir()]
    assert not any("private_name_xyz" in t or str(tmp_path) in t for t in texts)
    vids = (next(raw.glob("*.videos.txt"))).read_text()
    assert "label=fixed_clip " in vids and "label=fixed_clip_720p " in vids

    mtime = copy.stat().st_mtime_ns
    r2 = _run(env)
    assert r2.returncode == 0, r2.stderr
    assert "reusing the existing 720p copy" in r2.stdout and copy.stat().st_mtime_ns == mtime


def test_res720_refuses_small_or_missing_video(tmp_path: Path):
    small = _video(tmp_path / "s.mp4", 640, 480)
    r = _run(_env(tmp_path, small))
    assert r.returncode == 2 and "short side is 480" in r.stderr
    env = _env(tmp_path, small)
    env["GC_RES720_LABEL"] = "nope"
    r = _run(env)
    assert r.returncode == 2 and "no video labelled nope" in r.stderr
    assert not (tmp_path / "raw").exists()


def test_res720_dry_run(tmp_path: Path):
    r = _run(_env(tmp_path, tmp_path / "x.mp4"), "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "scale='if(lt(iw,ih),720,-2)'" in r.stdout and "--backends fake" in r.stdout
