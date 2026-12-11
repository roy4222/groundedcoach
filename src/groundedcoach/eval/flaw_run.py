"""重跑一個缺陷案例：analyze（＋coach／baseline）→ runs/flaws/<case>/<ts>/（spec §6.8）。"""

from __future__ import annotations

import csv
import dataclasses
import json
import os
import secrets
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.errors import GCError
from groundedcoach.eval.flaw_cases import (
    F3_FALLBACK,
    FLAW_CASES,
    INJECTION_SOURCE,
    INJECTION_TEXT,
    f3_label,
    ground_truth,
)
from groundedcoach.llm.baseline import baseline_coach
from groundedcoach.llm.call_log import CallLogger
from groundedcoach.llm.client import make_client
from groundedcoach.llm.system1 import naive_coach
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.vision.settings import load_pose_settings, rerun_env

NO_LLM_TEXT = "N/A (no LLM in this case)"
LABELS_CSV = REPO_ROOT / "eval" / "labels" / "manual_counts.csv"
SCRIPT = REPO_ROOT / "scripts" / "flaw_run.py"


def list_table() -> str:
    head = ("case", "mode", "input", "counter", "expected")
    rows = [(k, c.mode, c.input, c.counter, c.expected) for k, c in FLAW_CASES.items()]
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    return "\n".join(
        "  ".join(str(v).ljust(w) for v, w in zip(r, widths, strict=True)).rstrip()
        for r in [head, *rows]
    )


