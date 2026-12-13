"""summarize.py 的連跑（規則 6）與 720p（規則 7）：用 repo 裡的原始檔，加上改壞的副本。

uv run pytest experiments/X4c_pi_pose/e2e/test_summarize_soak.py -q
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

RAW = Path(__file__).with_name("raw")
SOAK = "2026-12-11_203241"
RES = "2026-12-11_204353"
_spec = importlib.util.spec_from_file_location(
    "x4c_summarize2", Path(__file__).with_name("summarize.py")
)
summ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(summ)


def _copy(tmp: Path, stamp: str) -> Path:
    for p in RAW.glob(stamp + ".*"):
        shutil.copy(p, tmp / p.name)
    return tmp / stamp


def test_real_soak_holds_rule_6(capsys):
    assert summ.main([str(RAW / SOAK)]) == 0
    out = capsys.readouterr().out
    assert "| 9 | 9 | 0 | 24 | 51.0 / 58.2 | 0x0 |" in out and out.rstrip().count("\n") > 30
    assert "| yes |" in out.split("Every sample")[0]
    assert "`meta.model` = null" in out and "marked stub: none" in out


def test_soak_fails_on_throttling_short_run_or_failed_upload(tmp_path: Path):
    prefix = _copy(tmp_path, SOAK)
    samples = summ._read_csv(prefix.with_name(SOAK + ".soak.csv"))
    jobs = summ._read_csv(prefix.with_name(SOAK + ".soak_jobs.csv"))
    assert summ.soak_verdict(samples, jobs) == (True, "")
    samples[5]["throttled"] = "0x80008"  # 頻率被壓過（現在＋開機以來）
    ok, why = summ.soak_verdict(samples, jobs)
    assert ok is False and "0x80008" in why
    ok, why = summ.soak_verdict(samples[:3], jobs[:2])  # 只跑了 2.5 分鐘
    assert ok is False and "< 10" in why
    jobs[-1] = {**jobs[-1], "state": "timeout", "error_code": "timeout"}
    ok, why = summ.soak_verdict(summ._read_csv(prefix.with_name(SOAK + ".soak.csv")), jobs)
    assert ok is False and "1 upload(s) not done (timeout timeout)" in why
    assert summ.soak_verdict([], []) == (None, "no samples or no uploads")


def test_real_res720_adopts_by_rule_7(capsys):
    assert summ.main([str(RAW / RES)]) == 0
    out = capsys.readouterr().out
    assert "| MediaPipe full | 5 | 4 | -1 | 89.2 | yes |" in out
    assert "`fixed_clip_720p` — 720x1280" in out


def test_res720_rejects_two_rep_gap_or_over_budget(tmp_path: Path):
    prefix = _copy(tmp_path, RES)
    rows = summ._read_csv(prefix.with_name(RES + ".res720.csv"))
    procs = [__import__("json").loads(x) for x in
             prefix.with_name(RES + ".res720.proc.jsonl").read_text().splitlines()]  # fmt: skip
    (v,) = summ.res720_verdicts(rows, procs)
    assert v["ok"] is True and v["diff"] == -1 and v["est"] == 89.2
    procs[1]["reps"] = "3"
    rows[1]["e2e_fps"] = "19.9"  # 1800 / 19.9 = 90.5 s
    (v,) = summ.res720_verdicts(rows, procs)
    assert v["ok"] is False and v["why"] == "reps differ by -2; 90.5 s > 90 s"
    (v,) = summ.res720_verdicts(rows[:1], procs[:1])
    assert v["ok"] is None and v["why"] == "missing a row"
