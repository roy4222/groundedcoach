#!/usr/bin/env python3
"""一行重跑缺陷案例 F1–F7 → runs/flaws/<case>/<ts>/；--list 印案例表。

沒 key 又沒 --fake：session.json 先寫好，再 MissingAPIKey、exit 2。
"""

from __future__ import annotations

import argparse
import os
import sys

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.eval.flaw_cases import FLAW_CASES
from groundedcoach.eval.flaw_run import list_table, run_case, with_runs_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", choices=list(FLAW_CASES))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--lang", choices=["zh", "en"], default=None)
    ap.add_argument("--video", default=None, help="override the case default input")
    ap.add_argument("--runs-dir", default=None)
    a = ap.parse_args(argv)
    if a.list:
        print(list_table())
        return 0
    if not a.case:
        ap.error("--case is required (or use --list)")
    settings = with_runs_dir(load_settings(), a.runs_dir)
    try:
        case_dir, cmd = run_case(a.case, settings, fake=a.fake, lang=a.lang, video=a.video)
    except GCError as e:
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    print(f"case dir: {case_dir}")
    print(cmd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
