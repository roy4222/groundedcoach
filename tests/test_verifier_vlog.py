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
    append_row(p, _row())  # header 判斷在鎖外：父程序先建檔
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
