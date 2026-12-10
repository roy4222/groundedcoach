"""T9 缺陷案例表＋一行重跑（AC-46）。姿勢用 GC_POSE_MODEL=fake，LLM 用 --fake。"""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys

import pytest

from groundedcoach.config import REPO_ROOT
from groundedcoach.eval.flaw_cases import FLAW_CASES, ground_truth
from groundedcoach.schema import VLOG_FIELDS
from tests.test_pipeline import make_synthetic_video

SCRIPT = REPO_ROOT / "scripts" / "flaw_run.py"


@pytest.fixture
def env(tmp_path) -> dict:
    e = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "GC_DEBUG")}
    e.update(GC_RUNS_DIR=str(tmp_path / "runs"), GC_POSE_MODEL="fake", GC_ENV_FILE="/nonexistent")
    return e


@pytest.fixture
def synthetic(tmp_path):
    return make_synthetic_video(tmp_path / "synthetic.mp4")


def run(env, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
    )  # fmt: skip


def only_dir(tmp_path, case):
    dirs = list((tmp_path / "runs" / "flaws" / case).iterdir())
    assert len(dirs) == 1
    return dirs[0]


def test_list_prints_seven_cases():
    p = subprocess.run([sys.executable, str(SCRIPT), "--list"], capture_output=True, text=True)
    assert p.returncode == 0
    lines = p.stdout.strip().splitlines()
    assert len(lines) == 8  # header + 7
    assert "squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4" in lines[1]
    assert [ln.split()[0] for ln in lines[1:]] == [f"F{i}" for i in range(1, 8)]


def test_f5_fake_outputs(env, synthetic, tmp_path):
    p = run(env, "--case", "F5", "--fake", "--video", str(synthetic))
    assert p.returncode == 0, p.stderr
    d = only_dir(tmp_path, "F5")
    assert json.loads((d / "session.json").read_text())["counter_mode"] == "single_threshold"
    assert (d / "llm_output.txt").read_text() == "N/A (no LLM in this case)"
    rows = list(csv.DictReader(open(d / "vlog_row.csv", encoding="utf-8")))
    assert tuple(rows[0].keys()) == VLOG_FIELDS
    assert rows[0]["verdict"] == "" and rows[0]["ground_truth"] == ""
    assert rows[0]["evidence_file"] == str(d) and rows[0]["test_case"] == "F5"
    last = p.stdout.strip().splitlines()[-1]
    assert last in (d / "rerun.sh").read_text()
    assert "--case F5" in last and "GC_POSE_MODEL=fake" in last and str(synthetic) in last


def test_system1_fake_llm_output_verbatim(env, synthetic, tmp_path):
    p = run(env, "--case", "F7", "--fake", "--video", str(synthetic))
    assert p.returncode == 0, p.stderr
    d = only_dir(tmp_path, "F7")
    text = (d / "llm_output.txt").read_text()
    row = next(csv.DictReader(open(d / "vlog_row.csv", encoding="utf-8")))
    assert text == "FAKE" and row["llm_output_verbatim"] == text
    assert row["mode"] == "system1" and row["prompt_ref"] == "system1_naive_v1"


def test_missing_key_writes_session_then_exit_2(env, synthetic, tmp_path):
    p = run(env, "--case", "F1", "--video", str(synthetic))
    assert p.returncode == 2
    assert "MissingAPIKey" in p.stderr
    d = only_dir(tmp_path, "F1")
    assert (d / "session.json").is_file()
    assert not (d / "llm_output.txt").exists()


def test_f3_ground_truth_tbd_without_labels(tmp_path):
    empty = tmp_path / "m.csv"
    empty.write_text("video,exercise,t_start,t_end,true_reps,annotator,notes\n")
    assert ground_truth("F3", empty) == "TBD (no manual label)"
    assert ground_truth("F1", empty) == ""


