#!/usr/bin/env python3
"""X4c step 1: pure pose-inference speed of one model on this host (ROY-668).

One run = one (backend, variant, threads, video). Frames are decoded one by one with OpenCV
(single decode thread, outside the timer); only "RGB frame in -> keypoints out" is timed.
No tracking, smoothing, counting or MCP is timed: this is NOT an end-to-end number.

  python experiments/X4c_pi_pose/infer/bench_infer.py --backend movenet --variant thunder \
      --video $GC_BENCH_VIDEO --frames 300 --threads 4

Video: --video, else $GC_BENCH_VIDEO, else GC_BENCH_VIDEO in the private env file
($GC_BENCH_ENV, default <deploy root>/private/bench.env). Output and CSV only carry the label
(--label / $GC_BENCH_LABEL / the env file) and the sha256, never the path.
Host column: $GC_BENCH_HOST, else a generic <os>-<arch> label (never the real hostname).
Threads: movenet = onnxruntime intra-op threads (inter 1, spinning off, same as the product);
mediapipe 1.3.0 has no thread option, so the run re-execs itself under `taskset -c 0-(N-1)`.
Temperature / throttling are read through groundedcoach.eval.pi_probe (call only).
Exit: 0 ok; 2 usage; 3 model/run error; 4 video ended before --frames (status=short).
A row is written for 3 and 4 when --out is given.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import importlib
import math
import os
import platform
import resource
import shutil
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

import cv2
import numpy as np

APP_ROOT = Path(__file__).resolve().parents[3]
DEPLOY_ROOT = Path(os.environ.get("GC_DEPLOY_ROOT", "~/fitness_coach/gc-final")).expanduser()
MODEL_FILES = {
    ("mediapipe", "lite"): "pose_landmarker_lite.task",
    ("mediapipe", "full"): "pose_landmarker_full.task",
    ("mediapipe", "heavy"): "pose_landmarker_heavy.task",
    ("movenet", "lightning"): "115L/model_float32.onnx",
    ("movenet", "thunder"): "115T/model_float32.onnx",
}
# (shoulder, elbow, wrist) left / right
ARMS = {"mediapipe": ((11, 13, 15), (12, 14, 16)), "movenet": ((5, 7, 9), (6, 8, 10))}
MOVENET_TORSO = (5, 6, 11, 12)  # product tracker: torso mean score >= conf_min (0.3)
CONF_MIN = 0.3
TBD = "TBD"
FIELDS = [
    "run_ts",
    "host",
    "commit",
    "versions",
    "role",
    "backend",
    "variant",
    "model_sha8",
    "threads",
    "core_limit",
    "video",
    "video_sha256",
    "video_wh",
    "video_fps",
    "video_frames",
    "warmup",
    "frames",
    "ms_p50",
    "ms_p95",
    "ms_mean",
    "fps",
    "run_ms_p50",
    "detected_pct",
    "reps",
    "cpu_pct",
    "rss_peak_mb",
    "temp_before",
    "temp_after",
    "throttled_before",
    "throttled_after",
    "status",
    "note",
]


# ---------- small pure helpers ----------


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines (optional quotes, $HOME / ~ expanded); missing file -> {}."""
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.removeprefix("export ").strip()
        out[k] = os.path.expanduser(os.path.expandvars(v.strip().strip("'\"")))
    return out


def parse_videos(spec: str) -> dict[str, str]:
    """'label=path,label=path' -> {label: path}."""
    out = {}
    for item in filter(None, (s.strip() for s in spec.split(","))):
        label, _, path = item.partition("=")
        if label and path:
            out[label.strip()] = os.path.expanduser(path.strip())
    return out


def elbow_angle(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> float:
    """Angle ABC in degrees (pixel coordinates)."""
    v1, v2 = a - b, c - b
    n = float(np.linalg.norm(v1) * np.linalg.norm(v2))
    if n == 0.0:
        return float("nan")
    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v1, v2)) / n))))


