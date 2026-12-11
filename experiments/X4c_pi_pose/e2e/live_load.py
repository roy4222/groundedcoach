"""X4c step 2 (ROY-668): live load on THIS host — feed the per-frame core at a fixed rate.

A producer thread decodes the clip (looping it) and hands frames over on the clip's own clock,
`--fps` frames per second (default 15), for `--seconds` (default 120). The consumer — the main
thread — pushes the newest waiting frame into `analysis.FrameProcessor` (the same core the upload
path uses, with the registered observers and gates). A frame that is replaced by a newer one
before the consumer takes it is dropped, as a live stream would drop it. Nothing is queued.

Product venv and product settings: the pose backend comes from GC_POSE_BACKEND /
GC_MEDIAPIPE_MODEL / GC_MOVENET_VARIANT / GC_ORT_THREADS, exactly as `gc analyze`. Core limits
come from the caller (`taskset`); this script only records what it was allowed to use.

Writes one CSV row (LIVE_FIELDS) to --out (header if the file is new) and prints it as
`live: key=value ...`. Video path never written: only --label and the sha256.
CPU and memory come from /proc (self) and /proc/stat (whole machine); temperature and throttling
from groundedcoach.eval.pi_probe. No /proc or vcgencmd (Mac) ⇒ TBD.

  python experiments/X4c_pi_pose/e2e/live_load.py --video V --label fixed_clip \
      --exercise bicep_curl --fps 15 --seconds 120 --out live.csv
The feed rate cannot exceed the clip's own fps (frames are only skipped, never repeated): a
--fps above it is refused (exit 2).
Exit: 0 ran to the end; 1 the feeder, a frame or the final count failed mid-run (the row is
still written, status=error: <where>: <why>); 2 usage or setup error (bad video, --fps above
the clip's fps, backend cannot load).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

LIVE_FIELDS = [
    "run_ts",
    "host",
    "commit",
    "video",
    "video_sha256",
    "exercise",
    "backend",
    "variant",
    "cores",
    "ort_threads",
    "feed_fps",
    "seconds",
    "offered",
    "processed",
    "dropped",
    "drop_pct",
    "processed_fps",
    "lat_ms_p50",
    "lat_ms_p95",
    "pose_ms_p50",
    "pose_ms_p95",
    "proc_cpu_pct",
    "sys_idle_pct",
    "idle_cores",
    "rss_peak_mb",
    "loadavg_before",
    "temp_before",
    "temp_after",
    "throttled_before",
    "throttled_after",
    "reps_counted",
    "min_frames_per_rep",
    "median_frames_per_rep",
    "producer_max_lag_ms",
    "status",
]
TBD = "TBD"


@dataclass
class Item:
    k: int  # stream frame number (0, 1, 2, ... across loops)
    t_sec: float  # stream time: clip time + loop offset (strictly increasing)
    rgb: object
    t_arrive: float  # perf_counter when handed over


@dataclass
class LatestSlot:
    """One-frame mailbox: a new frame replaces an unread one (that one counts as dropped)."""

    cv: threading.Condition = field(default_factory=threading.Condition)
    item: Item | None = None
    closed: bool = False
    offered: int = 0
    dropped: int = 0

    def put(self, item: Item) -> None:
        with self.cv:
            if self.item is not None:
                self.dropped += 1
            self.item = item
            self.offered += 1
            self.cv.notify()

    def take(self) -> Item | None:
        """Newest frame; waits for one. None once closed and empty."""
        with self.cv:
            while self.item is None and not self.closed:
                self.cv.wait()
            item, self.item = self.item, None
            return item

    def close(self) -> None:
        with self.cv:
            self.closed = True
            self.cv.notify_all()


def produce(
    video: Path,
    fps: float,
    seconds: float,
    slot: LatestSlot,
    stop: threading.Event,
    stats: dict,
    frames=None,
    period: float | None = None,
) -> None:
    """Hand frames over on the clip's clock until `seconds` of stream time; loop the clip.

    `frames(video, max_fps)` yields (frame_idx, t_sec, rgb); default = product iter_frames.
    Pacing: frame with stream time t is handed over at start + t (sleep if early). If decoding
    falls behind, the frame goes out late; the worst lateness is producer_max_lag_ms.
    period: the clip's length (frames ÷ fps), added to the stream time at each loop; None ⇒
    last frame time + 1 / fps.
    """
    if frames is None:
        from groundedcoach.vision.video import iter_frames

        def frames(v, max_fps):
            return iter_frames(v, max_fps=max_fps)

    t0 = time.perf_counter()
    offset = 0.0
    k = 0
    max_lag = 0.0
    try:
        while not stop.is_set():
            last_t = None
            for _idx, t, rgb in frames(video, fps):
                st = offset + t
                if st >= seconds or stop.is_set():
                    return
                due = t0 + st
                now = time.perf_counter()
                if now < due:
                    time.sleep(due - now)
                else:
                    max_lag = max(max_lag, now - due)
                slot.put(Item(k, st, rgb, time.perf_counter()))
                k += 1
                last_t = t
            if last_t is None:  # empty clip
                stats["error"] = "no frames decoded"
                return
            offset += period if period else last_t + 1.0 / fps
    except Exception as e:  # noqa: BLE001 — surfaced in the row, not as a traceback
        stats["error"] = f"producer: {type(e).__name__}: {e}"
    finally:
        stats["producer_max_lag_ms"] = round(max_lag * 1000.0, 1)
        stats["wall_s"] = time.perf_counter() - t0
        slot.close()


def frames_per_rep(times: list[float], rows) -> list[int]:
    """Frames the core actually processed inside each counted rep's [t_start, t_end]."""
    out = []
    for r in rows:
        if not r.counted:
            continue
        out.append(sum(1 for t in times if r.t_start <= t <= r.t_end))
    return out


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    vs = sorted(values)
    i = min(len(vs) - 1, max(0, round(q / 100.0 * (len(vs) - 1))))
    return vs[i]


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def host_label() -> str:
    """$GC_BENCH_HOST, else a generic <os>-<arch>; never the real hostname."""
    return os.environ.get("GC_BENCH_HOST") or f"{platform.system().lower()}-{platform.machine()}"


