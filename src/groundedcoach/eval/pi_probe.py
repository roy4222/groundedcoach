"""Pi 量測小工具（brief §6、AC-47／48、ROY-668）：vcgencmd 溫度與節流旗標、/proc 的 CPU 與記憶體、
bench CSV 一列。

沒有 vcgencmd（Mac／桌機）時 read_* 回 None，CLI 印 TBD（D10：沒量到不捏造）。沒有 /proc（Mac）時
CPU、記憶體、核心數一樣是 None／TBD。只用標準庫，不加相依。
用法：python -m groundedcoach.eval.pi_probe temp | throttled | raw | header | row | exec | video-info | soak
- exec --stats S.json -- <指令…>：跑指令、每 0.1 秒讀 /proc/<pid>，結束後把 wall_s、cpu_pct、rss_mb、
  cores、rc 寫進 S.json；結束碼＝指令的結束碼。指令要直接是 python（不要包 uv run），量到的才是它本身。
- video-info <影片> --label L：印代稱、sha256、解析度、fps、幀數、長度；不印路徑與檔名。
- soak --url U --video V --exercise E --minutes M …：連跑（經本機 API 反覆上傳到報告），每 30 秒記
  溫度、get_throttled 和後端程序樹的 CPU／記憶體；結束碼 0＝跑滿 M 分鐘且每支都 done，1＝有失敗或
  連不上，2＝後端沒起來。示範碼只從 GC_BENCH_API_KEY 讀（不走參數，免得出現在 ps）。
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


def _stat_fields(pid: int, proc_root: Path) -> list[str] | None:
    """/proc/<pid>/stat 在 comm 之後的欄位（第 0 個是 state、1 是 ppid、11–14 是 u/s/cu/cs time）。"""
    try:
        text = (proc_root / str(pid) / "stat").read_text()
    except OSError:
        return None
    return text[text.rfind(")") + 1 :].split()


def read_tree(root_pid: int, *, proc_root: Path = PROC, clk_tck: int | None = None) -> dict | None:
    """root_pid 和它現在所有的子孫程序：CPU 秒數、目前 RSS MB（VmRSS 加總）、程序數。

    CPU 秒數＝每個成員的 utime＋stime＋cutime＋cstime：已結束、被回收的子程序算在父程序的
    cutime／cstime，活著的算自己的，所以不重複。root 不存在 ⇒ None。
    """
    if _stat_fields(root_pid, proc_root) is None:
        return None
    children: dict[int, list[int]] = {}
    try:
        entries = [d for d in proc_root.iterdir() if d.name.isdigit()]
    except OSError:
        return None
    for d in entries:
        f = _stat_fields(int(d.name), proc_root)
        try:
            children.setdefault(int(f[1]), []).append(int(d.name))  # type: ignore[index]
        except (TypeError, IndexError, ValueError):
            continue
    ticks, rss_kb, members, stack = 0, 0, 0, [root_pid]
    while stack:
        pid = stack.pop()
        f = _stat_fields(pid, proc_root)
        if f is None:
            continue
        members += 1
        try:
            ticks += sum(int(f[i]) for i in (11, 12, 13, 14))
        except (IndexError, ValueError):
            pass
        m = re.match(r"(\d+)\s*kB", _proc_status(pid, proc_root).get("VmRSS", ""))
        rss_kb += int(m.group(1)) if m else 0
        stack.extend(children.get(pid, []))
    return {
        "cpu_sec": ticks / (clk_tck or _clk_tck()),
        "rss_mb": round(rss_kb / 1024.0, 1),
        "procs": members,
    }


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


# ---- 連跑（ROY-668 步驟 2）：經本機 API 反覆上傳同一支影片，每 interval 秒記溫度與降頻 ----

SOAK_SAMPLE_FIELDS = [
    "t_s", "utc", "temp_c", "throttled", "backend_cpu_pct", "backend_rss_mb", "backend_procs",
    "machine_idle_pct", "loadavg", "jobs_done", "jobs_failed", "job_running",
]  # fmt: skip
SOAK_JOB_FIELDS = [
    "job", "start_s", "end_s", "wall_s", "state", "total_ms", "error_code", "pose", "reps",
    "report_model", "stub_calls", "stages_ms",
]  # fmt: skip
SOAK_USER_ID = "x4c_soak"


def encode_multipart(
    fields: dict[str, str], file_field: str, data: bytes, filename: str = "clip.mp4"
) -> tuple[str, bytes]:
    """multipart/form-data（標準庫沒有）；回 (Content-Type, body)。檔名固定，不送原檔名。"""
    boundary = "gc-" + os.urandom(12).hex()
    out = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items()
    ]
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
        f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
    )
    out += [head.encode(), data, f"\r\n--{boundary}--\r\n".encode()]
    return f"multipart/form-data; boundary={boundary}", b"".join(out)


class ApiClient:
    """本機 API（urllib，不加相依）。key＝示範碼（Authorization: Bearer），不印、不寫檔。

    連不上（URLError、OSError）直接拋出，由呼叫端決定停不停。
    """

    def __init__(self, base_url: str, key: str | None = None, timeout: float = 60.0):
        self.base, self.key, self.timeout = base_url.rstrip("/"), key, timeout

    def request(
        self, method: str, path: str, body: bytes | None = None, content_type: str | None = None
    ) -> tuple[int, dict | None]:
        import urllib.error
        import urllib.request

        req = urllib.request.Request(self.base + path, data=body, method=method)
        if content_type:
            req.add_header("Content-Type", content_type)
        if self.key:
            req.add_header("Authorization", f"Bearer {self.key}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            return status, None


def _error_code(status: int, body: dict | None) -> str:
    err = (body or {}).get("error")
    code = err.get("code") if isinstance(err, dict) else None
    return f"http_{status}" + (f":{code}" if code else "")


def soak_job(client: ApiClient, ctype: str, body: bytes, *, poll_every: float,
             job_timeout: float, clock=time.monotonic, sleep=time.sleep) -> dict:  # fmt: skip
    """上傳一次、輪詢到 done／failed（或逾時），回一列 SOAK_JOB_FIELDS 的內容（時間欄除外）。

    回 {"state": "rate_limited"} 表示被限流（429），呼叫端等一下再送，不算一次；
    state="rejected"＝上傳本身被拒（不是 202，例如要示範碼）：再送也一樣，呼叫端該停。
    state="lost"＝查 job 回 4xx（429 以外，例如 404：後端重開或丟了這支），不用等到逾時。
    """
    code, resp = client.request("POST", "/api/jobs", body, ctype)
    if code == 429:
        return {"state": "rate_limited"}
    if code != 202 or not resp or "job_id" not in resp:
        return {"state": "rejected", "error_code": _error_code(code, resp)}
    job_id, deadline, errors = resp["job_id"], clock() + job_timeout, 0
    while True:
        try:  # 分析把 Pi 吃滿時，偶爾一次查詢慢或斷線不算後端掛了；連續 5 次才拋出
            code, st = client.request("GET", f"/api/jobs/{job_id}")
            errors = 0
        except OSError:
            errors += 1
            if errors >= 5:
                raise
            code, st = 0, None
        if code == 200 and st and st.get("state") in ("done", "failed"):
            break
        if 400 <= code < 500 and code != 429:
            return {"state": "lost", "error_code": _error_code(code, st)}
        if clock() > deadline:
            return {"state": "timeout", "error_code": "timeout"}
        sleep(poll_every)
    stages = st.get("stages") or []
    rec = {
        "state": st["state"],
        "total_ms": st.get("total_ms"),
        "error_code": (st.get("error") or {}).get("code") or "",
        "stub_calls": "|".join(
            f"{s.get('id')}:{c.get('name')}" for s in stages for c in s.get("tool_calls") or []
            if c.get("stub")
        ) or "none",
        "stages_ms": "|".join(f"{s.get('id')}:{s.get('ms')}" for s in stages),
    }  # fmt: skip
    sid = st.get("session_id")
    if st["state"] == "done" and sid:
        code, session = client.request("GET", f"/api/sessions/{sid}")
        if code == 200 and session:
            rec["pose"] = (session.get("model") or {}).get("pose")
            rec["reps"] = (session.get("summary") or {}).get("reps_counted")
        code, report = client.request("GET", f"/api/sessions/{sid}/report")
        if code == 200 and report:
            model = (report.get("meta") or {}).get("model")
            rec["report_model"] = "null" if model is None else model
    return rec


class _Sampler:
    """每 interval 秒呼叫一次 take（另一條執行緒）；stop() 後再補最後一筆。"""

    def __init__(self, interval: float, take):
        import threading

        self.interval, self.take = interval, take
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self.stopped.wait(self.interval):
            self.take()

    def start(self) -> None:
        self.take()
        self.thread.start()

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join()
        self.take()


def run_soak(
    client: ApiClient,
    video: Path,
    *,
    exercise: str,
    minutes: float,
    interval: float,
    samples_path: Path,
    jobs_path: Path,
    raw_path: Path,
    pid: int | None = None,
    user_id: str = SOAK_USER_ID,
    poll_every: float = 2.0,
    job_timeout: float = 900.0,
    max_failures_in_row: int = 3,
    proc_root: Path = PROC,
    clock=time.monotonic,
) -> dict:
    """一次一支、跑完才送下一支，送到滿 minutes 分鐘為止（最後一支跑完才停，所以總長 ≥ minutes）。

    另一條執行緒每 interval 秒記一筆：溫度、get_throttled（原文另寫 raw_path）、後端程序樹
    （pid 和子孫）的 CPU %／RSS、整機 idle %、loadavg、已完成幾支。每筆、每支都立刻寫檔。
    連不上 API、上傳被拒、某支逾時或查不到、或連續 max_failures_in_row 支失敗 ⇒ 立刻停（ok=False）。
    被限流（429）不算一支、等一下再送，次數寫在 stop 後面（rate_limited xN）。回摘要 dict。
    """
    import threading
    from datetime import datetime, timezone

    ctype, body = encode_multipart({"exercise": exercise, "user_id": user_id}, "video",
                                   video.read_bytes())  # fmt: skip
    lock = threading.Lock()
    counts = {"done": 0, "failed": 0, "running": ""}
    temps: list[float] = []
    throttled_seen: set[str] = set()
    t0 = clock()
    prev = {"t": None, "cpu": None, "sys": read_system_cpu(proc_root=proc_root)}
    sf = samples_path.open("w", encoding="utf-8", newline="")
    jf = jobs_path.open("w", encoding="utf-8", newline="")
    rf = raw_path.open("w", encoding="utf-8")
    sw, jw = csv.writer(sf, lineterminator="\n"), csv.writer(jf, lineterminator="\n")
    sw.writerow(SOAK_SAMPLE_FIELDS)
    jw.writerow(SOAK_JOB_FIELDS)
    sf.flush()
    jf.flush()

    def f(v) -> str:
        return TBD if v is None or v == "" else str(v)

    def take() -> None:
        t = clock() - t0
        r_temp, r_th = raw_output("temp"), raw_output("throttled")
        temp = parse_temp(r_temp) if r_temp else None
        th = parse_throttled(r_th) if r_th else None
        tree = read_tree(pid, proc_root=proc_root) if pid else None
        cpu_pct = None
        if tree and prev["cpu"] is not None and t > prev["t"]:
            cpu_pct = round(100.0 * (tree["cpu_sec"] - prev["cpu"]) / (t - prev["t"]), 1)
        sys_now = read_system_cpu(proc_root=proc_root)
        idle = idle_pct(prev["sys"], sys_now)
        prev.update(t=t, cpu=tree["cpu_sec"] if tree else None, sys=sys_now)
        try:
            load = " ".join((proc_root / "loadavg").read_text().split()[:3])
        except OSError:
            load = None
        with lock:
            if temp is not None:
                temps.append(temp)
            if th is not None:
                throttled_seen.add(th)
            row = [round(t, 1), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), temp, th,
                   cpu_pct, tree and tree["rss_mb"], tree and tree["procs"], idle, load,
                   counts["done"], counts["failed"], counts["running"]]  # fmt: skip
            sw.writerow([f(v) for v in row])
            sf.flush()
            rf.write(f"t_s={row[0]} measure_temp: {f(r_temp)} | get_throttled: {f(r_th)}\n")
            rf.flush()

    sampler = _Sampler(interval, take)
    sampler.start()
    n, ok, stop_reason, failed_in_row, limited = 0, True, "minutes reached", 0, 0
    try:
        while clock() - t0 < minutes * 60:
            start = clock() - t0
            with lock:
                counts["running"] = str(n + 1)
            try:
                rec = soak_job(client, ctype, body, poll_every=poll_every,
                               job_timeout=job_timeout, clock=clock)  # fmt: skip
            except OSError as e:  # URLError 是 OSError：後端不見了 ⇒ 停
                ok, stop_reason = False, f"api unreachable: {type(e).__name__}"
                break
            if rec["state"] == "rate_limited":
                limited += 1
                time.sleep(min(15.0, interval))
                continue
            n += 1
            end = clock() - t0
            with lock:
                counts["done" if rec["state"] == "done" else "failed"] += 1
                counts["running"] = ""
            failed_in_row = 0 if rec["state"] == "done" else failed_in_row + 1
            if rec["state"] != "done":
                ok = False
            jw.writerow([f(v) for v in [n, round(start, 1), round(end, 1), round(end - start, 1),
                         rec.get("state"), rec.get("total_ms"), rec.get("error_code"),
                         rec.get("pose"), rec.get("reps"), rec.get("report_model"),
                         rec.get("stub_calls"), rec.get("stages_ms")]])  # fmt: skip
            jf.flush()
            # 上傳被拒、或連續失敗：再送只會一直堆失敗的 job（每支都存一份影片），停下來回報。
            # 逾時：那支還在後端跑，再送一支就變兩支同時跑（違反一次一支），也停。
            # 查不到（lost）：後端重開或丟了 job，連跑已經不連續，也停。
            halt = rec["state"] in ("rejected", "timeout", "lost")
            if halt or failed_in_row >= max_failures_in_row:
                ok, stop_reason = False, f"stopped: {rec['state']} {rec.get('error_code') or ''}"
                stop_reason = stop_reason.strip()
                break
    finally:
        with lock:
            counts["running"] = ""
        sampler.stop()
        sf.close()
        jf.close()
        rf.close()
    elapsed = clock() - t0
    if n == 0 or elapsed < minutes * 60:
        ok = False
    if limited:  # 被限流的次數不寫進 jobs 檔（不算一支），寫在這裡才看得到
        stop_reason += f"; rate_limited x{limited}"
    return {
        "ok": ok,
        "minutes": round(elapsed / 60.0, 2),
        "jobs": n,
        "done": counts["done"],
        "failed": counts["failed"],
        "temp_max": max(temps) if temps else TBD,
        "throttled": ",".join(sorted(throttled_seen)) or TBD,
        "stop": stop_reason,
    }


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
    so = sub.add_parser(
        "soak", help="連跑：經本機 API 反覆上傳同一支影片（示範碼讀 GC_BENCH_API_KEY）"
    )
    so.add_argument("--url", required=True, help="API 根網址，例 http://127.0.0.1:8080")
    so.add_argument("--video", required=True)
    so.add_argument("--exercise", required=True)
    so.add_argument("--minutes", type=float, required=True)
    so.add_argument("--interval", type=float, default=30.0, help="幾秒記一筆（預設 30）")
    so.add_argument("--pid", type=int, default=None, help="後端程序 pid（沒給 ⇒ CPU／記憶體 TBD）")
    so.add_argument("--user-id", default=SOAK_USER_ID)
    so.add_argument("--job-timeout", type=float, default=900.0)
    so.add_argument("--poll", type=float, default=2.0)
    so.add_argument("--samples", required=True, help="每 interval 秒一列的 CSV")
    so.add_argument("--jobs", required=True, help="每支上傳一列的 CSV")
    so.add_argument("--raw", required=True, help="vcgencmd 原始輸出")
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
    elif a.cmd == "soak":
        if a.minutes <= 0 or a.interval <= 0:
            ap.error("soak: --minutes and --interval must be > 0")
        client = ApiClient(a.url, os.environ.get("GC_BENCH_API_KEY") or None)
        try:
            code, health = client.request("GET", "/api/health")
        except OSError as e:
            code, health = f"unreachable ({type(e).__name__})", None
        if code != 200:
            print(f"soak: backend health is {code}, not 200; start it first", file=sys.stderr)
            return 2
        # 後端跑的是哪一版、哪種 runner（health 另有 hostname：不印，結果頁不寫真實主機名）
        h = health or {}
        print(f"soak: backend commit={h.get('commit', TBD)} runner={h.get('runner', TBD)}")
        res = run_soak(client, Path(a.video), exercise=a.exercise, minutes=a.minutes,
                       interval=a.interval, samples_path=Path(a.samples), jobs_path=Path(a.jobs),
                       raw_path=Path(a.raw), pid=a.pid, user_id=a.user_id, poll_every=a.poll,
                       job_timeout=a.job_timeout)  # fmt: skip
        print("soak: " + " ".join(f"{k}={v}" for k, v in res.items()))
        return 0 if res["ok"] else 1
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
