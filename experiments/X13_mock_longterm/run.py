"""X13：mock 資料撐不撐得起每週分析頁（ROY-667 D5b1）。

  uv run python experiments/X13_mock_longterm/run.py [--seed 7] [--weeks 4] [--n 50]

做的事：mockgen 產生 3 位示範使用者 × weeks 週（最後一天＝今天，因為 API 的週範圍跟著今天）
→ 在 127.0.0.1 的隨機埠開真的 API（python -m groundedcoach.api）→ 每位使用者的 sessions、
weekly 各打 n 次量回應時間 → 印 markdown：資料量、每位使用者的每週統計表（API 回的內容）、
回應時間。資料寫在暫存資料夾、跑完刪掉；只停自己開的那個 API 程序。
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import httpx

from groundedcoach.config import REPO_ROOT
from groundedcoach.schema.profile import DEMO_USER_IDS
from groundedcoach.store import mockgen


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cpu() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _commit() -> str:
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
    )
    dirty = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "status", "--porcelain"], capture_output=True, text=True
    ).stdout.strip()
    return out.stdout.strip() + ("+dirty" if dirty else "")


def _start_api(data: Path, port: int, log: Path) -> subprocess.Popen:
    env = {
        **os.environ,
        "GC_DATA_DIR": str(data),
        "GC_RUNS_DIR": str(data),
        "GC_API_PORT": str(port),
        "GC_API_OPEN": "1",
        "GC_API_RUNNER": "orchestrator",
        "GC_API_LOG_LEVEL": "warning",
        "GC_ENV_FILE": os.devnull,
    }
    with open(log, "w", encoding="utf-8") as f:
        proc = subprocess.Popen(
            [sys.executable, "-m", "groundedcoach.api"],
            env=env,
            stdout=f,
            stderr=subprocess.STDOUT,
            cwd=REPO_ROOT,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"api exited rc={proc.returncode}: {log.read_text()}")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    proc.terminate()
    raise SystemExit(f"api did not become healthy: {log.read_text()}")


def _time(client: httpx.Client, path: str, n: int) -> tuple[list[float], dict]:
    body = client.get(path).raise_for_status().json()  # 暖身一次，不計
    ms = []
    for _ in range(n):
        t0 = time.perf_counter()
        r = client.get(path)
        ms.append((time.perf_counter() - t0) * 1000)
        r.raise_for_status()
    return ms, body


def _kb(paths: list[Path]) -> str:
    sizes = [p.stat().st_size / 1024 for p in paths]
    return f"{len(sizes)} files, median {statistics.median(sizes):.1f} KB, max {max(sizes):.1f} KB"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--weeks", type=int, default=4)
    p.add_argument("--n", type=int, default=50, help="每個端點每位使用者量幾次")
    args = p.parse_args()
    if args.n < 2:
        p.error("--n 至少 2（要算 p95）")

    today = date.today()
    tmp = Path(tempfile.mkdtemp(prefix="x13-"))
    data = tmp / "data"
    try:
        summary = mockgen.generate(
            data, users=len(DEMO_USER_IDS), weeks=args.weeks, seed=args.seed, end=today
        )
        port = _free_port()
        proc = _start_api(data, port, tmp / "api.log")
        try:
            results = {}
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
                for u in DEMO_USER_IDS:
                    results[u] = {
                        "sessions": _time(client, f"/api/users/{u}/sessions?limit=200", args.n),
                        "weekly": _time(
                            client, f"/api/users/{u}/weekly?weeks={args.weeks}", args.n
                        ),
                    }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()  # 不留下佔著埠的 API
                proc.wait(timeout=5)

        print(f"## Run {time.strftime('%Y-%m-%d %H:%M %z')}\n")
        print(
            f"- command: `uv run python experiments/X13_mock_longterm/run.py --seed {args.seed} "
            f"--weeks {args.weeks} --n {args.n}`"
        )
        print(f"- mock end date (today): {today.isoformat()}, commit `{_commit()}`")
        print(
            f"- machine: {platform.system()} {platform.machine()}, {_cpu()}, {os.cpu_count()} logical CPUs; "
            f"Python {platform.python_version()}"
        )
        print(f"- tree sha256 of the generated data: `{mockgen.tree_sha256(data)}`")
        print(f"- sessions: {_kb(sorted((data / 'sessions').glob('*.json')))}")
        print(f"- reports: {_kb(sorted(data.glob('users/*/reports/*.json')))}\n")

        print("| user | level | training days | sets | reps |")
        print("|---|---|---|---|---|")
        for s in summary:
            print(f"| {s['user_id']} | {s['level']} | {s['days']} | {s['sets']} | {s['reps']} |")
        print()

        for u in DEMO_USER_IDS:
            print(f"### {u} (mock)\n")
            print(
                "| week_start | sessions | sets | reps | flags / rep | eccentric s | lr diff ° "
                "| top_errors |"
            )
            print("|---|---|---|---|---|---|---|---|")
            for w in results[u]["weekly"][1]["weeks"]:
                flagged = sum(e["count"] for e in w["top_errors"])
                rate = f"{flagged / w['reps']:.2f}" if w["reps"] else "–"
                top = ", ".join(f"{e['rule_id']} {e['count']}" for e in w["top_errors"]) or "–"
                ecc, lr = (w["metrics"][k] for k in ("tempo_eccentric_sec", "lr_diff_deg"))
                print(
                    f"| {w['week_start']} | {w['sessions']} | {w['sets']} | {w['reps']} | {rate} "
                    f"| {'–' if ecc is None else ecc} | {'null' if lr is None else lr} | {top} |"
                )
            print()

        print(f"### API response time (ms, {args.n} calls each after 1 warm-up, keep-alive)\n")
        print("| user | endpoint | rows | median | p95 | max |")
        print("|---|---|---|---|---|---|")
        for u in DEMO_USER_IDS:
            for name, (ms, body) in results[u].items():
                rows = len(body["sessions"] if name == "sessions" else body["weeks"])
                q = statistics.quantiles(ms, n=20)[-1]
                print(
                    f"| {u} | {name} | {rows} | {statistics.median(ms):.1f} | {q:.1f} | {max(ms):.1f} |"
                )
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