class CurlCounter:
    """Sanity check only (ticket X4c), not an accuracy result.

    Elbow < 70 deg = top, > 140 deg = bottom, a state needs 3 consecutive frames; the arm with
    the higher min(shoulder, elbow, wrist) visibility is used and must be >= 0.3.
    A rep = bottom -> top.
    """

    def __init__(self, arms, up=70.0, down=140.0, hold=3, vis=CONF_MIN):
        self.arms, self.up, self.down, self.hold, self.vis = arms, up, down, hold, vis
        self.state: str | None = None
        self.pending: str | None = None
        self.n = 0
        self.reps = 0
        self.rep_t: list[float] = []  # clip time (s) of each counted rep

    def push(self, pts: np.ndarray | None, t_sec: float = 0.0) -> None:
        cand = None
        if pts is not None:
            arm = max(self.arms, key=lambda a: min(pts[i, 2] for i in a))
            if min(pts[i, 2] for i in arm) >= self.vis:
                ang = elbow_angle(pts[arm[0], :2], pts[arm[1], :2], pts[arm[2], :2])
                cand = "up" if ang < self.up else "down" if ang > self.down else "mid"
        if cand is None or cand != self.pending:
            self.pending, self.n = cand, (0 if cand is None else 1)
        else:
            self.n += 1
        if cand in ("up", "down") and self.n >= self.hold and cand != self.state:
            if cand == "up" and self.state == "down":
                self.reps += 1
                self.rep_t.append(t_sec)
            self.state = cand


