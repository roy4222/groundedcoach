"""run_soak.sh：起自己的後端（start.sh）→ 連跑 → 只停自己起的那個（stop.sh）→ 原始檔附 sha256。

在暫存的 HOME 底下擺一個 ~/fitness_coach/<root>/app（符號連結到這個 repo），後端用 fixture runner
（每站都是 stub），連跑幾秒。只驗流程，不驗數字。
uv run pytest experiments/X4c_pi_pose/e2e/test_run_soak.py -q
"""

from __future__ import annotations

import hashlib
import os
import re
import socket
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="start.sh／stop.sh 讀 /proc")


def _video(path: Path, frames: int = 10, fps: int = 10) -> Path:
    vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (320, 240))
    for i in range(frames):
        f = np.full((240, 320, 3), 40, np.uint8)
        cv2.circle(f, (160, 120), 10 + i, (200, 200, 200), -1)
        vw.write(f)
    vw.release()
    return path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def layout(tmp_path: Path):
    home = tmp_path / "home"
    root = home / "fitness_coach" / "gc-final" / "x4c-e2e"
    root.mkdir(parents=True)
    (root / "app").symlink_to(REPO_ROOT)
    (root / ".venv").symlink_to(Path(sys.executable).parent.parent)
    video = _video(tmp_path / "private_name_xyz.mp4")
    benv = tmp_path / "bench.env"
    benv.write_text(f"GC_BENCH_VIDEO={video}\nGC_BENCH_LABEL=fixed_clip\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GC_")}
    env.pop("OPENROUTER_API_KEY", None)
    env.update(HOME=str(home), GC_API_PORT=str(_free_port()), GC_API_RUNNER="fixture",
               GC_POSE_CHECK="0", GC_SOAK_MIN="0.05", GC_SOAK_INTERVAL="1",
               GC_BENCH_ENV=str(benv), GC_SOAK_RAW=str(tmp_path / "raw"),
               GC_SYSTEMD_UNIT="gc-x4c-soak-test.service")  # fmt: skip
    return root, env, tmp_path


def _run(root: Path, env: dict, *args: str) -> subprocess.CompletedProcess:
    script = root / "app" / "experiments" / "X4c_pi_pose" / "e2e" / "run_soak.sh"
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True,
                          timeout=180, cwd=root / "app")  # fmt: skip


def test_run_soak_starts_soaks_and_stops_its_own_backend(layout):
    root, env, tmp = layout
    r = _run(root, env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "soak: backend commit=" in r.stdout and "runner=fixture" in r.stdout
    assert "soak: ok=True" in r.stdout and "run_soak: done rc=0" in r.stdout
    assert not (root / "run" / "gc-backend.pid").exists()  # 停掉了（stop.sh 清掉 pidfile）
    st = subprocess.run(["bash", str(root / "app" / "deploy" / "pi" / "status.sh")], env=env,
                        capture_output=True, text=True)  # fmt: skip
    assert st.returncode == 3, st.stdout
    raw = tmp / "raw"
    kinds = sorted(p.name.split(".", 1)[1] for p in raw.iterdir())
    assert kinds == ["soak.csv", "soak.env.txt", "soak.log", "soak.vcgencmd.txt",
                     "soak.videos.txt", "soak_jobs.csv"]  # fmt: skip
    # 印出來的每個檔都附 sha256，和檔案一致（貼到票上可以原樣還原）
    for name, digest in re.findall(r"^===== (\S+) sha256=([0-9a-f]{64})$", r.stdout, re.M):
        assert hashlib.sha256((raw / name).read_bytes()).hexdigest() == digest
    texts = [p.read_text() for p in raw.iterdir()] + [r.stdout]
    assert not any("private_name_xyz" in t or str(tmp) in t for t in texts)
    assert socket.gethostname() not in "".join(texts)


def test_run_soak_refuses_when_our_backend_already_runs(layout):
    root, env, tmp = layout
    start = root / "app" / "deploy" / "pi" / "start.sh"
    stop = root / "app" / "deploy" / "pi" / "stop.sh"
    env_root = {**env, "GC_DEPLOY_ROOT": str(root)}
    s = subprocess.run(["bash", str(start)], env=env_root, capture_output=True, text=True,
                       timeout=90)  # fmt: skip
    assert s.returncode == 0, s.stdout + s.stderr
    try:
        r = _run(root, env)
        assert r.returncode == 2 and "already runs" in r.stderr
        assert (root / "run" / "gc-backend.pid").exists()  # 沒去停別人起的後端
    finally:
        subprocess.run(["bash", str(stop)], env=env_root, capture_output=True, timeout=60)


def test_run_soak_dry_run(layout):
    root, env, _ = layout
    r = _run(root, env, "--dry-run")
    assert r.returncode == 0 and "--soak-min 0.05" in r.stdout
