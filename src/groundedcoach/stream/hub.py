"""即時總機：一次只有一場、只留最新一幀、斷供偵測、斷線續接（ROY-619 D7b1）。

傳輸（D7b2 WebRTC、D7b3 WebSocket）的用法：

    session = await hub.create(exercise, user_id, lang=lang)  # 建立端點呼叫（要示範碼）
    handle = await hub.attach(live_id, "ws")         # 接上只認 live_id；錯了丟 LiveError
    handle.push(frame)                               # 收流迴圈只做這件事：不等待、不運算
    async for ev in handle.events(): send(ev)        # 原樣轉送；第一則 hello，closed 或被換掉就結束
    handle.control(msg)                              # 手機的 LiveControl（解好的 dict），原樣交進來
    handle.emit(event("error", code="bad_frame", message=...))  # 傳輸自己的事件也交給總機
    await handle.detach()                            # 斷線；GC_LIVE_RESUME_SEC 內可再 attach

事件格式照 C1f（ROY-623）：
- 每則事件的 `seq`、`t` 都由總機蓋（`LiveSession.stamp`，t 從 `LiveSession.t0` 起算），傳輸只轉送。
  seq 這一場從 1 起每則加 1，換傳輸、續接都接著編；斷線期間的事件不補送（會跳號）。
- hello 帶 live_id、exercise、transport、resumed、set、count、schema_version。set、count 由總機
  看引擎發的 rep_counted、set_end、set_discarded 記著，續接時帶目前的值。
- 手機的 ping 由總機回 pong；end_set 交給引擎；其他控制訊息回 error（bad_message）。
- 接著的時候每 STATS_EVERY_SEC 秒送一則 stats（received、dropped、fps），也當心跳。

場次規則：
- 一次一場：create 先把現在那一場關掉（closed，superseded），並呼叫它的傳輸的 close。
- 結束一場（error 以外）：先取消引擎、最多等 CLEANUP_SEC 秒讓它收尾，這段時間它發的事件照送
  （C1f：這一組有算到就先 set_end，reason 是 closed），之後才送 closed。收尾中不能再 attach。
- 同一場再 attach（續接或換傳輸）：舊 handle 先收到 closed（superseded）再結束事件流，這場沒關
  （session.state 不是 closed）；新的拿到 hello（resumed=true）。引擎不重建。
- 接著卻 GC_LIVE_STALL_SEC 秒沒幀 → stalled；GC_LIVE_IDLE_CLOSE_SEC 秒沒幀 → closed（idle）。
  從沒接上的場次過了同樣秒數 → closed（expired），所以 live_id 有時效。
- 斷線（disconnected）超過 GC_LIVE_RESUME_SEC 沒接回 → closed（idle）。
- 結束後影格全部丟掉。全部在同一個 event loop 裡呼叫。
"""

from __future__ import annotations

import asyncio
import math
import secrets
import sys
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import datetime, timedelta

from groundedcoach.errors import GCError
from groundedcoach.stream.engine_api import LiveContext, LiveEngine, checked, event, resolve_engine
from groundedcoach.stream.frames import Frame, FrameRing, LatestSlot
from groundedcoach.stream.settings import LiveSettings, load_live_settings
from groundedcoach.stream.transports import LiveTransport, load_transports

SCHEMA_VERSION = "1.1"  # C1f 的 schema_version（contracts/src/common.ts）
STATS_EVERY_SEC = 5.0  # C1f：後端至少每 15 秒送一則 stats
FPS_WINDOW_SEC = 1.0
EVENT_QUEUE = 256  # 每個 handle 最多積幾則沒送出的事件；滿了丟最舊的
CONTROL_QUEUE = 64
KEEP_CLOSED = 16  # 留幾場已結束的，attach 時才分得出「結束了」和「不存在」
CLEANUP_SEC = 2.0  # 結束一場時，等引擎停下、等傳輸關連線各最多幾秒


