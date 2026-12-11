"""依受試者切 train／test：同一個人的所有影片都在同一邊（避免同一人資料外洩到測試集）。"""

from __future__ import annotations

import random

from groundedcoach.errors import GCError
from groundedcoach.evalkit.manifest import VideoEntry

DEFAULT_TEST_FRAC = 0.3
DEFAULT_SEED = 609


def split_by_subject(
    entries: list[VideoEntry], *, test_frac: float = DEFAULT_TEST_FRAC, seed: int = DEFAULT_SEED
) -> dict[str, str]:
    """subject → "train"／"test"。同一組 (受試者, seed, test_frac) 永遠切出同一份。"""
    if not 0.0 < test_frac < 1.0:
        raise GCError(f"test_frac 要在 0 和 1 之間（不含），收到 {test_frac}")
    subjects = sorted({e.subject for e in entries}, key=int)
    if len(subjects) < 2:
        raise GCError(f"至少要 2 個受試者才能切 train／test，只有 {len(subjects)} 個")
    n_test = min(max(1, round(len(subjects) * test_frac)), len(subjects) - 1)
    shuffled = subjects[:]
    random.Random(seed).shuffle(shuffled)
    test = set(shuffled[:n_test])
    return {s: ("test" if s in test else "train") for s in subjects}
