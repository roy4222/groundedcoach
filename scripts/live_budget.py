#!/usr/bin/env python3
"""X7c（ROY-664）：即時模式從手機畫面到提示回到手機，每一段花多久。

兩種用法：
  程式當手機（迴路）：後端要開 GC_LIVE_TIMING=1（D14a），這支程式照 C1f 建場次、送影片、收事件。
      uv run python scripts/live_budget.py --url $GC_BASE --transport webrtc --video $GC_BENCH_CLIP --fps 15
  讀事件檔（診斷頁上傳的、或上一輪存下的）：
      uv run python scripts/live_budget.py --from-events runs/probe/<檔>.json [改後的檔 ...]
  給好幾個檔就並排印（改前、改後）。原始紀錄存 experiments/X7c_live_budget/raw/（--out 可換）。

各段怎麼算（毫秒，印 p50／p95／筆數；算不出來的印 TBD 和原因）：
  上行             X6a 的時間碼量的（--uplink 或事件檔的 uplink_ms）。這支程式不自己估。
  等待＋姿勢與計次  t_pose_done − t_recv（rep_counted）。同一台後端的時鐘相減。D14a 沒有「開始跑
                   姿勢」的時間戳，兩段分不開，PM 12/11 定只列合併值、合約不改；之後另開票加了
                   t_pose_start，才會分開印。
  提示判斷         t_emit − t_pose_done（cue）。
  回程（推算）      手機收到的時間 − 事件的 t。兩邊時鐘的差用 ping／pong 對（取來回最短的一次），
                   誤差在 ±（最短來回 ÷ 2）內，印在表下。不是兩台時鐘直接相減。
  使用者感受得到的：「完成一下 → 手機收到次數」＝上行＋（t_emit − t_recv）＋回程；「連續第二下出錯
                   結束 → 手機收到提示」同樣算 cue。上行沒有逐幀對應，p50／p95 是各段 p50／p95
                   相加（偏保守）。「等第二下」（規則要連續 2 下）另外列，不算進系統延遲。
  一組結束 → 報告可看：手機收到 set_end 到收到 report_ready（同一支手機的時鐘）；各站用
                   GET /api/sessions/{session_id}/report 的 trace.stages[].ms（C1f、C1 Report）。
不含：鏡頭擷取（程式當手機時沒有鏡頭）、計次規則本身晚多少才判定一下。

結束碼：0 量完；2 參數錯或連不上；3 有 rep_counted／cue 沒帶 timing（後端沒開 GC_LIVE_TIMING=1，
或 D14a 的缺口）、後端內部一段是負的或超過 60 秒（時鐘不一致），或整輪一下都沒數到。示範碼從環境變數讀（--code-env，預設 GC_DEMO_CODE），不印出。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "experiments" / "X7c_live_budget" / "raw"
FORMAT = "gc.live_budget/1"
TIMING_KEYS = ("t_recv", "t_pose_done", "t_emit")
TIMED_TYPES = ("rep_counted", "cue")
MAX_SERVER_SEC = 60.0  # 後端內部一段超過這個或是負的＝時鐘不一致（例：monotonic 減 time.time）
# 記進 meta 的後端設定（只記名字與值，不記金鑰）；X6a、X6c 建議的設定用環境變數換
ENV_KEYS = (
    "GC_LIVE_TIMING",
    "GC_POSE_BACKEND",
    "GC_POSE_MODEL",
    "GC_POSE_THREADS",
    "GC_LIVE_ENGINE",
    "GC_LIVE_CUE_MIN_HITS",
)


# ---------------------------------------------------------------- 算各段


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def timing_of(ev: dict) -> dict | None:
    t = ev.get("timing")
    if isinstance(t, dict) and all(_num(t.get(k)) for k in TIMING_KEYS):
        return t
    return None


def timing_gap(ev: dict) -> str | None:
    """rep_counted／cue 的 timing 不能用的原因；能用回 None。"""
    t = timing_of(ev)
    if t is None:
        return "no timing"
    keys = [k for k in ("t_recv", "t_pose_start", "t_pose_done", "t_emit") if _num(t.get(k))]
    for a, b in zip(keys, keys[1:], strict=False):
        if not 0 <= t[b] - t[a] <= MAX_SERVER_SEC:
            return f"{b} − {a} = {t[b] - t[a]:.3g} s (clocks differ?)"
    return None


def clock_offset(pings: list[dict]) -> tuple[float, float] | None:
    """Cristian：取來回最短的一次 ping。回 (theta, eps)：後端的 t ≈ 手機時間 + theta，誤差 ±eps（秒）。"""
    best: tuple[float, float] | None = None
    for p in pings:
        vals = [p.get(k) for k in ("t_client_send", "t_client_recv", "t_server")]
        if not all(_num(v) for v in vals):
            continue
        send, recv, srv = (float(v) for v in vals if v is not None)
        if recv < send:
            continue
        rtt = recv - send
        if best is None or rtt < best[0]:
            best = (rtt, srv - (send + rtt / 2))
    return None if best is None else (best[1], best[0] / 2)


def pings_from_events(events: list[dict]) -> list[dict]:
    """pong 帶回手機送 ping 時的 t_client（毫秒），加上手機收到的時間與後端的 t。"""
    out = []
    for ev in events:
        if ev.get("type") == "pong" and _num(ev.get("t_client")) and _num(ev.get("t")):
            out.append(
                {
                    "t_client_send": ev["t_client"] / 1000.0,
                    "t_client_recv": ev.get("t_client_recv"),
                    "t_server": ev["t"],
                }
            )
    return out


@dataclass
class Row:
    label: str
    values: list[float] = field(default_factory=list)  # 毫秒
    tbd: str | None = None  # 算不出來的原因
    p50: float | None = None  # 各段相加的列直接給 p50／p95
    p95: float | None = None

    def stats(self) -> tuple[float, float, int] | None:
        if self.tbd is not None:
            return None
        if self.p50 is not None and self.p95 is not None:
            return self.p50, self.p95, len(self.values)
        if not self.values:
            return None
        v = np.asarray(self.values, dtype=float)
        return float(np.percentile(v, 50)), float(np.percentile(v, 95)), len(v)


@dataclass
class Budget:
    loop: list[Row]
    report: list[Row]
    notes: list[str]
    gaps: list[str]  # 沒帶 timing 的事件（D14a 的缺口）
    n_reps: int


def _ms(seconds: float) -> float:
    return seconds * 1000.0


def _sum_row(label: str, part: Row, uplink: Row, need: str) -> Row:
    a, b = part.stats(), uplink.stats()
    if a is None or b is None:
        why = [r.label for r, s in ((part, a), (uplink, b)) if s is None]
        return Row(label, tbd=f"needs {' and '.join(why)} ({need})")
    return Row(label, values=part.values, p50=a[0] + b[0], p95=a[1] + b[1])


def analyze(run: dict) -> Budget:
    events = [e for e in run.get("events", []) if isinstance(e, dict)]
    timed = [e for e in events if e.get("type") in TIMED_TYPES]
    why = {id(e): timing_gap(e) for e in timed}
    gaps = [f"seq {e.get('seq')} {e['type']}: {why[id(e)]}" for e in timed if why[id(e)]]
    reps = [e for e in timed if e["type"] == "rep_counted" and not why[id(e)]]
    cues = [e for e in timed if e["type"] == "cue" and not why[id(e)]]
    notes: list[str] = []

    up = Row(
        "uplink (phone → Pi, X6a timecode)", values=[float(x) for x in run.get("uplink_ms") or []]
    )
    if not up.values:
        up.tbd = "no X6a timecode samples (--uplink)"

    def seg(evs: list[dict], a: str, b: str) -> list[float]:
        return [_ms(e["timing"][b] - e["timing"][a]) for e in evs]

    split = [e for e in reps if _num(e["timing"].get("t_pose_start"))]
    no_split = "no t_pose_start; combined row only (PM 2026-12-11)"
    wait = Row("wait in queue", values=seg(split, "t_recv", "t_pose_start"))
    pose = Row("pose & count", values=seg(split, "t_pose_start", "t_pose_done"))
    if not split:
        wait.tbd = pose.tbd = no_split
    wait_pose = Row("wait + pose & count", values=seg(reps, "t_recv", "t_pose_done"))
    cue_logic = Row("cue decision", values=seg(cues, "t_pose_done", "t_emit"))
    if not reps:
        wait_pose.tbd = "no rep_counted with timing"
    if not cues:
        cue_logic.tbd = "no cue with timing in this run"

    pings = run.get("pings") or pings_from_events(events)
    off = clock_offset(pings)
    if off is not None:
        notes.append(
            f"clock offset from {len(pings)} ping/pong, error bound ±{_ms(off[1]):.1f} ms "
            "(downlink rows are estimates, not raw clock differences)"
        )

    def down(e: dict) -> float | None:
        if off is None or not (_num(e.get("t_client_recv")) and _num(e.get("t"))):
            return None
        return _ms(e["t_client_recv"] - (e["t"] - off[0]))

    def with_down(label: str, evs: list[dict], plus_pi: bool) -> Row:
        row = Row(label)
        for e in evs:
            d = down(e)
            if d is not None:
                pi = _ms(e["timing"]["t_emit"] - e["timing"]["t_recv"]) if plus_pi else 0.0
                row.values.append(pi + d)
        if off is None:
            row.tbd = "no ping/pong samples for the clock offset"
        elif not row.values:
            row.tbd = "no event with both a phone receive time and t"
        return row

    down_rep = with_down("downlink (Pi → phone, estimated)", reps, False)
    down_cue = with_down("downlink of cues (estimated)", cues, False)
    rep_sys = with_down("rep done → count on phone, without uplink", reps, True)
    cue_sys = with_down("2nd faulty rep → cue on phone, without uplink", cues, True)
    if not cues:
        down_cue.tbd = cue_sys.tbd = "no cue with timing in this run"
    rep_total = _sum_row("**rep done → count on phone**", rep_sys, up, "sum of p50s / p95s")
    cue_total = _sum_row("**2nd faulty rep → cue on phone**", cue_sys, up, "sum of p50s / p95s")
    rule_wait = Row("rule: wait for the 2nd faulty rep (not system delay)")
    rule_wait.values = _rule_wait(reps, cues)
    if not rule_wait.values:
        rule_wait.tbd = "no cue matched to its first rep"

    loop = [up, wait, pose, wait_pose, cue_logic, down_rep, rep_sys, rep_total]
    loop += [down_cue, cue_sys, cue_total, rule_wait]
    report = _report_rows(events, run.get("report_steps") or [])
    return Budget(loop, report, notes, gaps, len(reps))


def _rule_wait(reps: list[dict], cues: list[dict]) -> list[float]:
    """cue 的 t_recv − 它 reps 裡第一下那則 rep_counted 的 t_recv（後端同一個時鐘）。"""
    out = []
    for c in cues:
        first = (c.get("reps") or [None])[0]
        for r in reps:
            num = r.get("rep", r.get("count"))
            dt = c["timing"]["t_recv"] - r["timing"]["t_recv"]
            if c.get("set") is not None and r.get("set") == c["set"] and num == first and dt >= 0:
                out.append(_ms(dt))
                break
    return out


def _report_rows(events: list[dict], steps: list[dict]) -> list[Row]:
    ends: dict[str, dict] = {}  # 照收到的順序配：report_ready 配同一個 session_id 最近的 set_end
    total = Row("set end → report ready (phone clock)")
    for e in events:
        sid = e.get("session_id")
        if sid is None:
            continue
        if e.get("type") == "set_end":
            ends[sid] = e
        elif e.get("type") == "report_ready" and (s := ends.pop(sid, None)):
            if _num(s.get("t_client_recv")) and _num(e.get("t_client_recv")):
                total.values.append(_ms(e["t_client_recv"] - s["t_client_recv"]))
    if not total.values:
        total.tbd = "no set_end + report_ready pair with phone receive times"
    rows = [total]
    by_step: dict[str, list[float]] = {}
    for st in steps:
        if isinstance(st, dict) and st.get("phase", "end") == "end" and _num(st.get("ms")):
            name = str(st.get("step_name") or st.get("step_id"))
            by_step.setdefault(name, []).append(float(st["ms"]))
    for name, vals in by_step.items():
        rows.append(Row(f"report step: {name}", values=vals))
    if not by_step:
        rows.append(
            Row("report steps", tbd="no report trace (GET /api/sessions/{session_id}/report)")
        )
    return rows


# ---------------------------------------------------------------- 印表


def _cell(row: Row) -> str:
    s = row.stats()
    if s is None:
        return f"TBD ({row.tbd or 'no samples'})"
    return f"{s[0]:.0f} / {s[1]:.0f} (n={s[2]})"


def render(budgets: list[tuple[str, Budget]]) -> str:
    names = [n for n, _ in budgets]
    head = "| segment (ms, p50 / p95) | " + " | ".join(names) + " |"
    sep = "|---|" + "---|" * len(names)
    out = []
    for title, attr in (("Loop (program as phone)", "loop"), ("Set end → report", "report")):
        out += [f"### {title}", "", head, sep]
        labels: list[str] = []
        for _, b in budgets:
            labels += [r.label for r in getattr(b, attr) if r.label not in labels]
        for label in labels:
            cells = []
            for _, b in budgets:
                row = next((r for r in getattr(b, attr) if r.label == label), None)
                cells.append(_cell(row) if row else "TBD (not in this run)")
            out.append(f"| {label} | " + " | ".join(cells) + " |")
        out.append("")
    for name, b in budgets:
        for note in b.notes:
            out.append(f"- {name}: {note}")
        if b.gaps:
            out.append(
                f"- {name}: {len(b.gaps)} event(s) with unusable timing: {'; '.join(b.gaps[:3])}"
            )
    return "\n".join(out).rstrip() + "\n"


def load_run(path: Path) -> dict:
    """吃這支程式存的檔、只有事件陣列的檔、或有 events 鍵的檔（診斷頁上傳的）。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {"events": data}
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        return data
    raise ValueError(f"{path}: expected a list of events or an object with 'events'")


