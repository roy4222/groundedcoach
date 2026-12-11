"""AC-40：Verification Log CSV（header、引號、缺欄、跨程序 append）。"""

from __future__ import annotations

import subprocess
import sys

import pandas as pd
import pytest

from groundedcoach.errors import GCError
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.vlog import append_row, read_rows


def _row(i: int = 0, **kw) -> dict:
    r = {k: f"{k}-{i}" for k in VLOG_FIELDS}
    r["verdict"] = "contradicted"
    r.update(kw)
    return r


def test_first_append_writes_header(tmp_path):
    p = tmp_path / "runs" / "verification_log.csv"
    append_row(p, _row())
    lines = p.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(VLOG_FIELDS)
    assert lines[1].startswith("log_id-0,")
    assert len(lines) == 2
    append_row(p, _row(1))
    assert len(p.read_text(encoding="utf-8").splitlines()) == 3


def test_quotes_commas_newlines_roundtrip(tmp_path):
    p = tmp_path / "v.csv"
    verbatim = 'You did 5 reps, "great"!\n第二行，還有逗號'
    append_row(p, _row(llm_output_verbatim=verbatim, planned_fix=None))
    df = pd.read_csv(p, dtype=str, keep_default_na=False)
    assert list(df.columns) == list(VLOG_FIELDS)
    assert df.loc[0, "llm_output_verbatim"] == verbatim
    rows = read_rows(p)
    assert rows[0]["llm_output_verbatim"] == verbatim
    assert rows[0]["planned_fix"] == ""


def test_missing_field_lists_names_file_unchanged(tmp_path):
    p = tmp_path / "v.csv"
    append_row(p, _row())
    before = p.read_bytes()
    bad = _row(1)
    del bad["evidence_file"]
    del bad["severity"]
    with pytest.raises(GCError) as ei:
        append_row(p, bad)
    assert "evidence_file" in str(ei.value) and "severity" in str(ei.value)
    assert p.read_bytes() == before


def test_missing_field_new_file_not_created(tmp_path):
    p = tmp_path / "v.csv"
    bad = _row()
    del bad["evidence_file"]
    with pytest.raises(GCError, match="evidence_file"):
        append_row(p, bad)
    assert not p.exists()


_CHILD = """
import sys
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.vlog import append_row
tag = sys.argv[2]
for i in range(50):
    row = {k: f"{tag}-{i}" for k in VLOG_FIELDS}
    row["llm_output_verbatim"] = f"{tag}, rep {i}"
    append_row(sys.argv[1], row)
"""


def test_two_processes_append_concurrently(tmp_path):
    p = tmp_path / "v.csv"
    append_row(p, _row())
    procs = [subprocess.Popen([sys.executable, "-c", _CHILD, str(p), tag]) for tag in "ab"]
    assert [pr.wait(timeout=60) for pr in procs] == [0, 0]
    assert len(p.read_text(encoding="utf-8").splitlines()) == 102
    rows = read_rows(p)
    assert len(rows) == 101
    assert sorted(r["log_id"] for r in rows[1:]) == sorted(
        f"{t}-{i}" for t in "ab" for i in range(50)
    )
    assert all(
        r["llm_output_verbatim"] == f"{r['log_id'][0]}, rep {r['log_id'][2:]}" for r in rows[1:]
    )


_NEW_FILE_CHILD = """
import sys, time
from pathlib import Path
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.verifier.vlog import append_row
folder, tag, start, n = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), int(sys.argv[4])
for i in range(n):
    time.sleep(max(0.0, start + i * 0.02 - time.time()))  # 兩個程序同一刻寫同一個新檔
    append_row(folder / f"new-{i}.csv", {k: f"{tag}-{i}" for k in VLOG_FIELDS})
"""


def test_two_processes_create_new_file_header_once(tmp_path):
    """D6b3：多個工作同時寫新的紀錄檔，表頭只有一列（header 判斷在鎖內）。"""
    import time

    n = 150
    start = f"{time.time() + 1.5:.3f}"
    procs = [
        subprocess.Popen([sys.executable, "-c", _NEW_FILE_CHILD, str(tmp_path), tag, start, str(n)])
        for tag in "ab"
    ]
    assert [pr.wait(timeout=60) for pr in procs] == [0, 0]
    header = ",".join(VLOG_FIELDS)
    dup = []
    for i in range(n):
        lines = (tmp_path / f"new-{i}.csv").read_text(encoding="utf-8").splitlines()
        assert len(lines) - lines.count(header) == 2, i
        if lines.count(header) != 1 or lines[0] != header:
            dup.append(i)
    assert dup == [], f"表頭重複或不在第一列的檔：{dup}"