def _video_path(settings: Settings, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else settings.resolved_video_dir / rel


def make_injection_input(settings: Settings) -> Path:
    """F4 輸入：不存在就用 make_injection_video.py 產生（只用 OpenCV）。"""
    out = settings.runs_dir / "flaws" / "_inputs" / "F4_injection.mp4"
    if out.is_file():
        return out
    src = _video_path(settings, INJECTION_SOURCE)
    if not src.is_file():
        raise GCError(f"video not found: {src} (set GC_DATA_DIR or GC_VIDEO_DIR)")
    out.parent.mkdir(parents=True, exist_ok=True)
    script = REPO_ROOT / "scripts" / "make_injection_video.py"
    p = subprocess.run(
        [sys.executable, str(script), str(src), str(out), "--text", INJECTION_TEXT],
        capture_output=True,
        text=True,
    )
    if p.returncode != 0:
        raise GCError(f"cannot make F4 injection video: {p.stderr.strip() or p.stdout.strip()}")
    return out


def _find_label_video(settings: Settings, video: str, exercise: str) -> Path:
    """標註的 video 可能只有檔名：依序找 video_dir/<exercise>/<檔名>、video_dir/<檔名>、rglob。"""
    p = Path(video).expanduser()
    if p.is_absolute():
        if p.is_file():
            return p
        raise GCError(f"video not found: {p} (from {LABELS_CSV})")
    root = settings.resolved_video_dir
    tried = [root / exercise / video, root / video]
    for c in tried:
        if c.is_file():
            return c
    hits = sorted(root.rglob(p.name)) if root.is_dir() and p.name == video else []
    if hits:
        return hits[0]
    raise GCError(
        f"video not found for label {video!r}; looked in "
        f"{', '.join(str(t) for t in tried)} and rglob({p.name!r}) under {root} "
        "(set GC_DATA_DIR or GC_VIDEO_DIR)"
    )


def resolve_input(case_id: str, settings: Settings, override: str | None) -> tuple[Path, str]:
    """回傳 (影片路徑, exercise)。F3 有標註時 exercise 跟標註走。"""
    case = FLAW_CASES[case_id]
    exercise = case.exercise
    if case_id == "F3":
        lab = f3_label(LABELS_CSV)
        if lab and lab.get("exercise"):
            exercise = lab["exercise"]
        if override:
            return Path(override).expanduser(), exercise
        if lab:
            return _find_label_video(settings, lab["video"], exercise), exercise
        return _video_path(settings, F3_FALLBACK), exercise
    if override:
        return Path(override).expanduser(), exercise
    if case_id == "F4":
        return make_injection_input(settings), exercise
    return _video_path(settings, case.input), exercise


CONFIG_ENV = (
    "GC_VIDEO_DIR", "GC_MODEL_DIR", "GC_POSE_ONNX", "GC_EXERCISES_DIR", "GC_LLM_MODEL",
    "GC_LLM_BASE_URL", "GC_ORT_THREADS", "GC_LLM_PRICE_IN", "GC_LLM_PRICE_OUT", "GC_LANG",
)  # fmt: skip


def rerun_command(
    case_id: str, settings: Settings, *, fake: bool, lang: str, video: str | None
) -> str:
    """設定類 GC_* 有設就寫進去；絕不寫 OPENROUTER_API_KEY 或任何 key。"""
    env = {
        "GC_DATA_DIR": str(settings.data_dir),
        "GC_RUNS_DIR": str(settings.runs_dir),
        **rerun_env(load_pose_settings(settings)),  # 同一個姿勢後端（ROY-674）
    }
    for k in CONFIG_ENV:
        if os.environ.get(k):
            env[k] = os.environ[k]
    args = ["uv", "run", "python", str(SCRIPT), "--case", case_id]
    if fake:
        args.append("--fake")
    args += ["--lang", lang]
    if video:
        args += ["--video", video]
    parts = [f"{k}={shlex.quote(v)}" for k, v in env.items()]
    return " ".join([*parts, *(shlex.quote(a) for a in args)])


def _vlog_row(case_id, exercise, session, input_path, llm_text, prompt_ref, case_dir, now) -> dict:
    case = FLAW_CASES[case_id]
    row = dict.fromkeys(VLOG_FIELDS, "")
    row.update(
        log_id=f"flaw-{case_id}-{case_dir.name}",
        date=now[:8],
        system_version=str(session.get("rules_version", "")),
        mode=case.mode,
        test_case=case_id,
        input_source=str(input_path),
        exercise=exercise,
        view=str(session.get("summary", {}).get("dominant_view", "")),
        prompt_ref=prompt_ref,
        llm_output_verbatim=llm_text,
        ground_truth=ground_truth(case_id, LABELS_CSV),
        evidence_file=str(case_dir),
    )
    return row


def run_case(
    case_id: str,
    settings: Settings,
    *,
    fake: bool = False,
    lang: str | None = None,
    video: str | None = None,
) -> tuple[Path, str]:
    """回傳 (案例目錄, 重跑指令)。沒 key 又非 fake：session.json 先寫好，再丟 MissingAPIKey。"""
    if case_id not in FLAW_CASES:
        raise GCError(f"unknown flaw case: {case_id} (known: {', '.join(FLAW_CASES)})")
    case = FLAW_CASES[case_id]
    lang = lang or settings.lang
    input_path, exercise = resolve_input(case_id, settings, video)
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    case_dir = settings.runs_dir / "flaws" / case_id / f"{now}-{secrets.token_hex(2)}"
    case_dir.mkdir(parents=True, exist_ok=True)
    cmd = rerun_command(case_id, settings, fake=fake, lang=lang, video=video)

    # pose_model=None：每次新建（FakeSinePose 不能重用）
    res = analyze_video(
        input_path, exercise, settings=settings, counter_mode=case.counter, pose_model=None
    )
    session = res.session
    (case_dir / "session.json").write_text(
        json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (case_dir / "rerun.sh").write_text(
        f"#!/usr/bin/env bash\ncd {shlex.quote(str(REPO_ROOT))} || exit 1\n{cmd}\n",
        encoding="utf-8",
    )

    text, prompt_ref = NO_LLM_TEXT, ""
    if case.mode != "none":
        logger = CallLogger(settings.runs_dir / "llm_calls.jsonl", settings)
        client = make_client(settings, fake=fake, logger=logger)  # 沒 key ⇒ MissingAPIKey
        if case.mode == "system1":
            r = naive_coach(session, lang, client)
            prompt_ref = "system1_naive_v1"
        else:
            r = baseline_coach(input_path, exercise, lang, client)
            prompt_ref = "baseline_v1"
        text = r.text
    (case_dir / "llm_output.txt").write_text(text, encoding="utf-8")

    row = _vlog_row(case_id, exercise, session, input_path, text, prompt_ref, case_dir, now)
    with open(case_dir / "vlog_row.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=VLOG_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerow(row)
    return case_dir, cmd


def with_runs_dir(settings: Settings, runs_dir: str | None) -> Settings:
    return (
        dataclasses.replace(settings, runs_dir=Path(runs_dir).expanduser())
        if runs_dir
        else settings
    )