def load_uplink(path: Path) -> list[float]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    vals = data.get("uplink_ms") if isinstance(data, dict) else data
    if not isinstance(vals, list) or not all(_num(v) for v in vals):
        raise ValueError(f"{path}: expected a list of uplink ms or {{'uplink_ms': [...]}}")
    return [float(v) for v in vals]


# ---------------------------------------------------------------- 程式當手機


class RunError(Exception):
    """連不上、場次建不起來、沒收到 hello：結束碼 2。"""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iter_frames(video: Path, fps: float, long_side: int):
    """照 fps 抽幀、縮到長邊 long_side，回 (片內秒數, BGR)；送的時候照片內秒數排，不會快轉。"""
    import cv2

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RunError("cannot open --video")
    clip_fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    step, next_t, idx = 1.0 / fps, 0.0, -1
    try:
        while True:
            ok, bgr = cap.read()
            if not ok:
                return
            idx += 1
            t = idx / clip_fps if clip_fps > 0 else cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if t + 1e-6 < next_t:
                continue
            next_t += step
            h, w = bgr.shape[:2]
            k = long_side / max(h, w)
            if k < 1:
                bgr = cv2.resize(bgr, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
            yield t, bgr
    finally:
        cap.release()


class Phone:
    """收事件、記手機收到的時間；ping 每 --ping-every 秒一次（對時用）。"""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.frames_sent = 0
        self.got = asyncio.Event()

    def on_text(self, text: str) -> None:
        now = time.time()
        try:
            ev = json.loads(text)
        except ValueError:
            return
        if isinstance(ev, dict):
            ev["t_client_recv"] = now
            self.events.append(ev)
            self.got.set()

    def has(self, *types: str) -> bool:
        return any(e.get("type") in types for e in self.events)

    async def wait_for(self, *types: str, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while not self.has(*types):
            left = end - time.monotonic()
            if left <= 0:
                return False
            self.got.clear()
            try:
                await asyncio.wait_for(self.got.wait(), left)
            except asyncio.TimeoutError:  # 3.10 的 wait_for 丟這個，不是內建的 TimeoutError
                return False
        return True


def ping_msg() -> str:
    return json.dumps({"type": "ping", "t_client": round(time.time() * 1000)})


async def _pump(a, phone: Phone, send_frame, send_text) -> None:
    """照真實時間間隔送幀；邊送邊 ping；送完送 end_set，等 set_end 與報告。"""
    import cv2

    if not await phone.wait_for("hello", timeout=15):
        raise RunError("no hello within 15 s")
    t0, next_ping = time.monotonic(), 0.0
    for t_clip, bgr in iter_frames(a.video, a.fps, a.long_side):
        due = t0 + t_clip
        if a.seconds and t_clip > a.seconds:
            break
        await asyncio.sleep(max(0.0, due - time.monotonic()))
        if time.monotonic() >= next_ping:
            await send_text(ping_msg())
            next_ping = time.monotonic() + a.ping_every
        ok, jpg = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 80])
        await send_frame(bgr, jpg.tobytes())
        phone.frames_sent += 1
    await send_text(json.dumps({"type": "end_set"}))
    await phone.wait_for("set_end", "set_discarded", timeout=30)
    if phone.has("set_end"):
        end = time.monotonic() + a.report_timeout
        while time.monotonic() < end and not phone.has("report_ready", "error"):
            await send_text(ping_msg())  # 等報告時也保持連線、多對幾次時
            await phone.wait_for("report_ready", "error", timeout=min(a.ping_every, 5))


