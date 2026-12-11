#!/usr/bin/env python3
"""X7b（ROY-646）：從上傳到拿到報告，每一段花幾毫秒；印分段表（p50／p95），標出最慢的一段。

  GC_BENCH_LABEL=fixed_clip uv run python scripts/bench_e2e.py --url https://$GC_PUBLIC_HOST \
      --video $GC_BENCH_CLIP --runs 10 --out experiments/X7b_upload_budget/raw/run.json
  uv run python scripts/bench_e2e.py --summarize experiments/X7b_upload_budget/raw/run.json

各段怎麼量（只讀 API，不改任何站）：
  upload   發起端量：送出 POST /api/jobs 到收到 202。
  queue    伺服器事件：upload 的 end 事件到第一站的 start 事件（含連 MCP、載入站）。
  其餘     工作狀態（GET /api/jobs/{id}）每站的 ms，照 STAGE_SEGMENTS 歸段，同段的站相加；
           對不到的站記在 other。parallel 模式同段的站會重疊，相加會比實際牆鐘長。
  persist  另外加上 API 收尾（最後一站 end 到 done 事件：存報告、寫快照），raw 裡另記 finish_ms。
  total    送出到 GET /api/sessions/{sid}/report 回 200；誤差最多一個輪詢間隔（表頭有寫）。
  gap      total 減掉上面各段的和（輪詢誤差、拿報告的時間）。負數＝站有重疊（parallel），
           或 upload 與 queue 重疊：queue 從伺服器的 upload end 起算，upload 算到發起端收到 202，
           兩段重疊「202 回程」那一小段（約半個來回）。

假站（FAKE）：stub 的 MCP 呼叫（tool_calls[].stub 或 mcp_call 事件的 stub）、fixture runner、
合約 mock server（health.runner 是 mock）、fixture 報告／session、報告沒用語言模型（llm_fallback）、
沒跑查核（verified_by 是 null）、fake 姿勢後端或決策模型。FAKE 的那次不算進分段表；全部都 FAKE 時
分段表照算但標 FAKE（不能當證據）。

示範碼從 GC_ENV_FILE（預設 ./.env）或環境變數 GC_DEMO_CODE 讀，帶在 Authorization: Bearer；
不印、不存。網址只記類型（loopback／private-ip／public-ip／public-hostname），影片只記代稱
（GC_BENCH_LABEL）、長度、解析度、sha256；上傳時檔名換成「代稱＋副檔名」。

結束碼：0 每次都拿到報告；1 有一次失敗（HTTP 錯、工作 failed、逾時）；2 用法錯；
3 --require-real 遇到假站（印出原因，停在那一次）。
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import math
import mimetypes
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]

SEGMENTS: tuple[tuple[str, str], ...] = (
    ("upload", "Upload"),
    ("queue", "Queue"),
    ("ingest", "Check & transcode"),
    ("context", "Load profile & standards"),
    ("pose_count", "Pose & rep count"),
    ("judge", "Decision model"),
    ("report", "Write report"),
    ("verify", "Verify"),
    ("persist", "Save"),
)
EXTRA_ROWS: tuple[tuple[str, str], ...] = (
    ("other", "Other stations"),
    ("gap", "Gap (total - sum)"),
    ("total", "Total"),
)
ROW_KEYS = tuple(k for k, _ in SEGMENTS + EXTRA_ROWS)
LABELS = dict(SEGMENTS + EXTRA_ROWS)

# 站名（JobStatus 的 stage id）→ 段。站名照 agents/stations/ 與合約 C1 的建議值；沒列到的進 other。
STAGE_SEGMENTS: dict[str, str] = {
    "ingest": "ingest",
    "normalize": "ingest",
    "transcode": "ingest",
    "probe": "ingest",
    "profile": "context",
    "standards": "context",
    "context": "context",
    "vision": "pose_count",
    "pose": "pose_count",
    "skeleton": "pose_count",
    "count": "pose_count",
    "judge": "judge",
    "coach": "report",
    "report_fallback": "report",
    "verify": "verify",
    "verifier": "verify",
    "persist": "persist",
    "save": "persist",
}
SERVER_UPLOAD_STAGE = "upload"  # 伺服器記的上傳（收到請求到存好檔）；只放進 raw，不進表
FAKE_RUNNERS = ("fixture", "mock")  # D1e 的 fixture runner、合約的 mock server（health.runner）
DONE_STEP = "done"  # API 在工作結束時發的最後一則事件（合約 C1）
LABEL_RE = re.compile(r"^[a-z0-9_]{1,40}$")
DEFAULT_LABEL = "clip"
REQUEST_TIMEOUT_S = 120.0  # 經 Cloudflare 的請求約 125 秒沒回就被切


class UsageError(Exception):
    pass


# ---- 小工具 ----


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def ms_between(start_iso: str, end_iso: str) -> int:
    return round((_parse_iso(end_iso) - _parse_iso(start_iso)).total_seconds() * 1000)


def percentile(values: list[float], q: float) -> float | None:
    """線性內插（同 numpy 預設）；沒有值回 None。"""
    xs = sorted(values)
    if not xs:
        return None
    k = (len(xs) - 1) * q / 100
    lo = math.floor(k)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def target_kind(url: str) -> str:
    """只記網址的類型，不記主機名。"""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "public-hostname"
    if ip.is_loopback:
        return "loopback"
    return "private-ip" if ip.is_private else "public-ip"


def git_commit(repo: Path = REPO_ROOT) -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=repo,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except OSError:
        return "unknown"
    return (sha + ("+dirty" if dirty else "")) if sha else "unknown"


def video_meta(path: Path, label: str) -> dict[str, Any]:
    """代稱、大小、sha256、長度、解析度、fps；讀不到的填 None。不記檔名。"""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    meta: dict[str, Any] = {
        "label": label,
        "bytes": path.stat().st_size,
        "sha256": h.hexdigest(),
        "duration_sec": None,
        "width": None,
        "height": None,
        "fps": None,
    }
    try:
        from groundedcoach.vision.video import probe

        info = probe(path)
    except Exception:  # 讀不到就留 None，結果頁寫 TBD
        return meta
    if info.fps > 0:
        meta.update(
            duration_sec=round(info.duration_sec, 2),
            width=info.width,
            height=info.height,
            fps=round(info.fps, 2),
        )
    return meta


def demo_code() -> str | None:
    """GC_ENV_FILE（預設 ./.env）由 groundedcoach.config 載入；環境變數優先。值不印、不存。"""
    import groundedcoach.config  # noqa: F401  # 載入 GC_ENV_FILE

    return os.environ.get("GC_DEMO_CODE") or None


# ---- 一次的結果 → 各段毫秒、模型、假站 ----


def queue_ms(events: list[dict[str, Any]]) -> int | None:
    """upload 的 end 事件到它之後第一則 start 事件（第一站開始）。"""
    upload_ts = None
    for ev in sorted(events, key=lambda e: e.get("seq") or 0):
        if upload_ts is None:
            if ev.get("step_id") == SERVER_UPLOAD_STAGE and ev.get("phase") == "end":
                upload_ts = ev.get("ts")
        elif ev.get("phase") == "start" and ev.get("ts"):
            return max(0, ms_between(upload_ts, ev["ts"]))
    return None


def finish_ms(events: list[dict[str, Any]]) -> int | None:
    """最後一站的 end 到 done 事件：API 收尾（存報告、寫快照），不屬於任何站，算進存檔。"""
    last_end = None
    for ev in sorted(events, key=lambda e: e.get("seq") or 0):
        if ev.get("step_id") == DONE_STEP and ev.get("phase") == "end":
            return max(0, ms_between(last_end, ev["ts"])) if last_end and ev.get("ts") else None
        if ev.get("phase") == "end" and ev.get("ts"):
            last_end = ev["ts"]
    return None


def split_segments(
    status: dict[str, Any],
    events: list[dict[str, Any]],
    upload_ms: int | None,
    total_ms: int | None,
) -> tuple[dict[str, int | None], list[str]]:
    """回（每段毫秒，進了 other 的站名）。段裡沒有跑過的站就是 None（結果頁寫 TBD）。"""
    seg: dict[str, int | None] = {k: None for k in ROW_KEYS}
    seg["upload"] = upload_ms
    seg["queue"] = queue_ms(events)
    other_ids: list[str] = []
    for stage in status.get("stages") or []:
        sid = stage.get("id")
        if sid == SERVER_UPLOAD_STAGE:
            continue
        key = STAGE_SEGMENTS.get(sid, "other")
        ms = stage.get("ms")
        if stage.get("state") == "skipped" or not isinstance(ms, int | float):
            continue  # 沒跑的站不算：段裡一站都沒跑就是 TBD
        if key == "other":
            other_ids.append(str(sid))
        seg[key] = (seg[key] or 0) + round(ms)
    tail = finish_ms(events)
    if tail is not None:
        seg["persist"] = (seg["persist"] or 0) + tail
    seg["total"] = total_ms
    if total_ms is not None:
        parts = [seg[k] for k, _ in SEGMENTS] + [seg["other"]]
        seg["gap"] = total_ms - sum(v for v in parts if v is not None)
    return seg, other_ids


def judge_models(report: dict[str, Any]) -> list[str]:
    """報告裡實際用到的決策模型：每一下檢查列的 model，加上句子根據的 model。"""
    seen: set[str] = set()

    def add(m: Any) -> None:
        if isinstance(m, str) and m:
            seen.add(m)  # 只有模型名（judge 結果的 model 欄）
        elif isinstance(m, dict) and m.get("model"):
            seen.add(f"{m['model']} ({m.get('provider') or '?'})")

    for rep in report.get("reps") or []:
        for row in rep.get("checks") or []:
            add(row.get("model"))
    for key in ("claims", "removed"):
        for s in report.get(key) or []:
            add((s.get("basis") or {}).get("model"))
    return sorted(seen)


def models_used(report: dict[str, Any] | None, session: dict[str, Any] | None) -> dict[str, str]:
    """姿勢後端與大小（session.model.pose）、決策模型、報告模型。

    報告模型讀 report.meta.model（ROY-727，PM 12/11 定：備援時 null）：
    有值 → 模型 id；null 且 llm_fallback → none (llm_fallback)；沒有這個鍵或對不上 → unknown。
    """
    pose = ((session or {}).get("model") or {}).get("pose") or "unknown"
    if report is None:
        return {"pose": pose, "judge": "unknown", "report": "unknown"}
    judge = " + ".join(judge_models(report)) or "none"
    meta = report.get("meta") or {}
    writer = meta.get("model")
    if not writer:
        writer = "none (llm_fallback)" if meta.get("llm_fallback") else "unknown"
    return {"pose": str(pose), "judge": judge, "report": str(writer)}


def fake_reasons(
    status: dict[str, Any],
    report: dict[str, Any] | None,
    session: dict[str, Any] | None,
    health: dict[str, Any] | None,
    events: list[dict[str, Any]] | None = None,
) -> list[str]:
    """stub 看兩處：工作狀態的 tool_calls[].stub，和 mcp_call 事件的 stub（ROY-727 加，PM 12/11 定）。"""
    reasons: list[str] = []
    runner = (health or {}).get("runner")
    if runner in FAKE_RUNNERS:
        reasons.append(f"runner:{runner}")
    for stage in status.get("stages") or []:
        for call in stage.get("tool_calls") or []:
            if call.get("stub"):
                reasons.append(f"stub:{stage.get('id')}/{call.get('name')}")
    for ev in events or []:
        if ev.get("phase") == "mcp_call" and ev.get("stub") is True:
            reasons.append(f"stub:{ev.get('step_id')}/{ev.get('name')}")
    if report is not None:
        meta = report.get("meta") or {}
        if meta.get("source") == "fixture":
            reasons.append("report:fixture")
        if meta.get("llm_fallback") is True:
            reasons.append("report:llm_fallback")
        if meta.get("verified_by") is None:
            reasons.append("verify:not_run")
        for m in judge_models(report):
            if m.startswith("fake") or m.endswith("(fake)"):
                reasons.append(f"judge:{m.split(' ')[0]}")
    src_type = ((session or {}).get("source") or {}).get("type")
    if src_type in ("fixture", "mock"):
        reasons.append(f"session:{src_type}")
    pose = ((session or {}).get("model") or {}).get("pose") or ""
    if str(pose).startswith("fake"):
        reasons.append(f"pose:{pose}")
    return list(dict.fromkeys(reasons))


# ---- 跑一次 ----


def _error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message[:300]}


def _http_error(resp: httpx.Response, what: str) -> dict[str, str]:
    """只取合約 ErrorResponse 的 code，不帶網址。"""
    code = f"http_{resp.status_code}"
    try:
        body = resp.json()
        code = f"{code}:{body['error']['code']}"
    except Exception:
        pass
    return _error(code, f"{what} returned HTTP {resp.status_code}")


def _get_json(client: httpx.Client, path: str, **kw: Any) -> dict[str, Any] | list | None:
    try:
        resp = client.get(path, **kw)
        return resp.json() if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def run_once(
    client: httpx.Client,
    video: Path,
    *,
    index: int,
    label: str,
    exercise: str,
    user_id: str,
    lang: str,
    consent_cloud: bool,
    poll_s: float,
    timeout_s: float,
    health: dict[str, Any] | None,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run": index,
        "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ok": False,
        "error": None,
        "job_id": None,
        "session_id": None,
        "polls": 0,
        "upload_ms": None,
        "server_upload_ms": None,
        "server_total_ms": None,
        "finish_ms": None,
        "total_ms": None,
        "segments": {k: None for k in ROW_KEYS},
        "other_stages": [],
        "models": models_used(None, None),
        "fake": [],
        "job_status": None,
        "events": [],
        "report_meta": None,
    }
    upload_name = label + video.suffix.lower()
    mime = mimetypes.guess_type(upload_name)[0] or "application/octet-stream"
    t0 = clock()
    try:
        with video.open("rb") as fh:
            resp = client.post(
                "/api/jobs",
                data={
                    "exercise": exercise,
                    "user_id": user_id,
                    "lang": lang,
                    "consent_cloud": "true" if consent_cloud else "false",
                },
                files={"video": (upload_name, fh, mime)},
            )
        t_up = clock()
        if resp.status_code != 202:
            run["error"] = _http_error(resp, "POST /api/jobs")
            return run
        run["upload_ms"] = round((t_up - t0) * 1000)
        job_id = run["job_id"] = resp.json()["job_id"]

        deadline = t0 + timeout_s
        while True:
            resp = client.get(f"/api/jobs/{job_id}")
            run["polls"] += 1
            if resp.status_code != 200:
                run["error"] = _http_error(resp, "GET /api/jobs/{job_id}")
                return run
            status = run["job_status"] = resp.json()
            if status.get("state") in ("done", "failed"):
                break
            if clock() > deadline:
                run["error"] = _error("timeout", f"job not finished after {timeout_s:g}s")
                return run
            sleep(poll_s)

        report = None
        if status["state"] == "done":
            sid = run["session_id"] = status.get("session_id")
            resp = client.get(f"/api/sessions/{sid}/report")
            if resp.status_code == 200:
                run["total_ms"] = round((clock() - t0) * 1000)
                report = resp.json()
            else:
                run["error"] = _http_error(resp, "GET /api/sessions/{sid}/report")
        else:
            err = status.get("error") or {}
            run["error"] = _error(f"job_failed:{err.get('code')}", str(err.get("message") or ""))
    except httpx.HTTPError as exc:
        run["error"] = _error("http_error", type(exc).__name__)
        return run
    except (ValueError, KeyError, TypeError) as exc:  # 回應不是預期的 JSON
        run["error"] = _error("bad_response", type(exc).__name__)
        return run

    # 以下不算進 total：事件原文、session（姿勢後端）
    events = _get_json(client, f"/api/jobs/{job_id}/events", params={"after": 0})
    run["events"] = events if isinstance(events, list) else []
    session = _get_json(client, f"/api/sessions/{run['session_id']}") if report else None
    session = session if isinstance(session, dict) else None

    run["server_total_ms"] = status.get("total_ms")
    run["finish_ms"] = finish_ms(run["events"])
    for stage in status.get("stages") or []:
        if stage.get("id") == SERVER_UPLOAD_STAGE:
            run["server_upload_ms"] = stage.get("ms")
    run["segments"], run["other_stages"] = split_segments(
        status, run["events"], run["upload_ms"], run["total_ms"]
    )
    run["models"] = models_used(report, session)
    run["fake"] = fake_reasons(status, report, session, health, run["events"])
    run["report_meta"] = (report or {}).get("meta")
    run["ok"] = report is not None and run["error"] is None
    return run


# ---- 彙整與輸出 ----


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [r for r in runs if r.get("ok")]
    real = [r for r in ok if not r.get("fake")]
    basis = real or ok
    rows: dict[str, dict[str, Any]] = {}
    for key in ROW_KEYS:
        vals = [r["segments"][key] for r in basis if r["segments"].get(key) is not None]
        rows[key] = {"n": len(vals), "p50": percentile(vals, 50), "p95": percentile(vals, 95)}
    measured = [(rows[k]["p50"], k) for k, _ in SEGMENTS if rows[k]["p50"] is not None]
    return {
        "runs": len(runs),
        "ok": len(ok),
        "fake": len(ok) - len(real),
        "basis": "real" if real else ("fake" if ok else "none"),
        "rows": rows,
        "slowest": max(measured)[1] if measured else None,
    }


def _fmt(v: float | None) -> str:
    return "TBD" if v is None else f"{v:.0f}"


def render(doc: dict[str, Any]) -> str:
    s = doc["summary"]
    v = doc["video"]
    srv = doc.get("server") or {}
    flag = " — ALL RUNS FAKE, not evidence" if s["basis"] == "fake" else ""
    res = f"{v['width']}x{v['height']}" if v.get("width") else "TBD"
    dur = f"{v['duration_sec']} s" if v.get("duration_sec") is not None else "TBD"
    lines = [
        f"# X7b upload-to-report bench: {v['label']}{flag}",
        "",
        f"- runs: {s['runs']} ({s['ok']} ok, {s['fake']} FAKE); table uses "
        f"{'real runs only' if s['basis'] == 'real' else s['basis'] + ' runs'}",
        f"- target: {doc['target']} ({doc['scheme']}), poll interval {doc['poll_s']:g} s, "
        f"exercise {doc['exercise']}",
        f"- video: {dur}, {res}, {v.get('fps') or 'TBD'} fps, {v['bytes']} bytes, "
        f"sha256 {v['sha256'][:16]}…",
        f"- server commit {srv.get('commit') or 'unknown'}, runner {srv.get('runner') or 'unknown'}; "
        f"client commit {doc['client_commit']}; date {doc['date']}",
        "",
        "| Segment | n | p50 (ms) | p95 (ms) | |",
        "|---|---|---|---|---|",
    ]
    for key in ROW_KEYS:
        row = s["rows"][key]
        mark = "**slowest**" if key == s["slowest"] else ""
        if row["n"] == 0 and key not in ("gap", "total"):
            mark = mark or "TBD: no data"
        lines.append(
            f"| {LABELS[key]} | {row['n']} | {_fmt(row['p50'])} | {_fmt(row['p95'])} | {mark} |"
        )

    cols = [k for k, _ in SEGMENTS] + ["other", "total"]
    lines += [
        "",
        "| run | " + " | ".join(cols) + " | pose | decision model | report model | FAKE |",
        "|---" * (len(cols) + 5) + "|",
    ]
    for r in doc["runs"]:
        if not r.get("ok"):
            err = r.get("error") or {}
            lines.append(f"| {r['run']} | failed: {err.get('code')} |" + " |" * (len(cols) + 3))
            continue
        segs = " | ".join(_fmt(r["segments"].get(k)) for k in cols)
        m = r["models"]
        fake = "FAKE: " + ", ".join(r["fake"]) if r["fake"] else ""
        lines.append(
            f"| {r['run']} | {segs} | {m['pose']} | {m['judge']} | {m['report']} | {fake} |"
        )
    others = sorted({sid for r in doc["runs"] for sid in r.get("other_stages") or []})
    if others:
        lines += ["", f"other = stations not mapped to a segment: {', '.join(others)}"]
    lines.append("")
    if s["slowest"]:
        slow_p50 = s["rows"][s["slowest"]]["p50"]
        other_p50 = s["rows"]["other"]["p50"]
        if other_p50 is not None and other_p50 > slow_p50:
            lines.append(
                f"note: other stations p50 {_fmt(other_p50)} ms is above the slowest segment; "
                "map them in STAGE_SEGMENTS before trusting the slowest line"
            )
        tag = " [FAKE]" if s["basis"] == "fake" else ""
        lines.append(
            f"slowest: {s['slowest']} ({LABELS[s['slowest']]}) p50 {_fmt(slow_p50)} ms{tag}"
        )
    else:
        lines.append("slowest: TBD (no finished run)")
    return "\n".join(lines)


def write_raw(path: Path | None, doc: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


# ---- CLI ----


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="X7b: per-segment ms from upload to report; marks the slowest segment."
    )
    p.add_argument("--url", help="API base URL (e.g. https://$GC_PUBLIC_HOST)")
    p.add_argument(
        "--video", type=Path, help="video to upload (only its label/sha256 are recorded)"
    )
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--out", type=Path, help="write raw JSON here (rewritten after every run)")
    p.add_argument("--label", help="video alias; default $GC_BENCH_LABEL or 'clip'")
    p.add_argument("--exercise", default="bicep_curl")
    p.add_argument("--user-id", default="bench_x7b")
    p.add_argument("--lang", default="en", choices=("en", "zh"))
    p.add_argument(
        "--consent-cloud",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="send consent_cloud (default true: measure the cloud-model path)",
    )
    p.add_argument("--poll", type=float, default=0.5, help="poll interval in seconds")
    p.add_argument("--timeout", type=float, default=600.0, help="per-run limit in seconds")
    p.add_argument("--require-real", action="store_true", help="exit 3 at the first FAKE run")
    p.add_argument("--summarize", type=Path, help="re-print the table from a raw JSON; no network")
    args = p.parse_args(argv)
    if args.summarize is None:
        if not args.url or args.video is None:
            raise UsageError("--url and --video are required (or use --summarize)")
        if not args.video.is_file():
            raise UsageError("--video: file not found")
        if args.runs < 1 or args.poll <= 0 or args.timeout <= 0:
            raise UsageError("--runs must be >= 1, --poll and --timeout > 0")
        args.label = args.label or os.environ.get("GC_BENCH_LABEL") or DEFAULT_LABEL
        if not LABEL_RE.match(args.label):
            raise UsageError("label must match ^[a-z0-9_]{1,40}$")
    return args


def make_client(
    url: str, code: str | None, transport: httpx.BaseTransport | None = None
) -> httpx.Client:
    headers = {"Authorization": f"Bearer {code}"} if code else {}
    return httpx.Client(
        base_url=url.rstrip("/"),
        headers=headers,
        timeout=httpx.Timeout(REQUEST_TIMEOUT_S, connect=15.0),
        transport=transport,
    )


def bench(
    args: argparse.Namespace,
    client: httpx.Client,
    *,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    health = _get_json(client, "/api/health")
    health = health if isinstance(health, dict) else None
    doc: dict[str, Any] = {
        "tool": "scripts/bench_e2e.py",
        "date": datetime.now(timezone.utc).date().isoformat(),
        "client_commit": git_commit(),
        "server": {k: (health or {}).get(k) for k in ("commit", "version", "runner")},
        "target": target_kind(args.url),
        "scheme": urlsplit(args.url).scheme,
        "poll_s": args.poll,
        "timeout_s": args.timeout,
        "exercise": args.exercise,
        "consent_cloud": args.consent_cloud,
        "video": video_meta(args.video, args.label),
        "runs": [],
        "summary": None,
    }
    rc = 0
    for i in range(1, args.runs + 1):
        run = run_once(
            client,
            args.video,
            index=i,
            label=args.label,
            exercise=args.exercise,
            user_id=args.user_id,
            lang=args.lang,
            consent_cloud=args.consent_cloud,
            poll_s=args.poll,
            timeout_s=args.timeout,
            health=health,
            clock=clock,
            sleep=sleep,
        )
        doc["runs"].append(run)
        doc["summary"] = summarize(doc["runs"])
        write_raw(args.out, doc)
        state = "ok" if run["ok"] else f"failed ({(run['error'] or {}).get('code')})"
        fake = f" FAKE: {', '.join(run['fake'])}" if run["fake"] else ""
        print(
            f"run {i}/{args.runs}: {state}, total {_fmt(run['total_ms'])} ms{fake}", file=sys.stderr
        )
        if not run["ok"]:
            rc = 1
        if args.require_real and run["fake"]:
            print(render(doc))
            print("stopped: FAKE station(s) found (--require-real)", file=sys.stderr)
            return 3
    print(render(doc))
    return rc


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
    except UsageError as exc:
        print(f"bench_e2e: {exc}", file=sys.stderr)
        return 2
    if args.summarize is not None:
        try:
            doc = json.loads(args.summarize.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"bench_e2e: cannot read raw JSON ({type(exc).__name__})", file=sys.stderr)
            return 2
        doc["summary"] = summarize(doc["runs"])
        print(render(doc))
        return 0
    code = demo_code()
    if code and urlsplit(args.url).scheme != "https" and target_kind(args.url).startswith("public"):
        print(
            "bench_e2e: refusing to send the demo code over plain http to a public host; use https",
            file=sys.stderr,
        )
        return 2
    with make_client(args.url, code) as client:
        return bench(args, client)


if __name__ == "__main__":
    sys.exit(main())
