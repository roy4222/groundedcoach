#!/usr/bin/env python3
"""程式當手機（ROY-630 X6b）：照固定解析度、幀率送畫面給即時後端，讀 probe_echo 算延遲。

後端要開探針引擎：`GC_LIVE_ENGINE=groundedcoach.stream.probe.engine`（見 stream/probe/engine.py）。
每一幀最上面畫時間碼（本機 time.monotonic 的毫秒數），後端解出來原樣回傳，來回時間用本機時鐘算，
兩台不必對時。

  uv run python scripts/live_replay.py --url $GC_BASE --transport webrtc --width 640 --height 480 \\
      --fps 15 --seconds 60 --clock [--codec h264|vp8] [--out raw.json]
  uv run python scripts/live_replay.py --table experiments/X6b_live_loopback/raw/*.json

- 示範碼從環境變數 GC_DEMO_CODE 讀（不放命令列，免得進 shell 歷史）。
- 收幀數、丟幀數讀 D7b1 的場次狀態（GET /api/live/sessions/{live_id}，每秒一次）。
- 後端程序的 CPU：probe_echo 的 cpu_s（後端讀自己的 /proc/self/stat），第一則到最後一則之間平均。
- 結束碼：0 有收到 probe_echo；1 連不上、被拒或一則 probe_echo 都沒有；2 參數錯。
最後一行印成結果表的一列（Markdown），--out 另存完整 JSON。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime as dt
import json
import os
import platform
import sys
import time
from fractions import Fraction
from importlib import metadata
from pathlib import Path

import cv2
import httpx
import numpy as np

from groundedcoach.stream.probe.clock import COLS, MODULUS, stamp_clock

JPEG_QUALITY = 70  # WebSocket 模式每幀的 JPEG 品質，和診斷頁（0.7）一樣
DRAIN_SEC = 1.5  # 停止送之後再等多久收回還在路上的 probe_echo
CONNECT_TIMEOUT_SEC = 30  # 建好連線（WebRTC 的 ICE＋DTLS）最多等多久；計時從連上才開始
TABLE_HEADER = (
    "| run | transport | codec | size | target fps | sent fps | received fps | p50 ms | p95 ms "
    "| dropped | lost | backend CPU % | unreadable |\n"
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|"
)


def now_ms() -> int:
    return int(time.monotonic() * 1000) % MODULUS


def rtt_ms(t_encoded: int, now: int) -> int:
    return (now - t_encoded) % MODULUS


def percentile(xs: list[float], p: float) -> float | None:
    """最近秩（和診斷頁同一個算法）：排序後第 floor(p/100 × n) 個。"""
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(p / 100 * len(s)))]


def summarize(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0, "p50": None, "p95": None, "min": None, "max": None, "mean": None}
    return {
        "n": len(xs),
        "p50": percentile(xs, 50),
        "p95": percentile(xs, 95),
        "min": min(xs),
        "max": max(xs),
        "mean": round(sum(xs) / len(xs), 2),
    }


class FrameSource:
    """合成畫面（--clock）或循環播放影片（--video），每次取幀時才把時間碼畫上去。"""

    def __init__(self, width: int, height: int, video: Path | None = None) -> None:
        self.width, self.height = width, height
        self.cap = None
        if video is not None:
            self.cap = cv2.VideoCapture(str(video))
            if not self.cap.isOpened():
                raise SystemExit(f"live_replay: cannot open video {video}")

    def frame(self, i: int) -> np.ndarray:
        if self.cap is not None:
            ok, img = self.cap.read()
            if not ok:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, img = self.cap.read()
            if not ok:
                raise SystemExit("live_replay: video has no frames")
            img = cv2.resize(img, (self.width, self.height), interpolation=cv2.INTER_AREA)
        else:  # 會動的畫面，編碼器不能只送「沒變」
            img = np.empty((self.height, self.width, 3), np.uint8)
            img[:] = ((i * 3) % 200 + 30, 90, (i * 5) % 200 + 30)
            x = int((i * 7) % max(1, self.width - 120))
            cv2.putText(img, f"#{i}", (x, self.height * 2 // 3), 0, 2.0, (255, 255, 255), 3)
        return stamp_clock(img, now_ms())


class Recorder:
    """收下行事件：probe_echo 記來回時間，其他事件只記數量（closed、error 另記內容）。"""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.created = self.start = time.monotonic()
        self.until = self.start + seconds
        self.stopped: float | None = None  # 停止送的時間（提早斷線時比 until 早）
        self.sent = 0
        self.echoes: list[dict] = []
        self.unreadable = 0
        self.events: dict[str, int] = {}
        self.closed: str | None = None
        self.errors: list[str] = []

    def on_event(self, text: str | bytes) -> None:
        try:
            ev = json.loads(text)
        except ValueError:
            return
        kind = ev.get("type")
        self.events[kind] = self.events.get(kind, 0) + 1
        if kind == "probe_echo":
            if ev.get("t_encoded") is None:
                self.unreadable += 1
                return
            self.echoes.append(
                {**ev, "rtt_ms": rtt_ms(ev["t_encoded"], now_ms()), "at": time.monotonic()}
            )
        elif kind == "closed":
            self.closed = ev.get("reason")
        elif kind == "error":
            self.errors.append(f"{ev.get('code')}: {ev.get('message', '')}"[:200])

    def begin(self) -> None:
        """連線好了、開始送：從這裡起算 seconds 秒。"""
        self.start = time.monotonic()
        self.until = self.start + self.seconds

    def per_minute_p95(self) -> list[float | None]:
        minutes: dict[int, list[float]] = {}
        for e in self.echoes:
            minutes.setdefault(int((e["at"] - self.start) // 60), []).append(e["rtt_ms"])
        return [percentile(minutes.get(m, []), 95) for m in range(max(minutes, default=-1) + 1)]

    def cpu_pct(self) -> float | None:
        with_cpu = [e for e in self.echoes if e.get("cpu_s") is not None]
        if len(with_cpu) < 2 or with_cpu[-1]["t_done"] <= with_cpu[0]["t_done"]:
            return None
        a, b = with_cpu[0], with_cpu[-1]
        return round((b["cpu_s"] - a["cpu_s"]) / (b["t_done"] - a["t_done"]) * 100, 1)


async def run_ws(base: str, live_id: str, src: FrameSource, fps: int, rec: Recorder) -> dict:
    import websockets

    url = base.replace("http", "ws", 1).rstrip("/") + f"/api/live/ws?live_id={live_id}"
    async with websockets.connect(url, max_size=None, open_timeout=CONNECT_TIMEOUT_SEC) as ws:
        rec.begin()

        async def reader() -> None:
            async for msg in ws:
                if isinstance(msg, str):
                    rec.on_event(msg)

        task = asyncio.create_task(reader())
        tick = time.monotonic()
        while time.monotonic() < rec.until and not task.done():
            ok, buf = cv2.imencode(
                ".jpg", src.frame(rec.sent), [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY]
            )
            await ws.send(buf.tobytes())
            rec.sent += 1
            tick += 1 / fps
            await asyncio.sleep(max(0.0, tick - time.monotonic()))
        rec.stopped = time.monotonic()
        await asyncio.sleep(DRAIN_SEC)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
    return {"path": "websocket"}


async def run_webrtc(
    client: httpx.AsyncClient,
    live_id: str,
    src: FrameSource,
    fps: int,
    codec: str | None,
    rec: Recorder,
) -> dict:
    import av
    from aiortc import (
        RTCConfiguration,
        RTCIceServer,
        RTCPeerConnection,
        RTCRtpSender,
        RTCSessionDescription,
        VideoStreamTrack,
    )

    class ClockTrack(VideoStreamTrack):
        async def recv(self):  # aiortc 每要一幀就呼叫一次；照 fps 配速，取幀當下畫時間碼
            if rec.sent == 0:
                self.t0 = time.monotonic()
                rec.begin()  # 第一幀＝ICE、DTLS 都通了，從這裡起算
            await asyncio.sleep(max(0.0, self.t0 + rec.sent / fps - time.monotonic()))
            if time.monotonic() >= rec.until:  # 時間到就不再送（等 pc.close() 取消）
                await asyncio.Event().wait()
            frame = av.VideoFrame.from_ndarray(src.frame(rec.sent), format="bgr24")
            frame.pts = int((time.monotonic() - self.t0) * 90000)
            frame.time_base = Fraction(1, 90000)
            rec.sent += 1
            return frame

    r = await client.get("/api/live/rtc/ice")
    r.raise_for_status()
    servers = [
        RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
        for s in r.json()["iceServers"]
    ]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=servers))
    try:
        channel = pc.createDataChannel("gc-events")
        channel.on("message", rec.on_event)
        transceiver = pc.addTransceiver(ClockTrack(), direction="sendonly")
        if codec:
            caps = RTCRtpSender.getCapabilities("video").codecs
            prefs = [c for c in caps if c.mimeType.lower() == f"video/{codec}"]
            transceiver.setCodecPreferences(prefs + [c for c in caps if c.name == "rtx"])
        await pc.setLocalDescription(await pc.createOffer())  # aiortc 收集完候選才回來
        offer = {"live_id": live_id, "type": "offer", "sdp": pc.localDescription.sdp, "rotate": 0}
        r = await client.post("/api/live/rtc/offer", json=offer)
        r.raise_for_status()
        await pc.setRemoteDescription(RTCSessionDescription(sdp=r.json()["sdp"], type="answer"))
        deadline = time.monotonic() + CONNECT_TIMEOUT_SEC
        while rec.sent == 0:
            if pc.connectionState in ("failed", "closed") or time.monotonic() > deadline:
                raise RuntimeError(f"WebRTC did not connect (state {pc.connectionState})")
            await asyncio.sleep(0.05)
        while time.monotonic() < rec.until and pc.connectionState not in ("failed", "closed"):
            await asyncio.sleep(0.2)
        rec.stopped = time.monotonic()
        await asyncio.sleep(DRAIN_SEC)
        return {"path": _candidate_path(transceiver), "connection": pc.connectionState}
    finally:
        await pc.close()


def _candidate_path(transceiver) -> dict:
    """選中的候選對（aiortc 沒有公開的 getStats 欄位，讀 aioice 的內部狀態；讀不到就 unknown）。"""
    try:
        conn = transceiver.sender.transport.transport._connection
        pair = next(iter(conn._nominated.values()))
        local, remote = pair.local_candidate.type, pair.remote_candidate.type
        return {"local": local, "remote": remote, "relay": "relay" in (local, remote)}
    except Exception:
        return {"local": "unknown", "remote": "unknown", "relay": None}


def _versions() -> dict:
    out = {"python": platform.python_version(), "os": f"{platform.system()} {platform.machine()}"}
    for pkg in ("aiortc", "av", "opencv-python-headless", "websockets", "httpx"):
        with contextlib.suppress(metadata.PackageNotFoundError):
            out[pkg] = metadata.version(pkg)
    return out


def _counts(status: dict) -> dict:
    """D7b1 的狀態欄位（frames_received…）或 C1f 的 stats 物件（received…）都收；拿不到的是 None。"""
    s = status.get("stats") or {}
    return {
        "frames_received": status.get("frames_received", s.get("received")),
        "fps": status.get("fps", s.get("fps")),
        "frames_dropped": status.get("frames_dropped", s.get("dropped")),
        "state": status.get("state"),
    }


async def replay(args: argparse.Namespace) -> dict:
    code = os.environ.get("GC_DEMO_CODE", "").strip()
    headers = {"authorization": f"Bearer {code}"} if code else {}
    base = args.url.rstrip("/")
    src = FrameSource(args.width, args.height, args.video)
    rec = Recorder(args.seconds)
    polls: list[dict] = []
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=20) as client:
        r = await client.post(
            "/api/live/sessions", json={"exercise": args.exercise, "user_id": "probe"}
        )
        if r.status_code != 201:
            raise RuntimeError(f"POST /api/live/sessions → {r.status_code} {r.text[:200]}")
        live_id = r.json()["live_id"]
        status_path = f"/api/live/sessions/{live_id}"

        async def poll() -> None:
            while True:
                await asyncio.sleep(1)
                with contextlib.suppress(httpx.HTTPError, ValueError):
                    polls.append(_counts((await client.get(status_path)).json()))

        final = _counts({})
        poller = asyncio.create_task(poll())
        try:
            if args.transport == "ws":
                link = await run_ws(base, live_id, src, args.fps, rec)
            else:
                link = await run_webrtc(client, live_id, src, args.fps, args.codec, rec)
        finally:  # 收尾出錯不能蓋掉原本的錯；場次已經不在就當作拿不到（None），不當成 0
            poller.cancel()
            with contextlib.suppress(httpx.HTTPError, ValueError):
                r = await client.get(status_path)
                if r.status_code == 200:
                    final = _counts(r.json())
            with contextlib.suppress(httpx.HTTPError):
                await client.delete(status_path)
    elapsed = time.monotonic() - rec.start
    window = min(args.seconds, max(1e-3, (rec.stopped or time.monotonic()) - rec.start))
    received = final["frames_received"]
    return {
        "transport": args.transport,
        "codec": args.codec if args.transport == "webrtc" else "jpeg",
        "width": args.width,
        "height": args.height,
        "fps_target": args.fps,
        "seconds": args.seconds,
        "source": str(args.video.name) if args.video else "clock",
        "connect_s": round(rec.start - rec.created, 2),
        "elapsed_s": round(elapsed, 1),
        "send_window_s": round(window, 2),
        "frames_sent": rec.sent,
        "frames_received": received,
        "sent_fps": round(rec.sent / window, 2),
        "received_fps": None if received is None else round(received / window, 2),
        "echo_fps": round((len(rec.echoes) + rec.unreadable) / window, 2),
        "frames_dropped": final["frames_dropped"],
        "frames_lost": None if received is None else max(0, rec.sent - received),
        "unreadable": rec.unreadable,
        "latency_ms": summarize([e["rtt_ms"] for e in rec.echoes]),
        "server_ms": summarize([round((e["t_done"] - e["t_recv"]) * 1000, 1) for e in rec.echoes]),
        "per_minute_p95_ms": rec.per_minute_p95(),
        "backend_cpu_pct": rec.cpu_pct(),
        "backend_fps_polls": [p["fps"] for p in polls],
        "backend_states": sorted({p["state"] for p in polls if p["state"]}),
        "received_size": [rec.echoes[-1]["width"], rec.echoes[-1]["height"]]
        if rec.echoes
        else None,
        "events": rec.events,
        "closed_reason": rec.closed,
        "errors": rec.errors[:20],
        "link": link,
        "sender": _versions(),
        "date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def table_row(res: dict, run: str = "") -> str:
    lat = res.get("latency_ms") or {}
    cells = [
        run,
        res.get("transport"),
        res.get("codec"),
        f"{res['width']}x{res['height']}" if res.get("width") and res.get("height") else None,
        res.get("fps_target"),
        res.get("sent_fps"),
        res.get("received_fps"),
        lat.get("p50"),
        lat.get("p95"),
        res.get("frames_dropped"),
        res.get("frames_lost"),
        res.get("backend_cpu_pct"),
        res.get("unreadable"),
    ]
    return "| " + " | ".join("TBD" if c is None else str(c) for c in cells) + " |"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--table", nargs="+", type=Path, help="只把這些結果 JSON 印成 Markdown 表")
    ap.add_argument("--url", help="後端的網址，例 https://<pi>.<tailnet>.ts.net（$GC_BASE）")
    ap.add_argument("--transport", choices=("webrtc", "ws"), default="webrtc")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--height", type=int, default=480)
    ap.add_argument("--fps", type=int, default=15)
    ap.add_argument("--seconds", type=float, default=60)
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--clock", action="store_true", help="合成畫面（預設）")
    src.add_argument("--video", type=Path, help="循環播放這支影片（縮到 --width × --height）")
    ap.add_argument("--codec", choices=("h264", "vp8"), help="WebRTC 的編碼（預設讓兩邊協商）")
    ap.add_argument("--exercise", default="bicep_curl")
    ap.add_argument("--out", type=Path, help="完整結果寫成 JSON")
    args = ap.parse_args(argv)

    if args.table:  # 檔案不存在（那一格失敗）就印一列 TBD
        print(TABLE_HEADER)
        for f in args.table:
            res = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
            print(table_row(res, f.stem))
        return 0
    if not args.url:
        ap.error("--url is required (or --table)")
    if not (4 * COLS <= args.width <= 4096 and 16 <= args.height <= 4096 and 1 <= args.fps <= 60):
        ap.error(f"width must be {4 * COLS}–4096, height 16–4096 and fps 1–60")
    if args.seconds <= 0:
        ap.error("--seconds must be > 0")

    try:
        res = asyncio.run(replay(args))
    except Exception as e:  # 連不上、被拒、連線中途斷（websockets、aiortc 的例外各自不同）
        print(f"live_replay: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    lat = res["latency_ms"]
    print(
        f"sent={res['frames_sent']} received={res['frames_received']} "
        f"received_fps={res['received_fps']} p50_ms={lat['p50']} p95_ms={lat['p95']} "
        f"dropped={res['frames_dropped']} lost={res['frames_lost']} "
        f"cpu_pct={res['backend_cpu_pct']} unreadable={res['unreadable']} "
        f"closed={res['closed_reason']} link={json.dumps(res['link'])}"
    )
    print(table_row(res, args.out.stem if args.out else ""))
    if lat["n"] == 0:
        print(
            "live_replay: no probe_echo came back (is GC_LIVE_ENGINE the probe engine?)",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