async def _run_ws(a, live_id: str, phone: Phone) -> None:
    import websockets

    url = a.url.replace("http", "ws", 1).rstrip("/") + f"/api/live/ws?live_id={live_id}"
    async with websockets.connect(url, max_size=None) as ws:

        async def reader():
            async for msg in ws:
                if isinstance(msg, str):
                    phone.on_text(msg)

        task = asyncio.create_task(reader())
        try:
            await _pump(a, phone, lambda _bgr, jpg: ws.send(jpg), ws.send)
        finally:
            task.cancel()


async def _run_webrtc(a, live_id: str, phone: Phone, http, headers: dict) -> None:
    try:
        import av
        from aiortc import (
            RTCConfiguration,
            RTCIceServer,
            RTCPeerConnection,
            RTCSessionDescription,
            VideoStreamTrack,
        )
    except ImportError as e:
        raise RunError(f"webrtc needs `uv sync --extra live` ({e})") from e

    q: asyncio.Queue = asyncio.Queue(maxsize=2)
    t0 = time.monotonic()

    class Track(VideoStreamTrack):
        async def recv(self):  # pts 用真的送出時間（90 kHz），不用 aiortc 預設的 30 fps 節拍
            frame = av.VideoFrame.from_ndarray(await q.get(), format="bgr24")
            frame.pts = round((time.monotonic() - t0) * 90000)
            frame.time_base = Fraction(1, 90000)
            return frame

    ice = (await http.get("/api/live/rtc/ice", headers=headers)).json().get("iceServers", [])
    pc = RTCPeerConnection(RTCConfiguration([RTCIceServer(**s) for s in ice]))
    ch = pc.createDataChannel("gc-events")
    ch.on("message", lambda m: phone.on_text(m) if isinstance(m, str) else None)
    pc.addTrack(Track())
    await pc.setLocalDescription(await pc.createOffer())  # aiortc 收齊候選位址才回
    body = {"live_id": live_id, **_desc(pc.localDescription), "rotate": None}
    r = await http.post("/api/live/rtc/offer", json=body, headers=headers)
    r.raise_for_status()
    await pc.setRemoteDescription(RTCSessionDescription(**r.json()))

    async def put(bgr, _jpg):
        if q.full():
            q.get_nowait()  # 送不出去就丟舊的，和手機一樣
        q.put_nowait(bgr)

    async def text(s: str):
        if ch.readyState == "open":
            ch.send(s)

    try:
        await _pump(a, phone, put, text)
    finally:
        await pc.close()


