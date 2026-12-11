#!/usr/bin/env python3
"""D1i 步驟 2（ROY-681）缺陷案例重跑器：修前說錯 → 哪一項查核攔下 → 案例檔。

  uv run python scripts/flaw_run.py --list
  uv run python scripts/flaw_run.py --all --fake            沒有金鑰也跑得完（只驗流程，不是證據）
  uv run python scripts/flaw_run.py --all --repeat 3        真跑：寫 docs/verification/cases/<案例>.md
  uv run python scripts/flaw_run.py --case H4 --repeat 3 --lang en

自己啟動 API（隨機埠，只停自己的 PID）；--base-url 改用已在跑的 API（那時 --runs-dir 要和它同一個）。
結束碼：0 流程跑完（真跑 --all 時另要至少 3 案算數）；1 真跑 --all 算數的案例不到 3 個；
2 設定或輸入錯（沒金鑰又沒 --fake、找不到影片、API 起不來、案例內容被守門擋下）。
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import ExitStack
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.eval.flaw_cases import FLAW_CASES
from groundedcoach.eval.flaw_run import (
    CASES_DIR,
    FAKE_ENV,
    ApiClient,
    ApiServer,
    Attempt,
    McpClaimChecker,
    api_env,
    list_table,
    now_stamp,
    rel,
    require_key,
    run_case,
    with_runs_dir,
)

MIN_CASES = 3


def _print_attempt(a: Attempt) -> None:
    mark = "REPRODUCED" if a.reproduced else "not reproduced"
    extra = f" ({a.error or a.note})" if (a.error or a.note) else ""
    print(f"  {a.case_id} run {a.n}: {mark}, {len(a.hits)} hit(s), dir {rel(a.run_dir)}{extra}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--case", choices=list(FLAW_CASES))
    g.add_argument("--all", action="store_true")
    g.add_argument("--list", action="store_true")
    ap.add_argument("--fake", action="store_true", help="fake pose/judge, no LLM key (flow only)")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--lang", choices=["zh", "en"], default="en")
    ap.add_argument(
        "--video", default=None, help="override the case input (relative to GC_VIDEO_DIR)"
    )
    ap.add_argument("--runs-dir", default=None)
    ap.add_argument("--base-url", default=None, help="use a running API instead of starting one")
    ap.add_argument("--cases-dir", default=str(CASES_DIR), help="where real runs write case files")
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds per job")
    a = ap.parse_args(argv)
    if a.list:
        print(list_table())
        return 0
    if not (a.case or a.all):
        ap.error("--case or --all is required (or use --list)")
    if a.repeat < 1:
        ap.error("--repeat must be >= 1")

    if a.fake:
        # 先蓋環境再讀設定：本程序裡的主 MCP server 也用假的，重跑指令也照假的後端寫
        # （晚蓋的話 settings.pose_model 還是預設值，重跑指令會寫成 lightning）
        os.environ.update(FAKE_ENV)
    settings = with_runs_dir(load_settings(), a.runs_dir)
    if a.runs_dir:  # 主 MCP server 在本程序裡讀 GC_RUNS_DIR，要和 API 同一個
        os.environ["GC_RUNS_DIR"] = str(settings.runs_dir)
    cases = list(FLAW_CASES) if a.all else [a.case]
    try:
        if not a.fake:
            require_key(settings)
        settings.runs_dir.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            base = a.base_url
            if base is None:
                env = api_env(
                    {**(FAKE_ENV if a.fake else {}), "GC_RUNS_DIR": str(settings.runs_dir)},
                    drop_keys=a.fake,
                )
                log = settings.runs_dir / "flaws" / "_api" / f"{now_stamp()}.log"
                base = stack.enter_context(ApiServer(env, log))
                print(f"flaw_run: API at {base} (log {rel(log)})")
            api = ApiClient(base, job_timeout_s=a.timeout)
            stack.callback(api.close)
            checker = McpClaimChecker()
            counted = []
            for cid in cases:
                print(f"flaw_run: case {cid} x{a.repeat}{' (fake)' if a.fake else ''}")
                res = run_case(
                    cid,
                    settings,
                    api,
                    checker,
                    fake=a.fake,
                    lang=a.lang,
                    video=a.video,
                    repeat=a.repeat,
                    cases_dir=Path(a.cases_dir),
                    secrets=[settings.api_key],
                    on_attempt=_print_attempt,
                )
                v = res.view
                print(
                    f"  {cid}: reproduced {v.n_reproduced}/{len(v.runs)}, "
                    f"counts={'yes' if v.counted else 'no'}, case file {rel(res.case_file)}"
                )
                print(f"  rerun: {v.rerun}")
                if v.counted:
                    counted.append(cid)
    except GCError as e:
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 2
    if a.fake:
        print("flaw_run: FAKE run: flow only, not evidence; case files stay under runs/")
        return 0
    print(f"flaw_run: counted cases {len(counted)} ({', '.join(counted) or 'none'})")
    if a.all and len(counted) < MIN_CASES:
        print(f"flaw_run: FAIL need at least {MIN_CASES} counted cases", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
