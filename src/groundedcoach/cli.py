"""`gc` 指令（spec §6.5、§9）：analyze／coach／baseline／rules。

退出碼：0 成功；2 使用錯誤（缺 key、找不到檔、未知動作）；1 其他例外。
錯誤只印一行 `<例外類別名>: <訊息>`，不印 traceback（GC_DEBUG=1 才印）。
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from groundedcoach.config import Settings, load_settings
from groundedcoach.counting.calibration import load_calibration
from groundedcoach.counting.rules import exercise_rules_path, load_exercise
from groundedcoach.counting.session import read_session
from groundedcoach.errors import GCError
from groundedcoach.llm.baseline import baseline_coach
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.client import LLMResult, make_client
from groundedcoach.llm.system1 import naive_coach
from groundedcoach.pipeline import analyze_video, make_pose_model
from groundedcoach.vision.calibration import load_backend_calibration
from groundedcoach.vision.pose import SPINNING_KEY, make_session_options
from groundedcoach.vision.video import probe

T = TypeVar("T")


class UsageError(Exception):
    """包住「找不到檔／未知動作／缺 key」這類 GCError ⇒ 退出碼 2；印的仍是原例外類別名。"""

    def __init__(self, err: GCError):
        super().__init__(str(err))
        self.err = err


def _usage(fn: Callable[..., T], *args, **kw) -> T:
    """參數解析階段（規則檔、影片、模型、session、key）的 GCError 一律算使用錯誤。"""
    try:
        return fn(*args, **kw)
    except GCError as e:
        raise UsageError(e) from e


def _settings(args) -> Settings:
    s = load_settings()
    if getattr(args, "runs_dir", None):
        s = dataclasses.replace(s, runs_dir=Path(args.runs_dir).expanduser())
    return s


def _client(settings: Settings, fake: bool):
    logger = CallLogger(settings.runs_dir / "llm_calls.jsonl", settings)
    return _usage(make_client, settings, fake=fake, logger=logger)


def _print_llm(res: LLMResult) -> None:
    print(res.text)
    tokens = res.usage.prompt_tokens + res.usage.completion_tokens
    print(f"tokens={tokens} cost_usd={res.cost_usd:.6f} latency_ms={res.latency_ms:.1f}")


def ort_config_line(settings: Settings) -> str:
    so = make_session_options(settings)
    return (
        f"ort: intra_op_num_threads={so.intra_op_num_threads} "
        f"inter_op_num_threads={so.inter_op_num_threads} "
        f"{SPINNING_KEY}={so.get_session_config_entry(SPINNING_KEY)}"
    )


def cmd_analyze(args) -> int:
    settings = _settings(args)
    if args.print_ort_config:
        print(ort_config_line(settings), flush=True)  # 印完繼續
    rules = _usage(load_exercise, args.exercise, settings.exercises_dir)  # 固定順序：先規則檔
    _usage(load_calibration, rules, settings.exercises_dir)  # 和它的校正紀錄（ROY-714）
    _usage(load_backend_calibration)  # 姿勢後端的校正檔（conf_min；ROY-714）
    info = _usage(probe, Path(args.video))  # 再影片
    pose_model = _usage(make_pose_model, settings, info.fps)
    res = analyze_video(
        Path(args.video),
        args.exercise,
        settings=settings,
        counter_mode=args.counter,
        pose_model=pose_model,
        max_fps=args.max_fps,
        dump_poses=args.dump_poses,
    )
    if args.json:
        print(json.dumps(res.session, ensure_ascii=False, indent=2))
        return 0
    s, perf = res.session["summary"], res.session["perf"]
    print(
        f"reps_counted={s['reps_counted']} reps_rejected={s['reps_rejected']} "
        f"view={s['dominant_view']} e2e_fps={perf['e2e_fps']}"
    )
    print(f"json: {res.json_path}")
    print(f"csv: {res.csv_path}")
    if res.poses_csv is not None:
        print(f"poses: {res.poses_csv}")
    return 0


def _resolve_session(ref: str, settings: Settings) -> dict:
    p = Path(ref).expanduser()
    if p.is_file():
        return read_session(p)
    by_id = settings.runs_dir / "sessions" / f"{ref}.json"
    if by_id.is_file():
        return read_session(by_id)
    raise GCError(f"session not found: {ref} (looked in {p} and {by_id}; set GC_RUNS_DIR)")


def cmd_coach(args) -> int:
    settings = _settings(args)
    session = _usage(_resolve_session, args.session, settings)
    client = _client(settings, args.fake)
    _print_llm(naive_coach(session, args.lang or settings.lang, client))
    return 0


def cmd_baseline(args) -> int:
    settings = _settings(args)
    _usage(load_exercise, args.exercise, settings.exercises_dir)
    _usage(probe, Path(args.video))
    client = _client(settings, args.fake)
    lang = args.lang or settings.lang
    _print_llm(baseline_coach(Path(args.video), args.exercise, lang, client, args.n_frames))
    return 0


def cmd_rules(args) -> int:
    settings = _settings(args)
    _usage(load_exercise, args.exercise, settings.exercises_dir)
    path = exercise_rules_path(args.exercise, settings.exercises_dir)
    print(path.read_text(encoding="utf-8"))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gc", description="GroundedCoach")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name: str, fn, help_: str) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--runs-dir", help="override GC_RUNS_DIR")
        sp.set_defaults(func=fn)
        return sp

    a = add("analyze", cmd_analyze, "video → session JSON + rep table CSV")
    a.add_argument("video")
    a.add_argument("--exercise", required=True)  # 不用 choices：錯誤要走 GCError
    a.add_argument("--counter", choices=["hysteresis", "single_threshold"], default="hysteresis")
    a.add_argument("--source", choices=["file"], default="file")  # camera 留位置，不實作
    a.add_argument("--max-fps", type=float, default=None)
    a.add_argument("--dump-poses", action="store_true")
    a.add_argument("--print-ort-config", action="store_true")
    a.add_argument("--json", action="store_true", help="print the whole session JSON")

    c = add("coach", cmd_coach, "System 1 naive coach on a session")
    c.add_argument("--session", required=True, help="session JSON path or session_id")
    c.add_argument("--lang", choices=["zh", "en"], default=None)
    c.add_argument("--fake", action="store_true")

    b = add("baseline", cmd_baseline, "Baseline: raw frames → LLM (uploads frames)")
    b.add_argument("video")
    b.add_argument("--exercise", required=True)
    b.add_argument("--lang", choices=["zh", "en"], default=None)
    b.add_argument("--fake", action="store_true")
    b.add_argument("--n-frames", type=int, default=8)

    r = add("rules", cmd_rules, "print an exercise rules file")
    r.add_argument("exercise")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except UsageError as e:
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"{type(e.err).__name__}: {e.err}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 — CLI 邊界：一行訊息，不印 traceback
        if os.environ.get("GC_DEBUG") == "1":
            raise
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
