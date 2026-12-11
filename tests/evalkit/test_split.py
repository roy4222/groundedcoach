"""evalkit.split：依受試者切 train／test，同一個人不能同時出現在兩邊。"""

from __future__ import annotations

from pathlib import Path

import pytest

from groundedcoach.errors import GCError
from groundedcoach.evalkit.manifest import VideoEntry
from groundedcoach.evalkit.split import split_by_subject


def _entries(n_subjects: int) -> list[VideoEntry]:
    out = []
    for s in range(1, n_subjects + 1):
        for ex in ("bicep_curl", "squat"):
            for q in ("good", "bad"):
                for v in ("front", "side", "diagonal"):
                    rel = f"subject_{s}_{ex}_{q}_{v}.mp4"
                    out.append(VideoEntry(str(s), ex, q, v, rel, Path(rel)))
    return out


def test_no_subject_lands_on_both_sides():
    entries = _entries(26)

    split = split_by_subject(entries, test_frac=0.3, seed=609)

    train = {e.subject for e in entries if split[e.subject] == "train"}
    test = {e.subject for e in entries if split[e.subject] == "test"}
    assert train.isdisjoint(test)
    assert train | test == {str(s) for s in range(1, 27)}
    assert len(test) == 8  # round(26 × 0.3)


def test_same_seed_gives_same_split_regardless_of_entry_order():
    entries = _entries(26)

    a = split_by_subject(entries, test_frac=0.3, seed=609)
    b = split_by_subject(list(reversed(entries)), test_frac=0.3, seed=609)

    assert a == b


@pytest.mark.parametrize("frac", [0.0, 1.0, -0.1, 1.5])
def test_test_fraction_must_leave_people_on_both_sides(frac):
    with pytest.raises(GCError, match="test_frac"):
        split_by_subject(_entries(26), test_frac=frac, seed=609)


def test_needs_at_least_two_people():
    with pytest.raises(GCError, match="2"):
        split_by_subject(_entries(1), test_frac=0.3, seed=609)
