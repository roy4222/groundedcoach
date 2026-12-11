"""Pi 量測小工具（brief §6、AC-47／48、ROY-668）：vcgencmd 溫度與節流旗標、/proc 的 CPU 與記憶體、
bench CSV 一列。

沒有 vcgencmd（Mac／桌機）時 read_* 回 None，CLI 印 TBD（D10：沒量到不捏造）。沒有 /proc（Mac）時
CPU、記憶體、核心數一樣是 None／TBD。只用標準庫，不加相依。
用法：python -m groundedcoach.eval.pi_probe temp | throttled | raw | header | row | exec | video-info
- exec --stats S.json -- <指令…>：跑指令、每 0.1 秒讀 /proc/<pid>，結束後把 wall_s、cpu_pct、rss_mb、
  cores、rc 寫進 S.json；結束碼＝指令的結束碼。指令要直接是 python（不要包 uv run），量到的才是它本身。
- video-info <影片> --label L：印代稱、sha256、解析度、fps、幀數、長度；不印路徑與檔名。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BENCH_FIELDS = [
    "video",
    "e2e_fps",
    "pose_ms_p50",
    "pose_ms_p95",
    "temp_before",
    "temp_after",
    "throttled",
    "spinning",
    # ROY-668 步驟 2（只增不改）：後端、模型大小、核心數、程序 CPU %（100＝一核）、記憶體峰值 MB
    "backend",
    "variant",
    "threads",
    "cpu_pct",
    "rss_mb",
]
TBD = "TBD"
PROC = Path("/proc")

_TEMP_RE = re.compile(r"temp=(-?\d+(?:\.\d+)?)")
_THROTTLED_RE = re.compile(r"throttled=(0x[0-9a-fA-F]+)")


def parse_temp(text: str) -> float | None:
    """`temp=55.4'C` → 55.4。"""
    m = _TEMP_RE.search(text)
    return float(m.group(1)) if m else None


def parse_throttled(text: str) -> str | None:
    """`throttled=0x0` → `0x0`。"""
    m = _THROTTLED_RE.search(text)
    return m.group(1) if m else None


def _vcgencmd(*args: str) -> str | None:
    exe = shutil.which("vcgencmd")
    if exe is None:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def raw_output(which: str) -> str | None:
    """vcgencmd 原始 stdout（去尾端換行）；`temp` 或 `throttled`。"""
    out = _vcgencmd("measure_temp" if which == "temp" else "get_throttled")
    return out.strip() if out else None


def read_temp() -> float | None:
    out = _vcgencmd("measure_temp")
    return parse_temp(out) if out else None


def read_throttled() -> str | None:
    out = _vcgencmd("get_throttled")
    return parse_throttled(out) if out else None


# ---- /proc（Linux）：程序的 CPU 時間、記憶體峰值、能用的核心數；整機的 idle ----


def _clk_tck() -> int:
    try:
        return int(os.sysconf("SC_CLK_TCK"))
    except (AttributeError, ValueError, OSError):
        return 100


def read_proc_cpu_sec(
    pid: int, *, proc_root: Path = PROC, clk_tck: int | None = None
) -> float | None:
    """/proc/<pid>/stat 的 utime＋stime（整個程序、所有執行緒），單位秒；讀不到 ⇒ None。"""
    try:
        text = (proc_root / str(pid) / "stat").read_text()
    except OSError:
        return None
    # comm 欄可能含空白或括號：從最後一個 ")" 之後數；之後第 1 欄是 state（全行第 3 欄），
    # utime、stime 是全行第 14、15 欄 ⇒ 這裡的第 12、13 個（0 起算 11、12）
    fields = text[text.rfind(")") + 1 :].split()
    try:
        ticks = int(fields[11]) + int(fields[12])
    except (IndexError, ValueError):
        return None
    return ticks / (clk_tck or _clk_tck())


def _proc_status(pid: int, proc_root: Path) -> dict[str, str]:
    try:
        text = (proc_root / str(pid) / "status").read_text()
    except OSError:
        return {}
    out = {}
    for line in text.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip()] = v.strip()
    return out


def read_proc_rss_peak_mb(pid: int, *, proc_root: Path = PROC) -> float | None:
    """/proc/<pid>/status 的 VmHWM（RSS 峰值），MB；讀不到 ⇒ None。"""
    raw = _proc_status(pid, proc_root).get("VmHWM", "")
    m = re.match(r"(\d+)\s*kB", raw)
    return round(int(m.group(1)) / 1024.0, 1) if m else None


def count_cpu_list(text: str) -> int | None:
    """`0-3,6` → 5；空的或看不懂 ⇒ None。"""
    n = 0
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        try:
            n += (int(hi) - int(lo) + 1) if hi else 1
        except ValueError:
            return None
    return n or None


def read_proc_cores(pid: int, *, proc_root: Path = PROC) -> int | None:
    """/proc/<pid>/status 的 Cpus_allowed_list（taskset 限制後能用的核心數）；讀不到 ⇒ None。"""
    return count_cpu_list(_proc_status(pid, proc_root).get("Cpus_allowed_list", ""))


def read_system_cpu(*, proc_root: Path = PROC) -> tuple[int, int] | None:
    """/proc/stat 第一行 → (總 jiffies, idle＋iowait jiffies)；只加前 8 欄（guest 已含在 user）。"""
    try:
        first = (proc_root / "stat").read_text().splitlines()[0].split()
    except (OSError, IndexError):
        return None
    if not first or first[0] != "cpu":
        return None
    try:
        vals = [int(v) for v in first[1:9]]
    except ValueError:
        return None
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals), idle


def idle_pct(before: tuple[int, int] | None, after: tuple[int, int] | None) -> float | None:
    """兩次 read_system_cpu 之間整機的 idle %（100＝所有核心都閒著）。"""
    if before is None or after is None:
        return None
    total = after[0] - before[0]
    if total <= 0:
        return None
    return round(100.0 * (after[1] - before[1]) / total, 1)


def watch_command(cmd: list[str], *, interval: float = 0.1, proc_root: Path = PROC) -> dict:
    """跑 cmd（stdout／stderr 直接傳出去），每 interval 秒讀它的 /proc；回 wall_s、cpu_pct、rss_mb、cores、rc。

    cpu_pct ＝ 最後一次讀到的 CPU 秒數 ÷ 從啟動到結束的牆鐘秒數 × 100（含 import 與載模型）。
    最後一次讀取最多比結束早 interval 秒，所以 CPU 可能少算最多 interval 秒的量。
    """
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd)
    cpu = rss = cores = None
    while True:
        c = read_proc_cpu_sec(p.pid, proc_root=proc_root)
        if c is not None:  # 程序剛結束、還沒被回收時讀不到：保留上一次的值
            cpu = c
            rss = read_proc_rss_peak_mb(p.pid, proc_root=proc_root) or rss
            cores = read_proc_cores(p.pid, proc_root=proc_root) or cores
        try:
            rc = p.wait(timeout=interval)
            break
        except subprocess.TimeoutExpired:
            continue
    wall = time.perf_counter() - t0

    def f(v):
        return TBD if v is None else v

    return {
        "wall_s": round(wall, 2),
        "cpu_pct": f(round(100.0 * cpu / wall, 1) if cpu is not None and wall > 0 else None),
        "rss_mb": f(rss),
        "cores": f(cores),
        "rc": rc,
    }


def split_pose_name(name: str | None) -> tuple[str | None, str | None]:
    """session.model.pose → (後端, 模型大小)：`mediapipe_full` → (mediapipe, full)。"""
    if not name:
        return None, None
    backend, sep, variant = name.partition("_")
    return backend, (variant if sep and variant else None)


def bench_row(
    video: str,
    session: dict,
    temp_before: float | None,
    temp_after: float | None,
    throttled: str | None,
    spinning: int = 0,
    *,
    stats: dict | None = None,
) -> dict[str, str]:
    """一列 CSV。stats＝watch_command 的結果（沒給 ⇒ CPU、記憶體 TBD）。

    threads：MoveNet＝ORT intra-op 執行緒數（session.model.threads）；MediaPipe 沒有執行緒設定
    （threads 是 None）⇒ 改填程序能用的核心數（taskset 限制後的 Cpus_allowed_list）。
    """
    perf = session.get("perf", {})
    model = session.get("model") or {}
    stats = stats or {}
    backend, variant = split_pose_name(model.get("pose"))

    def f(v) -> str:
        return TBD if v is None or v == "" else str(v)

    threads = model.get("threads")
    if threads is None and stats.get("cores") not in (None, TBD):
        threads = stats.get("cores")
    return {
        "video": video,
        "e2e_fps": f(perf.get("e2e_fps")),
        "pose_ms_p50": f(perf.get("pose_ms_p50")),
        "pose_ms_p95": f(perf.get("pose_ms_p95")),
        "temp_before": f(temp_before),
        "temp_after": f(temp_after),
        "throttled": f(throttled),
        "spinning": str(spinning),
        "backend": f(backend),
        "variant": f(variant),
        "threads": f(threads),
        "cpu_pct": f(stats.get("cpu_pct")),
        "rss_mb": f(stats.get("rss_mb")),
    }


def video_info_line(path: Path, label: str) -> str:
    """代稱、sha256、解析度、fps、幀數、長度；不含路徑與檔名（結果頁只記代稱與雜湊）。"""
    from groundedcoach.vision.video import probe  # 晚一點 import：其他子指令不用載 cv2

    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    info = probe(Path(path))
    return (
        f"label={label} sha256={h.hexdigest()} width={info.width} height={info.height} "
        f"fps={info.fps:.2f} frames={info.n_frames} duration_s={info.duration_sec:.2f}"
    )


def _csv_line(values: list[str]) -> str:
    """一列 CSV；值裡有逗號或引號時照 CSV 規則加引號（一般的值不變）。"""
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(values)
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("temp")
    sub.add_parser("throttled")
    sub.add_parser("header")
    rw = sub.add_parser("raw")
    rw.add_argument("which", choices=["temp", "throttled"])
    r = sub.add_parser("row")
    r.add_argument("--video", required=True)
    r.add_argument("--session", required=True, help="session JSON path")
    r.add_argument("--temp-before", default=TBD)
    r.add_argument("--temp-after", default=TBD)
    r.add_argument("--throttled", default=TBD)
    r.add_argument("--spinning", type=int, default=0)
    r.add_argument("--stats", default=None, help="exec --stats 寫的 JSON（沒給 ⇒ CPU、記憶體 TBD）")
    ex = sub.add_parser("exec")
    ex.add_argument("--stats", required=True, help="寫 wall_s／cpu_pct／rss_mb／cores／rc 的 JSON")
    ex.add_argument("command", nargs=argparse.REMAINDER, help="-- 之後的指令")
    vi = sub.add_parser("video-info")
    vi.add_argument("video")
    vi.add_argument("--label", required=True)
    a = ap.parse_args(argv)

    if a.cmd == "temp":
        t = read_temp()
        print(TBD if t is None else t)
    elif a.cmd == "throttled":
        t = read_throttled()
        print(TBD if t is None else t)
    elif a.cmd == "raw":
        t = raw_output(a.which)
        print(TBD if t is None else t)
    elif a.cmd == "header":
        print(_csv_line(BENCH_FIELDS))
    elif a.cmd == "exec":
        cmd = list(a.command)
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            ap.error("exec: no command after --")
        stats = watch_command(cmd)
        Path(a.stats).write_text(json.dumps(stats) + "\n", encoding="utf-8")
        return int(stats["rc"])
    elif a.cmd == "video-info":
        print(video_info_line(Path(a.video), a.label))
    else:
        session = json.loads(Path(a.session).read_text(encoding="utf-8"))
        stats = json.loads(Path(a.stats).read_text(encoding="utf-8")) if a.stats else None
        row = bench_row(a.video, session, None, None, None, a.spinning, stats=stats)
        row["temp_before"], row["temp_after"], row["throttled"] = (
            a.temp_before,
            a.temp_after,
            a.throttled,
        )
        print(_csv_line([row[k] for k in BENCH_FIELDS]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
