"""evalkit.spotcheck：隨機抽 N 下、每下 3 張縮圖給人看，回填後算正確率。"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from groundedcoach.errors import GCError
from groundedcoach.evalkit.spotcheck import RepSegment, sample_reps, score_review, write_spotcheck
from tests.test_pipeline import make_synthetic_video


def _reps(n: int, *, counted: bool = True, path: Path = Path("v.mp4")) -> list[RepSegment]:
    return [
        RepSegment(
            rel=f"squat/good/subject_{i % 5 + 1}_squat_good_side.mp4",
            path=path,
            rep=i,
            t_start=i * 2.0,
            t_end=i * 2.0 + 1.5,
            counted=counted,
        )
        for i in range(n)
    ]


def test_sample_is_reproducible_and_has_no_repeats():
    reps = _reps(120)

    a = sample_reps(reps, n=50, seed=609)
    b = sample_reps(list(reversed(reps)), n=50, seed=609)

    assert a == b
    assert len({(r.rel, r.rep) for r in a}) == 50


def test_sample_does_not_skip_reps_that_were_not_counted():
    assert len(sample_reps(_reps(80, counted=False), n=50, seed=609)) == 50


def test_sample_takes_everything_when_there_are_fewer_reps():
    assert len(sample_reps(_reps(7), n=50, seed=609)) == 7


def test_write_spotcheck_makes_three_thumbnails_per_rep_and_a_blank_review_sheet(tmp_path):
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=3.0, fps=10)
    reps = [
        RepSegment("a.mp4", video, 1, 0.0, 1.0, True),
        RepSegment("a.mp4", video, 2, 1.2, 2.8, False),
    ]

    page = write_spotcheck(reps, tmp_path / "spot")

    html = page.read_text(encoding="utf-8")
    jpgs = sorted(p.name for p in (tmp_path / "spot").glob("*.jpg"))
    assert len(jpgs) == 6
    assert all(name in html for name in jpgs)
    with (tmp_path / "spot" / "review.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [(r["id"], r["rel"], r["rep"], r["verdict"]) for r in rows] == [
        ("1", "a.mp4", "1", ""),
        ("2", "a.mp4", "2", ""),
    ]


def _review(tmp_path: Path, verdicts: list[str]) -> Path:
    p = tmp_path / "review.csv"
    with p.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "rel", "rep", "t_start", "t_end", "counted", "verdict", "note"])
        for i, v in enumerate(verdicts, 1):
            w.writerow([i, "a.mp4", i, 0, 1, True, v, ""])
    return p


def test_score_review_counts_ok_and_wrong_and_unreviewed(tmp_path):
    score = score_review(_review(tmp_path, ["ok"] * 9 + ["wrong", ""]))

    assert score == {"n": 11, "ok": 9, "wrong": 1, "unreviewed": 1, "accuracy": 0.9}


def test_score_review_refuses_unknown_verdicts(tmp_path):
    with pytest.raises(GCError, match="maybe"):
        score_review(_review(tmp_path, ["ok", "maybe"]))