def _desc(d) -> dict:
    return {"type": d.type, "sdp": d.sdp}


def report_stages(report: dict) -> list[dict]:
    """C1 Report 的 trace.stages（每一站 id、name{en,zh}、state、ms）攤成 report_steps 的一列一站。"""
    trace = report.get("trace") if isinstance(report, dict) else None
    if not isinstance(trace, dict):
        return []
    stages = trace.get("stages")
    out = []
    for st in stages if isinstance(stages, list) else []:
        if isinstance(st, dict) and _num(st.get("ms")):
            name = st.get("name")
            label = name.get("en") if isinstance(name, dict) else name
            out.append(
                {
                    "phase": "end",
                    "step_id": st.get("id"),
                    "step_name": label or st.get("id"),
                    "state": st.get("state"),
                    "ms": st["ms"],
                    "job_id": trace.get("job_id"),
                }
            )
    return out


async def fetch_report_steps(http, headers: dict, events: list[dict]) -> list[dict]:
    """report_ready 之後照 C1f 用 GET /api/sessions/{session_id}/report 拿報告，讀 trace 的各站 ms。

    拿不到就回空的（報告各站寫 TBD）；不能讓這一步弄丟已經收到的事件。
    """
    import httpx

    steps: list[dict] = []
    for ev in events:
        sid = ev.get("session_id")
        if ev.get("type") == "report_ready" and isinstance(sid, str) and sid:
            try:
                r = await http.get(f"/api/sessions/{sid}/report", headers=headers)
                got = r.json() if r.status_code == 200 else {}
            except (httpx.HTTPError, ValueError) as e:
                print(f"live_budget: report unavailable ({type(e).__name__})", file=sys.stderr)
                continue
            steps += report_stages(got)
    return steps


