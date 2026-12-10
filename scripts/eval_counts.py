#!/usr/bin/env python3
"""評估次數：人工標註 vs session（MAE／OBO）。沒標註印 TBD、exit 0（D10）。"""

from __future__ import annotations

import argparse
from pathlib import Path

from groundedcoach.eval.eval_counts import evaluate, format_table, write_csv


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--labels", default="eval/labels/manual_counts.csv")
    ap.add_argument("--runs", default="runs/sessions")
    ap.add_argument("--out", default="runs/eval_counts.csv")
    a = ap.parse_args(argv)
    res = evaluate(Path(a.labels), Path(a.runs))
    if res.rows:
        print(format_table(res.rows))
        write_csv(res.rows, Path(a.out))
    print(res.summary_line())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
