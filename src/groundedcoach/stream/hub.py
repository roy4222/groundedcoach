"""即時總機：一次只有一場、只留最新一幀、斷供偵測、斷線續接（ROY-619 D7b1）。

傳輸（D7b2 WebRTC、D7b3 WebSocket）的用法：

    session = await hub.create(exercise, user_id)   # 建立端點呼叫（要示範碼）
    handle = await hub.attach(live_id, "ws")         # 接上只認 live_id；錯了丟 LiveError
    handle.push(frame)                               # 收流迴圈只做這件事：不等待、不運算
    async for ev in handle.events(): ...             # 第一則 hello；收到 closed 或被換掉就結束
    handle.control({"type": "set_end"})              # 手機送來的控制訊息，交給引擎
    await handle.detach()                            # 斷線；GC_LIVE_RESUME_SEC 內可再 attach

- 一次一場：create 先把現在那一場關掉（closed，原因 superseded），並呼叫它的傳輸的 close。
- 同一場再 attach（續接或換傳輸）：舊 handle 的事件流結束；新的拿到 hello（resumed=true）
  和斷線期間的事件。引擎不重建，狀態延續。
- 接著卻 GC_LIVE_STALL_SEC 秒沒幀 → stalled；GC_LIVE_IDLE_CLOSE_SEC 秒沒幀 → closed（idle）。
  從沒接上的場次也照 idle 算，所以 live_id 有時效。
- 斷線超過 GC_LIVE_RESUME_SEC 沒接回 → closed（resume_timeout）。
- 結束後影格全部丟掉，只留最近幾場的狀態給 GET 查原因。全部在同一個 event loop 裡呼叫。
"""

from __future__ import annotations

import asyncio
import secrets
import sys
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable, Coroutine

from groundedcoach.errors import GCError
from groundedcoach.stream.engine_api import LiveContext, LiveEngine, event, resolve_engine
from groundedcoach.stream.frames import Frame, FrameRing, LatestSlot
from groundedcoach.stream.settings import LiveSettings, load_live_settings
from groundedcoach.stream.transports import LiveTransport, load_transports

FPS_WINDOW_SEC = 1.0
EVENT_BACKLOG = 256  # 每個 handle、斷線期間最多留幾則事件；滿了丟最舊的
CONTROL_QUEUE = 64
KEEP_CLOSED = 16  # 留幾場已結束的給 GET 查原因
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
        self._queue: deque[dict] = deque(maxlen=EVENT_BACKLOG)
        self._wake = asyncio.Event()

    def push(self, frame: Frame) -> bool:
        """不阻塞。這個 handle 已結束（被換掉、場次結束）就丟掉並回 False。"""
        if self.ended:
            return False
        self.session._on_frame(frame)
        return True

    async def events(self) -> AsyncIterator[dict]:
        while True:
            while self._queue:
                yield self._queue.popleft()
            if self.ended:
                return
            self._wake.clear()
            await self._wake.wait()

    def control(self, msg: dict) -> None:
        if not self.ended:
            q = self.session.controls
            if q.full():
                q.get_nowait()
            q.put_nowait(msg)

    async def detach(self) -> None:
        await self.session.hub._detach(self)

    def _deliver(self, ev: dict) -> None:
        if not self.ended:
            self._queue.append(ev)
            self._wake.set()

    def _end(self) -> None:
        self.ended = True
        self._wake.set()