async def play_phone(a) -> dict:
    import httpx

    code = os.environ.get(a.code_env, "")
    headers = {"Authorization": f"Bearer {code}"} if code else {}
    phone = Phone()
    async with httpx.AsyncClient(base_url=a.url, timeout=30) as http:
        body = {"exercise": a.exercise, "user_id": a.user_id}
        r = await http.post("/api/live/sessions", json=body, headers=headers)
        if r.status_code != 201:
            raise RunError(f"POST /api/live/sessions → {r.status_code}")
        live_id = r.json()["live_id"]
        started = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            if a.transport == "ws":
                await _run_ws(a, live_id, phone)
            else:
                await _run_webrtc(a, live_id, phone, http, headers)
        finally:
            try:
                await http.delete(f"/api/live/sessions/{live_id}", headers=headers)
            except httpx.HTTPError:
                pass  # 收尾而已；場次閒置也會自己關
        steps = await fetch_report_steps(http, headers, phone.events)
    return {
        "format": FORMAT,
        "meta": _meta(a, started, phone.frames_sent),
        "events": phone.events,
        "report_steps": steps,
    }


def _meta(a, started: str, frames_sent: int) -> dict:
    try:
        commit = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    return {
        "started_at": started,
        "commit": commit,
        "client": f"{platform.system()} {platform.machine()} Python {platform.python_version()}",
        "transport": a.transport,
        "fps": a.fps,
        "long_side": a.long_side,
        "video_alias": a.alias,
        "video_sha256": _sha256(a.video),
        "frames_sent": frames_sent,
        "client_env": {k: os.environ[k] for k in ENV_KEYS if k in os.environ},
        "label": a.label,
    }