def pct(values: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def fmt(v, nd: int = 1) -> str:
    if v is None:
        return TBD
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


STATUS_RC = {"ok": 0, "error": 3, "short": 4}


def rc_for_status(status: str) -> int:
    """Exit code for a row status; anything but "ok" is non-zero so run_all.sh can't say OK."""
    return STATUS_RC.get(status, 3)


def scrub(msg: str, video: Path, label: str, models_dir: Path | str) -> str:
    """Error text safe to commit: video -> <label>, models dir -> <models>, home -> ~."""
    out = msg.replace(str(video), f"<{label}>").replace(str(models_dir), "<models>")
    out = out.replace(str(DEPLOY_ROOT), "<deploy_root>")
    home = os.path.expanduser("~")
    if home and home != "/":
        out = out.replace(home, "~")
    return out.replace("\n", " ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------- host facts ----------


def probe_module():
    """groundedcoach.eval.pi_probe from this checkout (stdlib only; call, don't change)."""
    src = str(APP_ROOT / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    return importlib.import_module("groundedcoach.eval.pi_probe")


def commit_id() -> str:
    if os.environ.get("GC_COMMIT"):
        return os.environ["GC_COMMIT"][:12]
    try:
        r = subprocess.run(
            ["git", "-C", str(APP_ROOT), "rev-parse", "--short=12", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    f = APP_ROOT / ".gc_commit"
    return f.read_text(encoding="utf-8").strip()[:12] if f.is_file() else "unknown"


def versions() -> str:
    """Installed versions via metadata (no import: keeps mediapipe out of MoveNet's RSS)."""
    out = [f"py={sys.version.split()[0]}", f"cv2={cv2.__version__}"]
    for name, dist in (("mp", "mediapipe"), ("ort", "onnxruntime")):
        try:
            out.append(f"{name}={metadata.version(dist)}")
        except metadata.PackageNotFoundError:
            out.append(f"{name}=n/a")
    return ";".join(out)


def pin_cores(threads: int, allow_exec: bool) -> str:
    """Limit this process to cores 0..threads-1, like `taskset -c` (re-exec under taskset so
    every thread, including ones started at import time, inherits the mask)."""
    if not hasattr(os, "sched_getaffinity"):
        return "taskset:unsupported"
    want = set(range(threads))
    if os.sched_getaffinity(0) != want:
        exe = shutil.which("taskset")
        if allow_exec and exe and not os.environ.get("X4C_PINNED"):
            os.environ["X4C_PINNED"] = "1"
            os.execv(exe, [exe, "-c", f"0-{threads - 1}", sys.executable, *sys.argv])
        os.sched_setaffinity(0, want)
    got = sorted(os.sched_getaffinity(0))
    return f"taskset:{got[0]}-{got[-1]}"


def host_label() -> str:
    """$GC_BENCH_HOST, else a generic `<os>-<arch>` label; never the real hostname (the repo
    goes public and hostnames can carry account names)."""
    return os.environ.get("GC_BENCH_HOST") or f"{platform.system().lower()}-{platform.machine()}"


def rss_peak_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1024 * 1024) if sys.platform == "darwin" else r / 1024


# ---------- backends ----------


class MediaPipeRunner:
    def __init__(self, model: Path):
        import mediapipe as mp

        v = mp.tasks.vision
        opts = v.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(model)),
            running_mode=v.RunningMode.VIDEO,
            num_poses=1,
        )
        self._mp = mp
        self._lm = v.PoseLandmarker.create_from_options(opts)
        self.last_run_ms: float | None = None

    def run(self, rgb: np.ndarray, ts_ms: int):
        img = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        return self._lm.detect_for_video(img, ts_ms)

    def points(self, res, w: int, h: int) -> np.ndarray | None:
        if not res.pose_landmarks:
            return None
        lm = res.pose_landmarks[0]
        return np.array([[p.x * w, p.y * h, p.visibility or 0.0] for p in lm])

    @staticmethod
    def found(pts: np.ndarray | None) -> bool:
        return pts is not None  # a pose was returned

    def close(self) -> None:
        self._lm.close()


class MoveNetRunner:
    """Same session options and letterbox as src/groundedcoach/vision/pose.py (copied: the
    measurement venv does not install the product package)."""

    def __init__(self, model: Path, threads: int):
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._s = ort.InferenceSession(
            str(model), sess_options=so, providers=["CPUExecutionProvider"]
        )
        inp = self._s.get_inputs()[0]
        shape = list(inp.shape)
        if len(shape) == 4 and shape[3] == 3:
            self.layout, self.size = "NHWC", int(shape[1])
        elif len(shape) == 4 and shape[1] == 3:
            self.layout, self.size = "NCHW", int(shape[2])
        else:
            raise RuntimeError(f"unsupported MoveNet input shape {shape}")
        self._name = inp.name
        self.last_run_ms: float | None = None

    def run(self, rgb: np.ndarray, ts_ms: int):
        h, w = rgb.shape[:2]
        s = self.size
        scale = s / max(h, w)
        nw, nh = max(1, min(s, round(w * scale))), max(1, min(s, round(h * scale)))
        px, py = (s - nw) // 2, (s - nh) // 2
        sq = np.zeros((s, s, 3), dtype=np.uint8)
        interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
        sq[py : py + nh, px : px + nw] = cv2.resize(rgb, (nw, nh), interpolation=interp)
        x = sq.astype(np.float32)[None]
        if self.layout == "NCHW":
            x = np.ascontiguousarray(x.transpose(0, 3, 1, 2))
        t0 = time.perf_counter()
        out = self._s.run(None, {self._name: x})[0]
        self.last_run_ms = (time.perf_counter() - t0) * 1000.0
        return np.asarray(out, dtype=np.float32).reshape(17, 3), (nw / w, nh / h, px, py)

    def points(self, res, w: int, h: int) -> np.ndarray | None:
        kp, (sx, sy, px, py) = res  # kp rows: [y, x, score], relative to the square input
        xs = (kp[:, 1] * self.size - px) / sx
        ys = (kp[:, 0] * self.size - py) / sy
        return np.stack([xs, ys, kp[:, 2]], axis=1)

    @staticmethod
    def found(pts: np.ndarray | None) -> bool:
        # product tracker's "trusted person": torso mean score >= conf_min
        return pts is not None and float(pts[list(MOVENET_TORSO), 2].mean()) >= CONF_MIN

    def close(self) -> None:
        pass


# ---------- run ----------


def open_video(path: Path) -> cv2.VideoCapture:
    params = []
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        params = [cv2.CAP_PROP_N_THREADS, 1]  # no decoder threads running during inference
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, params)
    if not cap.isOpened():
        cap = cv2.VideoCapture(str(path))
    return cap


def resolve_video(a) -> tuple[Path | None, str]:
    env = read_env_file(Path(os.environ.get("GC_BENCH_ENV", DEPLOY_ROOT / "private/bench.env")))
    video = a.video or os.environ.get("GC_BENCH_VIDEO") or env.get("GC_BENCH_VIDEO")
    label = a.label or os.environ.get("GC_BENCH_LABEL")
    if video and not label:
        known = parse_videos(os.environ.get("GC_BENCH_VIDEOS") or env.get("GC_BENCH_VIDEOS", ""))
        real = os.path.realpath(os.path.expanduser(video))
        label = next((k for k, p in known.items() if os.path.realpath(p) == real), None)
        if label is None and os.path.realpath(env.get("GC_BENCH_VIDEO", "")) == real:
            label = env.get("GC_BENCH_LABEL")
    return (Path(os.path.expanduser(video)) if video else None), (label or "unlabeled")


def base_row(a, label: str) -> dict[str, str]:
    row = dict.fromkeys(FIELDS, TBD)
    row.update(
        run_ts=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        host=host_label(),
        commit=commit_id(),
        versions=versions(),
        role=a.role,
        backend=a.backend,
        variant=a.variant,
        threads=str(a.threads),
        video=label,
        warmup=str(a.warmup),
        status="ok",
        note="",
    )
    return row


def write_row(out: Path | None, row: dict[str, str]) -> None:
    if out is None:
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    new = not out.exists() or out.stat().st_size == 0
    with open(out, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow(row)


def summary(row: dict[str, str]) -> str:
    keys = [
        "backend",
        "variant",
        "threads",
        "core_limit",
        "video",
        "frames",
        "ms_p50",
        "ms_p95",
        "fps",
        "run_ms_p50",
        "detected_pct",
        "reps",
        "cpu_pct",
        "rss_peak_mb",
        "temp_before",
        "temp_after",
        "throttled_before",
        "throttled_after",
        "status",
    ]
    s = " ".join(f"{k}={row[k]}" for k in keys)
    return s + (f" note={row['note']}" if row["note"] else "")


def measure(a, video: Path, row: dict[str, str], vc_log: Path | None) -> int:
    probe = probe_module()
    model = Path(a.models_dir).expanduser() / MODEL_FILES[(a.backend, a.variant)]
    if a.backend == "movenet":
        row["core_limit"] = f"ort_intra:{a.threads}"

    row["video_sha256"] = sha256_file(video)
    raw_before = (probe.raw_output("temp"), probe.raw_output("throttled"))
    t_before = probe.parse_temp(raw_before[0]) if raw_before[0] else None
    row["temp_before"] = fmt(t_before)
    row["throttled_before"] = probe.parse_throttled(raw_before[1] or "") or TBD

    if not model.is_file():
        raise RuntimeError(f"model file missing: {MODEL_FILES[(a.backend, a.variant)]}")
    row["model_sha8"] = sha256_file(model)[:8]
    runner = MediaPipeRunner(model) if a.backend == "mediapipe" else MoveNetRunner(model, a.threads)

    cap = open_video(video)
    if not cap.isOpened():
        raise RuntimeError("cannot open video")
    fps_src = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    row["video_wh"] = f"{w}x{h}"
    row["video_fps"] = f"{fps_src:.2f}"
    row["video_frames"] = str(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))

    counter = CurlCounter(ARMS[a.backend])
    total = a.warmup + a.frames if a.frames > 0 else None
    ms: list[float] = []
    run_ms: list[float] = []
    found = 0
    cpu = wall = 0.0
    i, last_ts = 0, -1
    try:
        while total is None or i < total:
            ok, bgr = cap.read()
            if not ok:
                break
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            ts = max(last_ts + 1, round(i * 1000.0 / fps_src))
            last_ts = ts
            c0, t0 = time.process_time(), time.perf_counter()
            res = runner.run(rgb, ts)
            t1, c1 = time.perf_counter(), time.process_time()
            pts = runner.points(res, w, h)
            counter.push(pts, i / fps_src)
            if i >= a.warmup:
                ms.append((t1 - t0) * 1000.0)
                if runner.last_run_ms is not None:
                    run_ms.append(runner.last_run_ms)
                found += int(runner.found(pts))
                wall += t1 - t0
                cpu += c1 - c0
            i += 1
    finally:
        cap.release()
        runner.close()

    raw_after = (probe.raw_output("temp"), probe.raw_output("throttled"))
    t_after = probe.parse_temp(raw_after[0]) if raw_after[0] else None
    row["temp_after"] = fmt(t_after)
    row["throttled_after"] = probe.parse_throttled(raw_after[1] or "") or TBD
    if vc_log is not None:
        with open(vc_log, "a", encoding="utf-8") as f:
            f.write(
                f"== {row['run_ts']} {a.role} {a.backend}:{a.variant} threads={a.threads} "
                f"video={row['video']}\n"
                f"before measure_temp: {raw_before[0] or TBD}\n"
                f"before get_throttled: {raw_before[1] or TBD}\n"
                f"after measure_temp: {raw_after[0] or TBD}\n"
                f"after get_throttled: {raw_after[1] or TBD}\n"
            )

    n = len(ms)
    row["frames"] = str(n)
    if n == 0:
        row["status"] = "error"
        row["note"] = f"no timed frames (decoded {i}, warmup {a.warmup})"
        return 3
    mean = sum(ms) / n
    row.update(
        ms_p50=fmt(pct(ms, 50), 2),
        ms_p95=fmt(pct(ms, 95), 2),
        ms_mean=fmt(mean, 2),
        fps=fmt(1000.0 / mean, 2),
        run_ms_p50=fmt(pct(run_ms, 50), 2) if run_ms else "n/a",
        detected_pct=fmt(100.0 * found / n, 1),
        reps=str(counter.reps),
        cpu_pct=fmt(100.0 * cpu / wall if wall > 0 else None, 0),
        rss_peak_mb=fmt(rss_peak_mb(), 0),
    )
    if a.frames > 0 and n < a.frames:
        row["status"] = "short"
        row["note"] = f"video ended after {n} timed frames (asked {a.frames})"
    elif a.frames == 0:  # whole clip: say when each counted rep happened
        row["note"] = "rep_t_s=" + "/".join(f"{t:.1f}" for t in counter.rep_t)
    return rc_for_status(row["status"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--backend", required=True, choices=["mediapipe", "movenet"])
    ap.add_argument("--variant", required=True, choices=sorted({v for _, v in MODEL_FILES}))
    ap.add_argument("--video", nargs="?", const=None, default=None, help="default $GC_BENCH_VIDEO")
    ap.add_argument("--label", default=None, help="video alias written to output")
    ap.add_argument("--frames", type=int, default=300, help="timed frames; 0 = to end of video")
    ap.add_argument("--warmup", type=int, default=30)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument(
        "--models-dir", default=os.environ.get("GC_BENCH_MODELS", str(DEPLOY_ROOT / "models"))
    )
    ap.add_argument("--role", default="adhoc", help="required / reference / sanity / adhoc")
    ap.add_argument("--out", type=Path, default=None, help="append one CSV row here")
    ap.add_argument("--vcgencmd-log", type=Path, default=None, help="append raw vcgencmd here")
    ap.add_argument("--fail", default=None, help="write a TBD row with this reason; no run")
    a = ap.parse_args(argv)
    if (a.backend, a.variant) not in MODEL_FILES:
        ap.error(f"no model for {a.backend}:{a.variant}")
    if a.threads < 1 or a.threads > (os.cpu_count() or 1):
        ap.error(f"--threads must be 1..{os.cpu_count()}")

    video, label = resolve_video(a)
    if a.fail is not None:
        row = base_row(a, label)
        row.update(status="error", note=a.fail, frames="0")
        write_row(a.out, row)
        print(summary(row))
        return 0
    core_limit = pin_cores(a.threads, argv is None) if a.backend == "mediapipe" else None
    row = base_row(a, label)
    if core_limit:
        row["core_limit"] = core_limit
    if video is None:
        ap.error("no video: pass --video or set GC_BENCH_VIDEO (or the private bench.env)")
    if not video.is_file():
        print(f"bench_infer: video not found (label={label})", file=sys.stderr)
        return 2

    try:
        rc = measure(a, video, row, a.vcgencmd_log)
    except Exception as e:  # noqa: BLE001 - recorded as a TBD row, never hidden
        msg = scrub(f"{type(e).__name__}: {e}", video, label, Path(a.models_dir).expanduser())
        row.update(status="error", note=msg[:300])
        rc = 3
    write_row(a.out, row)
    print(summary(row))
    return rc


if __name__ == "__main__":
    sys.exit(main())
