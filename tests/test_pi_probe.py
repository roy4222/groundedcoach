"""T10 pi_probe（AC-47）：沒 vcgencmd 回 None／TBD；解析與 CSV 列。"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
from pathlib import Path

from groundedcoach.config import REPO_ROOT
from groundedcoach.eval import pi_probe
from tests.test_pipeline import make_synthetic_video


def test_parse_vcgencmd_output():
    assert pi_probe.parse_temp("temp=55.4'C\n") == 55.4
    assert pi_probe.parse_throttled("throttled=0x50005\n") == "0x50005"
    assert pi_probe.parse_temp("garbage") is None
    assert pi_probe.parse_throttled("") is None


def test_read_without_vcgencmd_returns_none(monkeypatch):
    monkeypatch.setattr(pi_probe.shutil, "which", lambda _: None)
    assert pi_probe.read_temp() is None
    assert pi_probe.read_throttled() is None


def test_read_with_fake_vcgencmd(monkeypatch):
    monkeypatch.setattr(pi_probe.shutil, "which", lambda _: "/bin/vcgencmd")

    def run(cmd, **kw):
        out = "temp=48.8'C\n" if cmd[1] == "measure_temp" else "throttled=0x0\n"
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(pi_probe.subprocess, "run", run)
    assert pi_probe.read_temp() == 48.8
    assert pi_probe.read_throttled() == "0x0"


def test_bench_row_tbd_when_missing():
    sess = {"perf": {"e2e_fps": 12.5, "pose_ms_p50": 30.0, "pose_ms_p95": 41.2}}
    row = pi_probe.bench_row("a.mp4", sess, None, 55.4, None)
    assert list(row) == pi_probe.BENCH_FIELDS
    assert row["temp_before"] == "TBD" and row["temp_after"] == "55.4"
    assert row["throttled"] == "TBD" and row["spinning"] == "0" and row["e2e_fps"] == "12.5"


def test_pi_bench_script_dry_run_and_csv(tmp_path: Path):
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path), GC_ENV_FILE="/nonexistent")
    script = str(REPO_ROOT / "scripts" / "pi_bench.sh")
    r = subprocess.run(["bash", script, "--dry-run"], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "analyze" in r.stdout and not (tmp_path / "pi_bench").exists()

    video = make_synthetic_video(tmp_path / "synthetic.mp4", seconds=4.0)
    env["GC_PYTHON"] = sys.executable
    r = subprocess.run(
        ["bash", script, "--videos", str(video)],  # AC-47 原文：不加 --exercise
        env=env,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )
    assert r.returncode == 0, r.stderr
    assert "推不出動作，用 squat" in r.stderr
    (out,) = (tmp_path / "pi_bench").glob("*.csv")
    rows = list(csv.DictReader(out.open()))
    assert list(rows[0]) == pi_probe.BENCH_FIELDS
    assert len(rows) == 1 and rows[0]["spinning"] == "0"
    assert float(rows[0]["e2e_fps"]) > 0
    if pi_probe.read_temp() is None:
        assert rows[0]["temp_before"] == rows[0]["temp_after"] == rows[0]["throttled"] == "TBD"


def _run(script, args, env, **kw):
    return subprocess.run(["bash", str(REPO_ROOT / "scripts" / script), *args], env=env,
                          capture_output=True, text=True, **kw)  # fmt: skip


def test_pi_bench_infers_exercise_and_logs_vcgencmd_raw(tmp_path: Path):
    home = tmp_path / "home"
    (home / "bin").mkdir(parents=True)
    vc = home / "bin" / "vcgencmd"
    vc.write_text(
        "#!/bin/sh\n"
        + """[ "$1" = measure_temp ] && echo "temp=51.2'C" || echo "throttled=0x0"\n"""
    )
    vc.chmod(0o755)
    vids = tmp_path / "v"
    (vids / "bicep_curl").mkdir(parents=True)
    video = make_synthetic_video(vids / "bicep_curl" / "x.mp4", seconds=2.0)
    env = {k: v for k, v in os.environ.items() if k != "OPENROUTER_API_KEY"}
    env.update(GC_POSE_MODEL="fake", GC_RUNS_DIR=str(tmp_path / "r"), GC_ENV_FILE="/nonexistent",
               GC_PYTHON=sys.executable, PATH=f"{home / 'bin'}:{os.environ['PATH']}")  # fmt: skip
    r = _run("pi_bench.sh", ["--videos", str(video)], env, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    assert "推不出動作" not in r.stderr  # 資料夾名 bicep_curl 命中
    (out,) = (tmp_path / "r" / "pi_bench").glob("*.csv")
    row = list(csv.DictReader(out.open()))[0]
    assert row["temp_before"] == "51.2" and row["throttled"] == "0x0"
    (raw,) = (tmp_path / "r" / "pi_bench").glob("*.vcgencmd.txt")
    text = raw.read_text()
    assert text.count("measure_temp: temp=51.2'C") == 2 and text.count("throttled=0x0") == 2
