"""把一支影片當成即時影格送進引擎，和同一支片的離線分析比次數（ROY-627 驗收 6）。

  uv run python -m tests.stream_engine.replay --alias fixed_clip <影片> [--fps 15]

姿勢後端用產品預設（GC_POSE_BACKEND，沒設＝movenet thunder）。影片邊解碼邊送（解碼在另一條執行緒，
先解好幾幀放著），照真實時間間隔每秒 fps 幀。離線跑兩次：整支原始幀率、以及 max_fps=fps（和即時
送進去的是同一批幀，比起訖時間用這個）。結束碼 0＝即時次數等於 --baseline 指的那一種離線
（預設 same＝同一批幀；native＝整支原始幀率。用哪一種當驗收 6 的基準，已在票上問 PM）。
輸出只寫代稱與 sha256，不寫檔名與路徑。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import queue
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import cv2

from groundedcoach.config import load_settings
from groundedcoach.pipeline import analyze_video
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.engine.settings import LiveEngineSettings
from groundedcoach.vision.video import iter_frames
from tests.stream_engine.fakes import FakeLiveContext, Frame
from tests.stream_engine.helpers import FakeReports, no_context, saved_sessions

_END = object()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


async def feed_video(ctx: FakeLiveContext, video: Path, fps: float) -> list[float]:
    """iter_frames(max_fps=fps) 的每一幀，照真實時間間隔送；回每幀比排定晚了幾秒。"""
    q: queue.Queue = queue.Queue(maxsize=8)

    def decode() -> None:
        for _, _, rgb in iter_frames(video, max_fps=fps):
            q.put(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        q.put(_END)

    threading.Thread(target=decode, daemon=True).start()
    late: list[float] = []
    t0 = time.monotonic() + 0.5  # 先讓解碼跑一點
    k = 0
    while True:
        bgr = await asyncio.to_thread(q.get)
        if bgr is _END:
            return late
        due = t0 + k / fps
        delay = due - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        now = time.monotonic()
        late.append(now - due)
        ctx.push(Frame(t_recv=now, t_capture=due, bgr=bgr))
        k += 1


async def live_run(video: Path, fps: float, runs_dir: Path, set_end_sec: float):
    settings = replace(load_settings(), runs_dir=runs_dir)
    engine = LiveCountEngine(
        settings=LiveEngineSettings(set_end_sec=set_end_sec),
        app_settings=settings,
        report_maker=FakeReports(),
        context_loader=no_context,
    )
    ctx = FakeLiveContext()
    task = asyncio.create_task(engine.run(ctx))
    await asyncio.sleep(3.0)  # 等引擎建好姿勢後端（這段時間不送幀）
    late = await feed_video(ctx, video, fps)
    await asyncio.sleep(0.5)
    ctx.close()
    await asyncio.wait_for(task, 120)
    return ctx, late


def _counted(session: dict) -> int:
    return session["summary"]["reps_counted"]


def _rejects(session: dict | None) -> list[str]:
    return [r["reject_reason"] for r in (session or {}).get("reps", []) if not r["counted"]]


def compare(alias: str, video: Path, fps: float = 15.0, set_end_sec: float = 60.0) -> dict:
    video = Path(video)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        base = load_settings()
        native = analyze_video(video, "bicep_curl", settings=replace(base, runs_dir=tmp / "n"))
        same = analyze_video(
            video, "bicep_curl", settings=replace(base, runs_dir=tmp / "s"), max_fps=fps
        )
        ctx, late = asyncio.run(live_run(video, fps, tmp / "live", set_end_sec))
        files = saved_sessions(tmp / "live")
        lives = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    # 片中停超過 set_end_sec 會分成好幾組：次數加總，起訖只和第一組比
    live = lives[0] if lives else None
    live_reps = live["reps"] if live else []
    pairs = list(zip(live_reps, same.session["reps"], strict=False))
    return {
        "alias": alias,
        "sha256": sha256(video),
        "machine": f"{platform.system()} {platform.machine()}",
        "pose": native.session["model"],
        "fps_in": fps,
        "live_sessions": len(lives),
        "live_reps_counted": sum(_counted(x) for x in lives),
        "live_rep_events": len(ctx.of_type("rep_counted")),
        "offline_reps_counted_same_frames": _counted(same.session),
        "offline_reps_counted_native": _counted(native.session),
        "live_rejects": [r for x in lives for r in _rejects(x)],
        "offline_rejects_same_frames": _rejects(same.session),
        "offline_rejects_native": _rejects(native.session),
        "live_rows": len(live_reps),
        "offline_rows_same_frames": len(same.session["reps"]),
        "max_abs_dt_start": max((abs(a["t_start"] - b["t_start"]) for a, b in pairs), default=None),
        "max_abs_dt_end": max((abs(a["t_end"] - b["t_end"]) for a, b in pairs), default=None),
        "received": ctx.received,
        "dropped": ctx.dropped,
        "feed_late_max": round(max(late), 3) if late else None,
        "events": [e["type"] for e in ctx.events if e["type"] != "stats"],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("video", type=Path)
    ap.add_argument("--alias", required=True, help="輸出用的代稱（例：fixed_clip）；不寫檔名")
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--baseline", choices=("same", "native"), default="same")
    args = ap.parse_args(argv)
    out = compare(args.alias, args.video, args.fps)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    key = {"same": "same_frames", "native": "native"}[args.baseline]
    ok = out["live_reps_counted"] == out[f"offline_reps_counted_{key}"]
    print(f"live == offline({args.baseline}): {ok}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
