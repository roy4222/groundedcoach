import subprocess
import sys
from pathlib import Path

from groundedcoach.eval.eval_counts import evaluate

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "eval"
HEADER = "video,exercise,t_start,t_end,true_reps,annotator,notes\n"


def test_empty_labels_tbd(tmp_path):
    labels = tmp_path / "l.csv"
    labels.write_text(HEADER)
    res = evaluate(labels, FIX / "sessions")
    assert res.summary_line() == "MAE=TBD OBO=TBD (0 labels)"


def test_missing_labels_file_is_empty(tmp_path):
    assert evaluate(tmp_path / "nope.csv", FIX / "sessions").n_labels == 0


def test_fixture_mae_obo_picks_latest_hysteresis():
    res = evaluate(FIX / "labels.csv", FIX / "sessions")
    assert [r["counted"] for r in res.rows] == [4, 3]  # 不取較舊的 9、也不取 single_threshold 的 7
    assert [r["abs_err"] for r in res.rows] == [1, 0]
    assert res.mae == 0.5 and res.obo == 1.0
    assert res.summary_line() == "MAE=0.50 OBO=1.00 (2 labels, 2 evaluated)"


def test_missing_session_is_tbd_and_excluded(tmp_path):
    labels = tmp_path / "l.csv"
    labels.write_text(
        HEADER
        + "ghost.mp4,squat,,,4,x,\nsquat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4,squat,,,5,x,\n"
    )
    res = evaluate(labels, FIX / "sessions")
    assert res.rows[0]["counted"] == "TBD" and res.rows[0]["abs_err"] == "TBD"
    assert res.n_labels == 2 and res.n_evaluated == 1 and res.mae == 2.0 and res.obo == 0.0


def test_multi_segment_sums_and_blank_ignored(tmp_path):
    labels = tmp_path / "l.csv"
    labels.write_text(
        HEADER + "squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4,squat,0,5,1,x,\n"
        "squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4,squat,5,9,2,x,\n"
        "other.mp4,squat,,,,x,尚未標\n"
    )
    res = evaluate(labels, FIX / "sessions")
    assert res.n_labels == 1 and res.rows[0]["true_reps"] == 3 and res.mae == 0.0


def _run(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "eval_counts.py"), *args],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )


def test_cli_default_prints_tbd_exit0():
    r = _run()
    assert r.returncode == 0 and "MAE=TBD OBO=TBD (0 labels)" in r.stdout


def test_cli_fixture_writes_csv(tmp_path):
    out = tmp_path / "eval.csv"
    r = _run(
        "--labels", str(FIX / "labels.csv"), "--runs", str(FIX / "sessions"), "--out", str(out)
    )
    assert r.returncode == 0 and "MAE=0.50 OBO=1.00" in r.stdout
    assert out.read_text().splitlines()[0] == "video,exercise,true_reps,counted,abs_err,obo"
    assert len(out.read_text().splitlines()) == 3