# ---------------------------------------------------------------- 進入點


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--from-events", nargs="+", type=Path, metavar="FILE")
    ap.add_argument("--url", help="backend base URL, e.g. $GC_BASE")
    ap.add_argument("--transport", choices=("webrtc", "ws"), default="webrtc")
    ap.add_argument("--video", type=Path, help="clip used as the camera (not in the repo)")
    ap.add_argument("--alias", default="bench_clip", help="name written to the raw file")
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--long-side", type=int, default=480)
    ap.add_argument(
        "--seconds", type=float, default=0, help="stop sending after this (0 = whole clip)"
    )
    ap.add_argument("--exercise", default="bicep_curl")
    ap.add_argument("--user-id", default="x7c_bench")
    ap.add_argument("--ping-every", type=float, default=1.0)
    ap.add_argument("--report-timeout", type=float, default=180.0)
    ap.add_argument("--code-env", default="GC_DEMO_CODE")
    ap.add_argument("--uplink", type=Path, help="X6a timecode uplink samples (JSON list of ms)")
    ap.add_argument("--label", default="", help="column name, e.g. before / after")
    ap.add_argument(
        "--out", type=Path, help="raw JSON path (default: experiments/X7c_live_budget/raw/)"
    )
    a = ap.parse_args(argv)
    if a.fps <= 0 or a.ping_every <= 0 or a.long_side <= 0:
        ap.error("--fps, --ping-every and --long-side must be > 0")

    try:
        uplink = load_uplink(a.uplink) if a.uplink else None
        if a.from_events:
            runs = [(p.stem, load_run(p)) for p in a.from_events]
        else:
            if not a.url or not a.video:
                ap.error("give --from-events, or --url and --video")
            if not a.video.is_file():
                ap.error("--video is not a file")
            run = asyncio.run(play_phone(a))
            out = a.out or RAW_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}_{a.transport}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(run, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"raw: {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
            runs = [(a.label or a.transport, run)]
    except (OSError, ValueError, RunError) as e:
        print(f"live_budget: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # httpx／websockets／aiortc 的連線錯誤
        print(f"live_budget: {type(e).__name__}: {e}", file=sys.stderr)
        return 2
    budgets = []
    for name, run in runs:
        if uplink is not None:
            run = {**run, "uplink_ms": uplink}
        budgets.append((name, analyze(run)))
    print(render(budgets), end="")
    bad = [n for n, b in budgets if b.gaps or b.n_reps == 0]
    if bad:
        print(
            f"live_budget: unusable timing in {', '.join(bad)} — server needs GC_LIVE_TIMING=1 "
            "and one clock for t_recv/t_pose_done/t_emit; otherwise report the gap to D14a",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