class LiveSession:
    """一場即時。state：waiting（還沒接上）→ live ⇄ stalled ⇄ detached → closed。"""

    def __init__(self, hub: LiveHub, live_id: str, exercise: str, user_id: str) -> None:
        self.hub = hub
        self.live_id = live_id
        self.exercise = exercise
        self.user_id = user_id
        self.state = "waiting"
        self.close_reason: str | None = None
        self.transport: str | None = None
        self.handle: LiveHandle | None = None
        self.slot = LatestSlot()
        self.ring = FrameRing(hub.settings.ring_sec)
        self.controls: asyncio.Queue[dict] = asyncio.Queue(maxsize=CONTROL_QUEUE)
        self.frames_received = 0
        self.quiet_since = time.monotonic()  # 最後一幀、attach 或 detach 的時間
        self._recent: deque[float] = deque()
        self._backlog: deque[dict] = deque(maxlen=EVENT_BACKLOG)
        self._attached_once = False
        self._tasks: list[asyncio.Task] = []

    @property
    def fps(self) -> float:
        """最近一秒收到幾幀。"""
        self._trim(time.monotonic())
        return len(self._recent) / FPS_WINDOW_SEC

    def _trim(self, now: float) -> None:
        while self._recent and self._recent[0] < now - FPS_WINDOW_SEC:
            self._recent.popleft()

    def counts(self) -> dict:
        """收到幀數、每秒幀數、丟幀數（GET 與引擎的 ctx.stats() 用同一份）。"""
        return {
            "frames_received": self.frames_received,
            "fps": round(self.fps, 1),
            "frames_dropped": self.slot.dropped,
        }

    def public(self) -> dict:
        return {
            "live_id": self.live_id,
            "exercise": self.exercise,
            "user_id": self.user_id,
            "state": self.state,
            "close_reason": self.close_reason,
            "transport": self.transport,
            **self.counts(),
        }

    def emit(self, ev: dict) -> None:
        if self.state == "closed":
            return
        if self.handle is not None:
            self.handle._deliver(ev)
        else:
            self._backlog.append(ev)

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
        s = self.current
        if s is not None and secrets.compare_digest(s.live_id.encode(), live_id.encode()):
            return s
        return self._closed.get(live_id)

    # 改狀態的部分全部同步、中間不 await，所以在同一個 event loop 裡不用鎖也不會被插隊；
    # 只有收尾（等背景工作結束、叫傳輸關連線）會 await，而且有時限。

    async def create(self, exercise: str, user_id: str) -> LiveSession:
        engine = self.engine_factory()  # 先建好新引擎；建不起來就不動現在那一場
        if not isinstance(engine, LiveEngine):
            raise GCError(f"live engine {engine!r} has no async run(ctx)")
        old = self.current
        if old is not None:
            self._shut(old, "superseded")
        s = LiveSession(self, secrets.token_urlsafe(16), exercise, user_id)  # 128 位元
        ctx = LiveContext(
            exercise=exercise,
            user_id=user_id,
            slot=s.slot,
            ring=s.ring,
            controls=s.controls,
            emit=s.emit,
            stats=s.counts,
        )
        s._tasks = [self._spawn(self._run_engine(s, engine, ctx)), self._spawn(self._watch(s))]
        self.current = s
        if old is not None:
            await self._cleanup(old)
        return s

    async def attach(self, live_id: str, transport_name: str) -> LiveHandle:
        if transport_name not in self.transports:
            raise LiveError("unknown_transport", f"unknown transport {transport_name!r}")
        s = self.get(live_id)
        if s is None:
            raise LiveError("live_not_found", "unknown live_id")
        if s.state == "closed":
            raise LiveError("live_closed", f"live session is closed ({s.close_reason})")
        if s.handle is not None:
            s.handle._end()  # 新連線先關舊的
        h = LiveHandle(s)
        h._deliver(event("hello", live_id=s.live_id, exercise=s.exercise, resumed=s._attached_once))
        while s._backlog:
            h._deliver(s._backlog.popleft())
        s.handle, s.transport, s.state = h, transport_name, "live"
        s.quiet_since = time.monotonic()
        s._attached_once = True
        return h

    async def close(self, live_id: str, reason: str = "deleted") -> LiveSession | None:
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
            s.handle, s.state, s.quiet_since = None, "detached", time.monotonic()

    async def _close(self, s: LiveSession, reason: str) -> None:
        if self._shut(s, reason):
            await self._cleanup(s)

    def _shut(self, s: LiveSession, reason: str) -> bool:
        """同步：發 closed、狀態改 closed、取消背景工作、丟掉影格。已經關了回 False。"""
        if s.state == "closed":
            return False
        s.emit(event("closed", reason=reason))
        s.state, s.close_reason = "closed", reason
        if s.handle is not None:
            s.handle._end()
        for t in s._tasks:
            if t is not asyncio.current_task():
                t.cancel()
        s.slot.clear()
        s.ring.clear()
        s._backlog.clear()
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
            reason = "engine_done"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            msg = " ".join(f"{type(e).__name__}: {e}".split())[:200]
            s.emit(event("error", code="engine_error", message=msg))
            reason = "engine_error"
        await self._close(s, reason)

    async def _watch(self, s: LiveSession) -> None:
        st = self.settings
        tick = max(0.02, min(st.stall_sec, st.idle_close_sec, st.resume_sec) / 5)
        while True:
            await asyncio.sleep(tick)
            quiet = time.monotonic() - s.quiet_since  # 判斷到關掉之間不 await，不會被接回插隊
            if s.state == "detached":
                if quiet >= st.resume_sec:
                    await self._close(s, "resume_timeout")
                    return
            elif quiet >= st.idle_close_sec:
                await self._close(s, "idle")
                return
            elif s.state == "live" and quiet >= st.stall_sec:
                s.state = "stalled"
                s.emit(event("stalled", quiet_sec=round(quiet, 1)))