def commit_label() -> str:
    marker = Path(__file__).resolve().parents[3] / ".gc_commit"  # written by deploy/pi/push.sh
    if marker.is_file():
        return marker.read_text().strip()[:7]
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           timeout=10, cwd=Path(__file__).parent)  # fmt: skip
        return r.stdout.strip() or TBD
    except (OSError, subprocess.SubprocessError):
        return TBD


def run(a) -> dict:
    from groundedcoach.analysis import frame_processor as fp
    from groundedcoach.config import load_settings
    from groundedcoach.counting.rules import load_exercise
    from groundedcoach.errors import GCError
    from groundedcoach.eval import pi_probe
    from groundedcoach.pipeline import make_pose_model
    from groundedcoach.vision.video import probe

    info = probe(a.video)
    if info.fps + 0.01 < a.fps:
        raise GCError(
            f"--fps {a.fps:g} is above the clip's {info.fps:.2f} fps (frames are never repeated)"
        )
    settings = load_settings()
    rules = load_exercise(a.exercise, settings.exercises_dir)
    backend = make_pose_model(settings, a.fps)
    model = backend.meta()
    b_name, b_variant = pi_probe.split_pose_name(model.get("pose"))
    pid = os.getpid()
    row: dict = {k: TBD for k in LIVE_FIELDS}
    row.update(
        run_ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        host=host_label(),
        commit=commit_label(),
        video=a.label,
        video_sha256=sha256_of(a.video),
        exercise=a.exercise,
        backend=b_name or TBD,
        variant=b_variant or TBD,
        cores=pi_probe.read_proc_cores(pid) or TBD,
        ort_threads=settings.ort_intra_threads if b_name == "movenet" else "n/a",
        feed_fps=a.fps,
        seconds=a.seconds,
    )
    try:
        with open("/proc/loadavg") as fh:
            row["loadavg_before"] = " ".join(fh.read().split()[:3])
    except OSError:
        pass

    def opt(v):
        return TBD if v is None else v

    row["temp_before"] = opt(pi_probe.read_temp())
    row["throttled_before"] = opt(pi_probe.read_throttled())

    session_id = fp.live_session_id("x4c-live")
    ctx = fp.AnalysisContext(session_id=session_id, exercise=a.exercise, rules=rules,
                             counter_mode="hysteresis", fps=a.fps, settings=settings,
                             source={"type": "live", "path_or_url": None, "license": None})  # fmt: skip
    proc = fp.FrameProcessor(
        a.exercise,
        rules,
        backend,
        "hysteresis",
        fp.load_registered(fp.OBSERVER_REGISTRY, ctx),
        fp.load_registered(fp.GATE_REGISTRY, ctx),
        session_id=session_id,
        exercises_dir=settings.exercises_dir,
    )
    slot, stop, pstats = LatestSlot(), threading.Event(), {}
    lat: list[float] = []
    times: list[float] = []
    cpu0 = pi_probe.read_proc_cpu_sec(pid)
    sys0 = pi_probe.read_system_cpu()
    t0 = time.perf_counter()
    producer = threading.Thread(
        target=produce,
        args=(a.video, a.fps, a.seconds, slot, stop, pstats),
        kwargs={"period": info.n_frames / info.fps if info.fps > 0 else None},
        daemon=True,
    )
    producer.start()
    errors: list[str] = []
    try:
        while True:
            item = slot.take()
            if item is None:
                break
            proc.push(item.rgb, item.k, item.t_sec)
            lat.append((time.perf_counter() - item.t_arrive) * 1000.0)
            times.append(item.t_sec)
    except Exception as e:  # noqa: BLE001 — surfaced in the row (status=error), not as a traceback
        errors.append(f"consumer: {type(e).__name__}: {e}")
    finally:
        stop.set()
        producer.join(timeout=30)
        backend.close()
    wall = time.perf_counter() - t0
    cpu1 = pi_probe.read_proc_cpu_sec(pid)
    sys1 = pi_probe.read_system_cpu()
    res = None
    if not errors:  # after a failed push the processor state is not trusted: no finish, reps TBD
        try:
            res = proc.finish(ctx.source, a.seconds)
        except Exception as e:  # noqa: BLE001 — as above
            errors.append(f"finish: {type(e).__name__}: {e}")
    perf = res.session["perf"] if res else {}
    if "error" in pstats:
        errors.insert(0, pstats["error"])

    processed = len(lat)
    offered = slot.offered
    idle = pi_probe.idle_pct(sys0, sys1)
    ncpu = os.cpu_count() or 0
    fpr = frames_per_rep(times, res.rows) if res else []
    row.update(
        offered=offered,
        processed=processed,
        dropped=offered - processed,
        drop_pct=round(100.0 * (offered - processed) / offered, 2) if offered else TBD,
        processed_fps=round(processed / wall, 2) if wall > 0 else TBD,
        lat_ms_p50=opt(None if not lat else round(statistics.median(lat), 1)),
        lat_ms_p95=opt(None if not lat else round(pct(lat, 95), 1)),
        pose_ms_p50=perf.get("pose_ms_p50", TBD),
        pose_ms_p95=perf.get("pose_ms_p95", TBD),
        proc_cpu_pct=(
            round(100.0 * (cpu1 - cpu0) / wall, 1) if None not in (cpu0, cpu1) and wall else TBD
        ),
        sys_idle_pct=opt(idle),
        idle_cores=round(idle / 100.0 * ncpu, 2) if idle is not None and ncpu else TBD,
        rss_peak_mb=opt(pi_probe.read_proc_rss_peak_mb(pid)),
        temp_after=opt(pi_probe.read_temp()),
        throttled_after=opt(pi_probe.read_throttled()),
        reps_counted=res.session["summary"]["reps_counted"] if res else TBD,
        min_frames_per_rep=min(fpr) if fpr else TBD,
        median_frames_per_rep=statistics.median(fpr) if fpr else TBD,
        producer_max_lag_ms=pstats.get("producer_max_lag_ms", TBD),
        status="ok" if not errors else "error: " + "; ".join(errors).replace(",", ";"),
    )
    return row


def write_row(out: Path, row: dict) -> None:
    new = not out.exists() or out.stat().st_size == 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=LIVE_FIELDS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow(row)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--video", type=Path, required=True)
    ap.add_argument("--label", required=True, help="alias written instead of the path")
    ap.add_argument("--exercise", default="bicep_curl")
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--out", type=Path, default=None, help="CSV to append to")
    a = ap.parse_args(argv)
    if a.fps <= 0 or a.seconds <= 0:
        ap.error("--fps and --seconds must be > 0")
    if not a.video.is_file():
        print(f"live_load: video not found (label={a.label})", file=sys.stderr)
        return 2
    from groundedcoach.errors import GCError

    try:
        row = run(a)
    except GCError as e:
        print(f"live_load: {e}", file=sys.stderr)
        return 2
    if a.out is not None:
        write_row(a.out, row)
    print("live: " + " ".join(f"{k}={row[k]}" for k in LIVE_FIELDS))
    return 0 if row["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