class LiveError(GCError):
    """attach 被拒。code：live_not_found、live_closed、unknown_transport。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class LiveHandle:
    """一條傳輸連線對一場的把手。"""

    def __init__(self, session: LiveSession) -> None:
        self.session = session
        self.ended = False
        self._queue: deque[dict] = deque(maxlen=EVENT_QUEUE)
        self._wake = asyncio.Event()

    def push(self, frame: Frame) -> bool:
        """不阻塞。這個 handle 已結束（被換掉、場次結束）就丟掉並回 False。"""
        if self.ended:
            return False
        self.session._on_frame(frame)
        return True

    async def events(self) -> AsyncIterator[dict]:
        """已蓋好 seq、t 的事件，原樣轉送給手機。"""
        while True:
            while self._queue:
                yield self._queue.popleft()
            if self.ended:
                return
            self._wake.clear()
            await self._wake.wait()

    def control(self, msg: object) -> None:
        """手機的控制訊息（C1f LiveControl）：ping → pong；end_set → 引擎；其他 → error（bad_message）。"""
        if self.ended:
            return
        s = self.session
        keys = set(msg) if isinstance(msg, dict) else set()
        kind = msg.get("type") if isinstance(msg, dict) else None
        t_client = msg.get("t_client") if isinstance(msg, dict) else None
        if kind == "ping" and keys == {"type", "t_client"} and _is_seconds(t_client):
            s.emit(event("pong", t_client=t_client))
        elif kind == "end_set" and keys == {"type"}:
            if s.controls.full():
                s.controls.get_nowait()
            s.controls.put_nowait({"type": "end_set"})
        else:
            s.emit(event("error", code="bad_message", message="control must be ping or end_set"))

    def emit(self, ev: dict) -> None:
        """傳輸自己發的事件（例：error 的 bad_frame、bad_message）。總機蓋 seq、t，從 events() 出去。"""
        if not self.ended:
            self.session.emit(checked(ev))

    async def detach(self) -> None:
        await self.session.hub._detach(self)

    def _deliver(self, ev: dict) -> None:
        if not self.ended:
            self._queue.append(ev)
            self._wake.set()

    def _end(self) -> None:
        self.ended = True
        self._wake.set()


def _is_seconds(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, int | float):
        return False
    if isinstance(v, int):  # 很大的整數轉不成 float（isfinite 會丟 OverflowError）
        return v >= 0
    return math.isfinite(v) and v >= 0


class LiveSession:
    """一場即時。state 照 C1f：waiting（還沒接上）→ live ⇄ stalled ⇄ disconnected → closed。"""

    def __init__(
        self, hub: LiveHub, live_id: str, exercise: str, user_id: str, lang: str | None = None
    ) -> None:
        self.hub = hub
        self.live_id = live_id
        self.exercise = exercise
        self.user_id = user_id
        self.lang = lang  # 報告用的語言；None＝後端預設（不在 C1f 的 LiveSession 回應裡）
        self.state = "waiting"
        self.close_reason: str | None = None
        self.transport: str | None = None
        self.handle: LiveHandle | None = None
        self.slot = LatestSlot()
        self.ring = FrameRing(hub.settings.ring_sec)
        self.controls: asyncio.Queue[dict] = asyncio.Queue(maxsize=CONTROL_QUEUE)
        self.frames_received = 0
        self.set = 1  # 正在收第幾組（看引擎的事件記）
        self.count = 0  # 這一組幾下
        self.seq = 0  # 最後蓋到第幾號
        self.t0 = time.monotonic()  # 建立場次的時間；事件的 t 從這裡起算
        self.created_at = datetime.now().astimezone()
        self.quiet_since = self.t0  # 最後一幀、attach 或 detach 的時間
        self.closed_mono: float | None = None
        self.last_stats = self.t0
        self._recent: deque[float] = deque()
        self._attached_once = False
        self._tasks: list[asyncio.Task] = []
        self._engine_task: asyncio.Task | None = None
        self._closing: str | None = None  # 收尾中（等引擎收尾）的結束原因
        self._done = asyncio.Event()  # 收尾做完（已經 closed）

    @property
    def fps(self) -> float:
        """最近一秒收到幾幀。"""
        self._trim(time.monotonic())
        return len(self._recent) / FPS_WINDOW_SEC

    def _trim(self, now: float) -> None:
        while self._recent and self._recent[0] < now - FPS_WINDOW_SEC:
            self._recent.popleft()

    def counts(self) -> dict:
        """C1f 的 stats：收到幾幀、被蓋掉幾幀、最近每秒幾幀（GET、stats 事件、ctx.stats() 同一份）。"""
        return {
            "received": self.frames_received,
            "dropped": self.slot.dropped,
            "fps": round(self.fps, 1),
        }

    def public(self) -> dict:
        """C1f 的 LiveSession。"""
        return {
            "live_id": self.live_id,
            "exercise": self.exercise,
            "user_id": self.user_id,
            "state": self.state,
            "closed_reason": self.close_reason,
            "transport": self.transport,
            "created_at": self.created_at.isoformat(timespec="milliseconds"),
            "expires_at": self._expires_at().isoformat(timespec="milliseconds"),
            "set": self.set,
            "count": self.count,
            "stats": self.counts(),
        }

    def _expires_at(self) -> datetime:
        """過了就不能再用 live_id 接上：沒幀 idle 秒、斷線 resume 秒；結束了就是結束的時間。"""
        st = self.hub.settings
        if self.closed_mono is not None:
            end = self.closed_mono
        elif self.state == "disconnected":
            end = self.quiet_since + st.resume_sec
        else:
            end = self.quiet_since + st.idle_close_sec
        return self.created_at + timedelta(seconds=max(end - self.t0, 0.001))

    def stamp(self, ev: dict) -> dict:
        """蓋章：seq＝這一場的下一號，t＝從 t0（建立場次）起算的秒數；回新的 dict，原本的不動。

        總機發出的每則事件（含 events() 吐出來的、handle.emit 交進來的）都已經蓋過，傳輸不要再蓋。
        只有傳輸非得繞過事件流直接送的訊息才自己呼叫它（會用掉一個號碼）。
        """
        self.seq += 1
        body = {k: v for k, v in ev.items() if k not in ("type", "seq", "t")}
        stamped = {"type": ev["type"], "seq": self.seq, "t": round(time.monotonic() - self.t0, 3)}
        stamped.update(body)
        return stamped

    def emit(self, ev: dict) -> None:
        """蓋章後交給接著的傳輸。沒接著就丟掉，號碼照用（C1f：斷線期間的事件不補送）。"""
        if self.state == "closed":
            return
        stamped = self.stamp(ev)
        if stamped["type"] == "rep_counted":
            self.set, self.count = stamped["set"], stamped["count"]
        elif stamped["type"] in ("set_end", "set_discarded"):
            self.set, self.count = stamped["set"] + 1, 0
        if self.handle is not None:
            self.handle._deliver(stamped)

    def _on_frame(self, frame: Frame) -> None:
        now = time.monotonic()
        self.frames_received += 1
        self.quiet_since = now
        self._recent.append(now)
        self._trim(now)
        self.slot.put(frame)
        self.ring.append(frame)
        if self.state == "stalled":
            self.state = "live"


class LiveHub:
    """`transports` 沒給就掃 stream/transports/；`engine_factory` 沒給就照 GC_LIVE_ENGINE。
    `task_set` 給了（D1e 的 app.state.tasks），背景工作就登記進去，程序結束時一起取消。
    """

    def __init__(
        self,
        settings: LiveSettings | None = None,
        *,
        transports: dict[str, LiveTransport] | None = None,
        engine_factory: Callable[[], LiveEngine] | None = None,
        task_set: set[asyncio.Task] | None = None,
    ) -> None:
        self.settings = settings or load_live_settings()
        self.transports = load_transports() if transports is None else dict(transports)
        self.engine_factory = engine_factory or resolve_engine(self.settings.engine)
        self.current: LiveSession | None = None
        self._closed: OrderedDict[str, LiveSession] = OrderedDict()
        self._task_set = task_set

    def get(self, live_id: str) -> LiveSession | None:
        """現在那一場或最近結束的；HTTP 端點對結束的回 404（C1f）。"""
        s = self.current
        if s is not None and secrets.compare_digest(s.live_id.encode(), live_id.encode()):
            return s
        return self._closed.get(live_id)

    # 改狀態的部分全部同步、中間不 await，所以在同一個 event loop 裡不用鎖也不會被插隊；
    # 只有收尾（等背景工作結束、叫傳輸關連線）會 await，而且有時限。

    async def create(self, exercise: str, user_id: str, lang: str | None = None) -> LiveSession:
        engine = self.engine_factory()  # 先建好新引擎；建不起來就不動現在那一場
        if not isinstance(engine, LiveEngine):
            raise GCError(f"live engine {engine!r} has no async run(ctx)")
        while self.current is not None:  # 舊的先收尾再 closed（superseded）；同時建兩場，後到的贏
            await self._close(self.current, "superseded")
        s = LiveSession(self, secrets.token_urlsafe(16), exercise, user_id, lang)  # 128 位元
        ctx = LiveContext(
            exercise=exercise,
            user_id=user_id,
            lang=lang,
            slot=s.slot,
            ring=s.ring,
            controls=s.controls,
            emit=s.emit,
            stats=s.counts,
            t0=s.t0,
        )
        s._engine_task = self._spawn(self._run_engine(s, engine, ctx))
        s._tasks = [s._engine_task, self._spawn(self._watch(s))]
        self.current = s
        return s

    async def attach(self, live_id: str, transport_name: str) -> LiveHandle:
        if transport_name not in self.transports:
            raise LiveError("unknown_transport", f"unknown transport {transport_name!r}")
        s = self.get(live_id)
        if s is None:
            raise LiveError("live_not_found", "unknown live_id")
        if s.state == "closed" or s._closing is not None:
            raise LiveError(
                "live_closed", f"live session is closed ({s.close_reason or s._closing})"
            )
        if s.handle is not None:
            # 新連線先關舊的：舊連線收到 closed（superseded）就不要重連（C1f「同一個 live_id 再接上」）
            s.handle._deliver(s.stamp(event("closed", reason="superseded")))
            s.handle._end()
        s.handle, s.transport, s.state = LiveHandle(s), transport_name, "live"
        s.quiet_since = s.last_stats = time.monotonic()
        s.emit(
            event(
                "hello",
                live_id=s.live_id,
                exercise=s.exercise,
                transport=transport_name,
                resumed=s._attached_once,
                set=s.set,
                count=s.count,
                schema_version=SCHEMA_VERSION,
            )
        )
        s._attached_once = True
        return s.handle

    async def close(self, live_id: str, reason: str = "stopped") -> LiveSession | None:
        """結束一場（已結束的不變）；找不到回 None。"""
        s = self.get(live_id)
        if s is not None:
            await self._close(s, reason)
        return s

    async def aclose(self) -> None:
        if self.current is not None:
            await self._close(self.current, "shutdown")

    async def _detach(self, h: LiveHandle) -> None:
        h._end()
        s = h.session
        if s.handle is h and s.state != "closed":
            s.handle, s.state, s.quiet_since = None, "disconnected", time.monotonic()

    async def _close(self, s: LiveSession, reason: str) -> None:
        """先讓引擎收尾（error 以外），再 closed、收拾。同一場又被關，後到的等先到的關完。"""
        if s.state == "closed":
            return
        if s._closing is not None:
            await s._done.wait()
            return
        s._closing = reason
        try:
            if reason != "error":
                await self._finish_engine(s)
        except BaseException:  # 呼叫的人被取消：照樣關掉，收拾交給背景
            if self._shut(s, reason):
                self._spawn(self._cleanup(s))
            s._done.set()
            raise
        shut = self._shut(s, reason)
        s._done.set()
        if shut:
            await self._cleanup(s)

    async def _finish_engine(self, s: LiveSession) -> None:
        """取消 run()，最多等 CLEANUP_SEC 秒；它在取消路上 emit 的（例：set_end）會在 closed 之前送出。"""
        t = s._engine_task
        if t is None or t.done() or t is asyncio.current_task():
            return
        t.cancel()
        await asyncio.wait([t], timeout=CLEANUP_SEC)

    def _shut(self, s: LiveSession, reason: str) -> bool:
        """同步：發 closed、狀態改 closed、取消背景工作、丟掉影格。已經關了回 False。"""
        if s.state == "closed":
            return False
        s.emit(event("closed", reason=reason))
        s.state, s.close_reason, s.closed_mono = "closed", reason, time.monotonic()
        if s.handle is not None:
            s.handle._end()
        for t in s._tasks:
            if t is not asyncio.current_task():
                t.cancel()
        s.slot.clear()
        s.ring.clear()
        if self.current is s:
            self.current = None
        self._closed[s.live_id] = s
        while len(self._closed) > KEEP_CLOSED:
            self._closed.popitem(last=False)
        return True

    async def _cleanup(self, s: LiveSession) -> None:
        """等引擎與看門停下、叫傳輸關連線；各最多 CLEANUP_SEC 秒，卡住只記一行。"""
        others = [t for t in s._tasks if t is not asyncio.current_task()]
        if others:
            _, pending = await asyncio.wait(others, timeout=CLEANUP_SEC)
            if pending:
                print(f"[live] {len(pending)} task(s) ignored cancel", file=sys.stderr)
        transport = self.transports.get(s.transport or "")
        if transport is not None:
            try:
                await asyncio.wait_for(transport.close(s.live_id), CLEANUP_SEC)
            except Exception as e:  # 傳輸關不掉不影響總機
                print(f"[live] {s.transport}.close failed: {type(e).__name__}", file=sys.stderr)

    def _spawn(self, coro: Coroutine) -> asyncio.Task:
        t = asyncio.get_running_loop().create_task(coro)
        if self._task_set is not None:
            self._task_set.add(t)
            t.add_done_callback(self._task_set.discard)
        return t

    async def _run_engine(self, s: LiveSession, engine: LiveEngine, ctx: LiveContext) -> None:
        try:
            await engine.run(ctx)
            msg = "engine stopped"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            msg = " ".join(f"{type(e).__name__}: {e}".split())[:200]
        if s._closing is not None:  # 總機要它停（它吞掉了取消）：不算引擎出錯
            return
        s.emit(event("error", code="engine_error", message=msg))
        await self._close(s, "error")

    async def _watch(self, s: LiveSession) -> None:
        st = self.settings
        tick = max(0.02, min(st.stall_sec, st.idle_close_sec, st.resume_sec, STATS_EVERY_SEC) / 5)
        while True:
            await asyncio.sleep(tick)
            now = time.monotonic()
            quiet = now - s.quiet_since  # 判斷到關掉之間不 await，不會被接回插隊
            if s.state == "disconnected":
                if quiet >= st.resume_sec:
                    await self._close(s, "idle")
                    return
            elif quiet >= st.idle_close_sec:
                await self._close(s, "expired" if s.state == "waiting" else "idle")
                return
            elif s.state == "live" and quiet >= st.stall_sec:
                s.state = "stalled"
                s.emit(event("stalled", idle_sec=round(quiet, 1)))
            if s.handle is not None and now - s.last_stats >= STATS_EVERY_SEC:
                s.last_stats = now
                s.emit(event("stats", **s.counts()))
