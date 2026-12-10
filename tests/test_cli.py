"""T5 `gc` CLI（spec §6.5、§9；AC-25 沒 key 半邊、AC-30、AC-32、AC-33）。

用 subprocess 跑 `python -m groundedcoach.cli`；姿勢用 GC_POSE_MODEL=fake，LLM 用 --fake。
"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.llm.baseline import BASELINE_UPLOAD_WARNING
from groundedcoach.schema import LLM_CALL_FIELDS
from tests.test_pipeline import make_synthetic_video

SAMPLE = REPO_ROOT / "tests" / "fixtures" / "session_sample.json"


@pytest.fixture
def runs(tmp_path) -> Path:
    return tmp_path / "runs"


@pytest.fixture
def env(runs) -> dict:
    e = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "GC_DEBUG")}
    e.update(GC_RUNS_DIR=str(runs), GC_POSE_MODEL="fake", GC_ENV_FILE="/nonexistent")
    return e


def gc(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "groundedcoach.cli", *args],
        env=env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.fixture
def synthetic(tmp_path) -> Path:
    return make_synthetic_video(tmp_path / "synthetic.mp4")


def _err_lines(p: subprocess.CompletedProcess) -> list[str]:
    """stderr 去掉 ORT 啟動時的 telemetry 警告（沙箱寫不進 ~ 時才有，不是本程式印的）。"""
    return [ln for ln in p.stderr.splitlines() if ln.strip() and "onnxruntime" not in ln]


def test_analyze_fake_pose_summary_line(env, runs, synthetic):
    p = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl")
    assert p.returncode == 0, p.stderr
    out = p.stdout.splitlines()
    assert out[0].startswith("reps_counted=5 reps_rejected=0 view=34 e2e_fps=")
    float(out[0].rsplit("=", 1)[1])
    json_path = Path(out[1].removeprefix("json: "))
    csv_path = Path(out[2].removeprefix("csv: "))
    assert json_path.parent == runs / "sessions" and csv_path.parent == runs / "sessions"
    s = json.loads(json_path.read_text())
    assert s["summary"]["reps_counted"] == 5 and s["counter_mode"] == "hysteresis"
    assert all(isinstance(v, float) for v in s["perf"].values())
    with csv_path.open() as fh:
        assert len(list(csv.reader(fh))) == 1 + 5


def test_analyze_fake_pose_single_threshold_dump_poses(env, runs, synthetic):
    p = gc(
        env,
        "analyze",
        str(synthetic),
        "--exercise",
        "bicep_curl",
        "--counter",
        "single_threshold",
        "--dump-poses",
    )
    assert p.returncode == 0, p.stderr
    (sess,) = (runs / "sessions").glob("*[0-9a-f].json")
    assert json.loads(sess.read_text())["counter_mode"] == "single_threshold"
    poses = sess.with_name(sess.stem + ".poses.csv")
    with poses.open() as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == (
        "frame_idx,t_sec,torso_x,torso_y,torso_conf,crop_y0,crop_x0,crop_y1,crop_x1,"
        "feature_value,state"
    ).split(",")
    assert len(rows) - 1 == 360


def test_analyze_json_prints_whole_session(env, runs, synthetic):
    p = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl", "--json")
    assert p.returncode == 0, p.stderr
    s = json.loads(p.stdout)
    assert s["summary"]["reps_counted"] == 5
    assert (runs / "sessions" / f"{s['session_id']}.json").is_file()


def test_print_ort_config_then_continue(env):
    p = gc(env, "analyze", "/nonexistent.mp4", "--exercise", "bicep_curl", "--print-ort-config")
    assert p.stdout.splitlines()[0] == (
        "ort: intra_op_num_threads=4 inter_op_num_threads=1 session.intra_op.allow_spinning=0"
    )
    assert _err_lines(p) == ["GCError: cannot open video: /nonexistent.mp4"]  # 印完繼續
    assert p.returncode == 2


def test_missing_video_one_line_no_traceback(env):
    p = gc(env, "analyze", "/nonexistent.mp4", "--exercise", "bicep_curl")
    assert p.returncode == 2
    assert _err_lines(p) == ["GCError: cannot open video: /nonexistent.mp4"]
    assert "Traceback" not in p.stderr


def test_unknown_exercise_checked_before_video(env):
    p = gc(env, "analyze", "x.mp4", "--exercise", "squat2")
    assert p.returncode == 2
    (line,) = _err_lines(p)
    assert line.startswith("GCError: unknown exercise: squat2 (looked in ")
    assert "/exercises" in line and "Traceback" not in p.stderr


def test_missing_model_is_usage_error(env, synthetic, tmp_path):
    env.update(GC_POSE_MODEL="lightning", GC_POSE_ONNX=str(tmp_path / "nope.onnx"))
    p = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl")
    assert p.returncode == 2
    assert _err_lines(p)[0].startswith("GCError: pose onnx not found:")


def test_source_only_accepts_file(env, synthetic):
    p = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl", "--source", "camera")
    assert p.returncode == 2 and "invalid choice" in p.stderr


def test_debug_shows_traceback(env):
    env["GC_DEBUG"] = "1"
    p = gc(env, "analyze", "/nonexistent.mp4", "--exercise", "bicep_curl")
    assert p.returncode != 0 and "Traceback" in p.stderr


def test_coach_without_key_exits_2(env):
    """AC-25 沒 key 半邊。"""
    p = gc(env, "coach", "--session", str(SAMPLE), "--lang", "en")
    assert p.returncode == 2
    (line,) = _err_lines(p)
    assert line.startswith("MissingAPIKey: OPENROUTER_API_KEY not set")
    assert "Traceback" not in p.stderr


def test_coach_fake_prints_text_and_cost(env, runs):
    p = gc(env, "coach", "--session", str(SAMPLE), "--lang", "zh", "--fake")
    assert p.returncode == 0, p.stderr
    out = p.stdout.splitlines()
    assert out[0] == "FAKE"
    assert out[1].startswith("tokens=150 cost_usd=") and "latency_ms=" in out[1]
    (row,) = [json.loads(ln) for ln in (runs / "llm_calls.jsonl").read_text().splitlines()]
    assert tuple(row) == LLM_CALL_FIELDS
    assert row["mode"] == "system1" and row["session_id"] == "sample-bicep-0001"


def test_coach_session_by_id(env, runs, synthetic):
    a = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl", "--json")
    sid = json.loads(a.stdout)["session_id"]
    p = gc(env, "coach", "--session", sid, "--fake")
    assert p.returncode == 0, p.stderr


def test_coach_unknown_session_exits_2(env):
    p = gc(env, "coach", "--session", "nope", "--fake")
    assert p.returncode == 2
    assert _err_lines(p)[0].startswith("GCError: session not found: nope")


def test_baseline_fake_warns_first(env, runs, synthetic):
    p = gc(env, "baseline", str(synthetic), "--exercise", "bicep_curl", "--fake", "--lang", "en")
    assert p.returncode == 0, p.stderr
    assert _err_lines(p)[0] == BASELINE_UPLOAD_WARNING["en"]
    assert p.stdout.splitlines()[0] == "FAKE"
    (row,) = [json.loads(ln) for ln in (runs / "llm_calls.jsonl").read_text().splitlines()]
    assert row["mode"] == "baseline" and row["n_images"] == 8


def test_baseline_without_key_exits_2(env, synthetic):
    p = gc(env, "baseline", str(synthetic), "--exercise", "bicep_curl")
    assert p.returncode == 2
    assert _err_lines(p)[-1].startswith("MissingAPIKey:")


def test_rules_prints_file(env):
    p = gc(env, "rules", "bicep_curl")
    assert p.returncode == 0
    assert json.loads(p.stdout)["exercise"] == "bicep_curl"
    assert gc(env, "rules", "squat2").returncode == 2


def test_runs_dir_flag_overrides_env(env, tmp_path, synthetic):
    other = tmp_path / "other"
    p = gc(env, "analyze", str(synthetic), "--exercise", "bicep_curl", "--runs-dir", str(other))
    assert p.returncode == 0, p.stderr
    assert list((other / "sessions").glob("*.json"))