def test_f3_ground_truth_from_label(tmp_path):
    lab = tmp_path / "m.csv"
    lab.write_text(
        "video,exercise,t_start,t_end,true_reps,annotator,notes\nx.mp4,bicep_curl,0,9,7,roy,\n"
    )
    assert ground_truth("F3", lab) == "true_reps=7"


def test_unknown_case_rejected(env):
    assert run(env, "--case", "F9").returncode == 2  # argparse choices


def test_case_table_matches_brief():
    assert FLAW_CASES["F5"].counter == "single_threshold" and FLAW_CASES["F5"].mode == "none"
    assert {c.mode for k, c in FLAW_CASES.items() if k in ("F3", "F4")} == {"baseline"}
    assert all(FLAW_CASES[k].mode == "system1" for k in ("F1", "F2", "F6", "F7"))


# ---- review r1 ----
from groundedcoach.config import Settings  # noqa: E402
from groundedcoach.eval import flaw_run as fr  # noqa: E402


def _labels(tmp_path, video, exercise="squat"):
    f = tmp_path / "m.csv"
    f.write_text(
        f"video,exercise,t_start,t_end,true_reps,annotator,notes\n{video},{exercise},0,9,7,roy,\n"
    )
    return f


def test_f3_bare_filename_found_in_exercise_subdir(tmp_path, monkeypatch):
    vd = tmp_path / "vids"
    (vd / "squat").mkdir(parents=True)
    (vd / "squat" / "a.mp4").write_bytes(b"x")
    monkeypatch.setattr(fr, "LABELS_CSV", _labels(tmp_path, "a.mp4"))
    s = Settings(data_dir=tmp_path, video_dir=vd, runs_dir=tmp_path / "r")
    assert fr.resolve_input("F3", s, None) == (vd / "squat" / "a.mp4", "squat")


def test_f3_bare_filename_rglob_fallback_and_error(tmp_path, monkeypatch):
    vd = tmp_path / "vids"
    (vd / "other").mkdir(parents=True)
    (vd / "other" / "a.mp4").write_bytes(b"x")
    monkeypatch.setattr(fr, "LABELS_CSV", _labels(tmp_path, "a.mp4"))
    s = Settings(data_dir=tmp_path, video_dir=vd, runs_dir=tmp_path / "r")
    assert fr.resolve_input("F3", s, None)[0] == vd / "other" / "a.mp4"
    monkeypatch.setattr(fr, "LABELS_CSV", _labels(tmp_path, "missing.mp4"))
    with pytest.raises(fr.GCError, match="missing.mp4.*vids"):
        fr.resolve_input("F3", s, None)


def test_f3_exercise_follows_label(env, tmp_path, synthetic, monkeypatch):
    monkeypatch.setattr(fr, "LABELS_CSV", _labels(tmp_path, "a.mp4", "squat"))
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "r", pose_model="fake")
    d, _ = fr.run_case("F3", s, fake=True, video=str(synthetic))
    assert json.loads((d / "session.json").read_text())["exercise"] == "squat"
    row = next(csv.DictReader(open(d / "vlog_row.csv", encoding="utf-8")))
    assert row["exercise"] == "squat" and row["ground_truth"] == "true_reps=7"


def test_rerun_command_has_config_and_no_key(monkeypatch, tmp_path):
    monkeypatch.setenv("GC_VIDEO_DIR", "/v d")
    monkeypatch.setenv("GC_LANG", "zh")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "r", pose_model="fake")
    cmd = fr.rerun_command("F1", s, fake=False, lang="zh", video=None)
    assert "GC_VIDEO_DIR='/v d'" in cmd and "GC_LANG=zh" in cmd and "--lang zh" in cmd
    assert "OPENROUTER_API_KEY" not in cmd and "sk-secret" not in cmd


def test_same_second_runs_do_not_share_dir(tmp_path, synthetic):
    s = Settings(data_dir=tmp_path, runs_dir=tmp_path / "r", pose_model="fake")
    a, _ = fr.run_case("F5", s, fake=True, video=str(synthetic))
    b, _ = fr.run_case("F5", s, fake=True, video=str(synthetic))
    assert a != b
