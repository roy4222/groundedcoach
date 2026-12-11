"""即時計次引擎（D14a）：邊做邊數次數，一組做完自動存成一場並交給固定流程產報告。

實作 D7b1 的引擎插槽 `LiveEngine.run(ctx)`；總機用 GC_LIVE_ENGINE 指到這個模組，呼叫
`create_engine()` 拿一個引擎。一場即時（一支手機的一次連線）裡可以做好幾組。

每一輪：處理手機的控制訊息 → 拿最新一幀（拿不到就等一下，順便看計時）→ 丟到工作執行緒做
姿勢＋計次（D2a2 的 FrameProcessor，和上傳同一份）→ 完成一下就送 rep_counted、問提示插槽 →
看這一組結束了沒（set_end.py）→ 每秒送一則 stats。逐幀不走 MCP（延遲）；一組開始時經 MCP 取標準
與個人化設定交給提示插槽；一組結束後的報告由固定流程自己經 MCP 呼叫各站（finalize.py）。

下行事件（一則一個 dict，type 是事件名；欄位照 C1f 草稿，C1f 定案後以合約為準）：
  rep_counted   set、count（這一組第幾下）、rep、t_start、t_end
  cue           提示插槽回的每一則，加上 set
  set_end       set、session_id、reason（timer｜end_set｜closed）、reps，加上插槽的 on_set_end()
  report_ready  set、session_id、job_id
  set_discarded set、reason（no_reps｜too_few_reps）、trigger、reps；不存檔
  stats         received、dropped（總機的）、processed、fps、lag_ms_p95、set、reps
  error         code（save_failed｜report_unavailable｜report_failed）、message、session_id
引擎被取消時（總機關場）：進行中的一組夠下數就存，但不產報告、不送事件。
GC_LIVE_TIMING=1 時 rep_counted 與 cue 多帶 timing：t_recv、t_pose_done、t_emit。
時間一律用 time.monotonic（和傳輸蓋 Frame.t_recv 的時鐘相同；只拿來相減，不是牆上時間）。

提示插槽（D14b 實作，本檔只定介面）：模組 `groundedcoach.stream.engine.cue_policy` 存在就載入，
要有 `create(ctx: CueContext) -> 物件`，物件要有：
  `on_rep(row: RepRow, now: float) -> list[dict]`：每一下（算進去的）結束時呼叫，回要送出的提示。
      now＝偵測到這一下的時間（這一幀姿勢＋計次做完時），和影格的 t_recv 同一個時鐘；
      D14b 用它擋掉太晚的提示（GC_LIVE_CUE_MAX_LAG_SEC）。
  `on_set_end() -> dict`：每一組結束時呼叫（timer、end_set、closed 三種都算；丟掉的組也呼叫），
      回的欄位併進 set_end（例：cues_suppressed）。呼叫後這一組的提示狀態歸零：引擎下一組另外
      create 一個新的，插槽自己也要在這裡清掉跨組的狀態。
模組不在 ⇒ 不提示（NullCuePolicy，兩個呼叫都接受）。
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from groundedcoach.config import Settings, load_settings
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.state_machine import PAUSED, TOP
from groundedcoach.errors import GCError
from groundedcoach.stream.engine.finalize import (
    ReportMaker,
    ReportOutcome,
    ReportUnavailable,
    pipeline_report,
)
from groundedcoach.stream.engine.session import LiveSet
from groundedcoach.stream.engine.set_end import (
    END_CLOSED,
    END_CONTROL,
    END_TIMER,
    SetEndTimer,
    discard_reason,
)
from groundedcoach.stream.engine.settings import LiveEngineSettings, load_engine_settings

logger = logging.getLogger(__name__)

CUE_POLICY_MODULE = "groundedcoach.stream.engine.cue_policy"
POLL_SEC = 0.25  # 沒有新的一幀時，最多等多久就回頭看控制訊息與計時
STATS_EVERY_SEC = 1.0
CONTEXT_TIMEOUT_SEC = 10.0
_CLOSED = object()

__all__ = [
    "CUE_POLICY_MODULE",
    "CueContext",
    "LiveCountEngine",
    "NullCuePolicy",
    "create_engine",
    "load_cue_policy",
    "mcp_set_context",
]


# ---------------------------------------------------------------- 提示插槽


@dataclass(frozen=True)
class CueContext:
    exercise: str
    rules: ExerciseRules | None
    standards: dict | None  # gc://standards/rules/{exercise} 的內容；取不到 ⇒ None
    profile: dict | None  # profile_get 的內容；取不到 ⇒ None
    user_id: str | None = None
    set_index: int = 1


class NullCuePolicy:
    def on_rep(self, row, now: float | None = None) -> list[dict]:
        return []

    def on_set_end(self) -> dict:
        return {}


def _find_module(name: str):
    if name in sys.modules:
        return sys.modules[name]  # None ⇒ 被刻意擋掉
    try:
        spec = importlib.util.find_spec(name)
    except (ModuleNotFoundError, ValueError):
        return None
    return importlib.import_module(name) if spec is not None else None


def load_cue_policy(ctx: CueContext, module: str = CUE_POLICY_MODULE):
    """模組不在 ⇒ NullCuePolicy；模組在但沒有 create ⇒ GCError（部署前就該修）。"""
    mod = _find_module(module)
    if mod is None:
        return NullCuePolicy()
    create = getattr(mod, "create", None)
    if not callable(create):
        raise GCError(f"{module} must define create(ctx: CueContext) -> cue policy")
    return create(ctx)


# ---------------------------------------------------------------- 一組開始時經 MCP 取的東西


async def mcp_set_context(exercise: str, user_id: str | None) -> dict:
    """主 MCP server（同程序、記憶體內連線）讀標準與個人化設定；工具不在就跳過那一項。"""
    from fastmcp import Client

    from groundedcoach.mcp.main import build_main

    main = await asyncio.to_thread(build_main)
    out: dict[str, Any] = {"standards": None, "profile": None}
    async with Client(main) as c:
        res = await c.read_resource(f"gc://standards/rules/{exercise}")
        out["standards"] = json.loads(res[0].text)
        if user_id:
            names = {t.name for t in await c.list_tools()}
            if "profile_get" in names:
                got = await c.call_tool("profile_get", {"user_id": user_id})
                out["profile"] = got.structured_content
    return out


# ---------------------------------------------------------------- 引擎


def _default_backend(app: Settings):
    from groundedcoach.pipeline import make_pose_model

    return make_pose_model(app, fps=15.0)


class LiveCountEngine:
    """參數都可省略（正式用環境變數）；測試用來換掉姿勢後端、產報告的流程、時鐘。"""

    def __init__(
        self,
        *,
        settings: LiveEngineSettings | None = None,
        app_settings: Settings | None = None,
        backend_factory: Callable[[Settings], Any] | None = None,
        report_maker: ReportMaker | None = None,
        context_loader: Callable[[str, str | None], Awaitable[dict]] | None = None,
        clock: Callable[[], float] = time.monotonic,
        stats_every_sec: float = STATS_EVERY_SEC,
        counter_mode: str = "hysteresis",
    ):
        self.settings = settings
        self.app_settings = app_settings
        self.backend_factory = backend_factory or _default_backend
        self.report_maker = report_maker or pipeline_report
        self.context_loader = context_loader or mcp_set_context
        # 要和總機蓋 Frame.t_recv 的時鐘同一個：傳輸用 time.monotonic（PM 12/11，ROY-664）。
        # 換成 time.time 的話兩者差約 17 億秒，計時一到第一下就結束、timing 全錯。
        self.clock = clock
        self.stats_every_sec = stats_every_sec
        self.counter_mode = counter_mode

    async def run(self, ctx) -> None:
        await _LiveRun(self, ctx).main()


def create_engine() -> LiveCountEngine:
    return LiveCountEngine()


class _LiveRun:
    """一場即時的狀態（引擎物件本身不留狀態，可以重複用）。"""

    def __init__(self, eng: LiveCountEngine, ctx):
        self.eng, self.ctx = eng, ctx
        self.clock = eng.clock
        self.settings = eng.settings or load_engine_settings()
        self.app = eng.app_settings or load_settings()
        self.rules = load_exercise(ctx.exercise, self.app.exercises_dir)
        self.lang = getattr(ctx, "lang", None) or self.app.lang
        self.backend = None
        self.cur: LiveSet | None = None
        self.n_done = 0  # 已經結束（存了或丟了）的組數
        self.timer = SetEndTimer(self.settings.set_end_sec)
        self.policy = None
        self.reports: set[asyncio.Task] = set()
        self.set_context: dict = {}  # 一組開始時經 MCP 取的標準與個人化設定（整場共用）
        self.processed = 0
        self._win_n = 0
        self._win_lags: list[float] = []
        self._win_t0 = 0.0
        self._next_stats = 0.0

    async def main(self) -> None:
        # 先取標準、建姿勢後端，再開始逐幀：冷啟動的 import 不和計次搶 CPU。這段時間進來的影格
        # 由總機的「最新一幀」位置蓋掉（記 dropped），不會堆積。
        context_task = asyncio.create_task(self._load_context())
        try:
            self.backend = await asyncio.to_thread(self.eng.backend_factory, self.app)
        except BaseException:
            context_task.cancel()
            raise
        cancelled = False
        try:
            self.set_context = await context_task
            self.cur = self._new_set(opened=True)
            self._win_t0 = self.clock()
            self._next_stats = self._win_t0 + self.eng.stats_every_sec
            await self._loop()
        except asyncio.CancelledError:
            cancelled = True
            self._salvage()
            raise
        finally:
            if self.reports:
                if cancelled:
                    for t in self.reports:
                        t.cancel()
                await asyncio.gather(*list(self.reports), return_exceptions=True)
            try:  # 收尾的錯只記 log，不蓋掉原本的例外
                self.backend.close()
                if not cancelled:
                    await self._emit_stats()
            except Exception:
                logger.exception("live: cleanup failed")

    def _salvage(self) -> None:
        """引擎被取消（總機關場、程序要停）：進行中的一組夠下數就存（不產報告、不送事件），
        不夠就清掉它的關鍵幀。在取消的路上，不 await，直接同步做。"""
        cur = self.cur
        if cur is None or cur.closed:
            return
        try:
            if cur.opened and discard_reason(cur.counted, self.settings.min_reps) is None:
                cur.save(self.ctx.user_id)
                logger.warning(
                    "live: engine cancelled; saved set %s without report", cur.session_id
                )
            else:
                cur.discard()
        except Exception:
            logger.exception("live: could not save or discard set %s on cancel", cur.session_id)

    # ---- 主迴圈 ----
    async def _loop(self) -> None:
        while True:
            await self._handle_controls()
            frame = await self._next_frame()
            if frame is _CLOSED:
                await self._end_set(END_CLOSED)
                return
            now = self.clock()
            if frame is not None:
                out = await asyncio.to_thread(self.cur.push, frame)
                t_done = self.clock()
                self.processed += 1
                self._win_n += 1
                self._win_lags.append(t_done - frame.t_recv)
                if out.rep is not None and out.rep.counted:
                    await self._on_rep(out.rep, frame.t_recv, t_done)
                now = frame.t_recv
                await self._maybe_recycle()
            if self.timer.due(now):
                await self._end_set(END_TIMER)
            if self.clock() >= self._next_stats:
                await self._emit_stats()

    async def _next_frame(self):
        timeout = POLL_SEC
        left = self.timer.remaining(self.clock())
        if left is not None:
            timeout = min(timeout, max(left, 0.01))
        try:
            frame = await asyncio.wait_for(self.ctx.next_frame(), timeout)
        except (asyncio.TimeoutError, TimeoutError):  # 3.10 的 asyncio.TimeoutError 是另一個類別
            return None
        return _CLOSED if frame is None else frame

    async def _handle_controls(self) -> None:
        q = getattr(self.ctx, "controls", None)
        while q is not None:
            try:
                msg = q.get_nowait()
            except asyncio.QueueEmpty:
                return
            kind = msg.get("type") if isinstance(msg, Mapping) else msg
            if kind == END_CONTROL:
                await self._end_set(END_CONTROL)
            # 其他訊息（ping 等）是總機或傳輸的事

    # ---- 每一下 ----
    async def _on_rep(self, row, t_recv: float, t_done: float) -> None:
        cur = self.cur
        self.timer.on_rep(t_recv)
        timing = (t_recv, t_done)
        ev = {
            "type": "rep_counted",
            "set": cur.index,
            "count": cur.counted,
            "rep": row.rep,
            "t_start": row.t_start,
            "t_end": row.t_end,
        }
        await self._emit(ev, timing)
        try:
            cues = self._policy().on_rep(row, now=t_done) or []
        except Exception:  # 提示是附加功能：插槽壞了不能停掉計次
            logger.exception("live: cue policy on_rep failed")
            cues = []
        for cue in cues:
            await self._emit({**cue, "type": "cue", "set": cur.index}, timing)

    def _policy(self):
        if self.policy is None:
            got = self.set_context
            self.policy = load_cue_policy(
                CueContext(
                    exercise=self.ctx.exercise,
                    rules=self.rules,
                    standards=got.get("standards"),
                    profile=got.get("profile"),
                    user_id=self.ctx.user_id,
                    set_index=self.cur.index,
                )
            )
        return self.policy

    async def _load_context(self) -> dict:
        try:
            return await asyncio.wait_for(
                self.eng.context_loader(self.ctx.exercise, self.ctx.user_id), CONTEXT_TIMEOUT_SEC
            )
        except Exception as e:  # 標準取不到不擋計次：提示插槽拿到 None
            logger.warning("live: set context unavailable: %s", _one_line(e))
            return {}

    # ---- 一組的開始與結束 ----
    def _new_set(self, *, opened: bool) -> LiveSet:
        self.timer = SetEndTimer(self.settings.set_end_sec)
        self.policy = None
        return LiveSet(
            index=self.n_done + 1,
            exercise=self.ctx.exercise,
            rules=self.rules,
            backend=self.backend,
            app_settings=self.app,
            opened=opened,
            counter_mode=self.eng.counter_mode,
        )

    async def _maybe_recycle(self) -> None:
        """這一組一下都還沒算進去、又已經過了 GC_LIVE_SET_END_SEC：換一個新的 FrameProcessor。

        兩個目的：session 不會從休息時間算起；FrameProcessor 的逐幀累計（ratios、confs、pose_ms）
        不會在沒人做動作時一直長（ROY-684 審查建議 3）。有算進去的組會被計時結束，所以每一組都有上限。
        「開始了沒」照舊：第一組換了還是算開始，沒人入鏡時按 end_set 照樣送 set_discarded。
        """
        cur = self.cur
        if cur.counted or cur.last_t < self.settings.set_end_sec or cur.state not in (TOP, PAUSED):
            return
        await self._discard_quietly(cur)
        self.cur = self._new_set(opened=cur.opened)

    async def _discard_quietly(self, cur: LiveSet) -> None:
        try:
            await asyncio.to_thread(cur.discard)
        except Exception:  # 清不掉關鍵幀不影響計次
            logger.exception("live: could not discard set %s", cur.session_id)

    async def _end_set(self, trigger: str) -> None:
        cur = self.cur
        if not cur.opened:  # 上一組剛結束、下一組還沒開始：沒有東西可以結束
            if trigger == END_CLOSED:
                await self._discard_quietly(cur)
            return
        try:  # 三種結束都呼叫；下一組 _new_set 會換新的插槽（提示狀態歸零）
            extra = dict(self._policy().on_set_end() or {})
        except Exception:
            logger.exception("live: cue policy on_set_end failed")
            extra = {}
        reason = discard_reason(cur.counted, self.settings.min_reps)
        if reason is not None:
            await self._discard_quietly(cur)
            await self._emit(
                {
                    "type": "set_discarded",
                    "set": cur.index,
                    "reason": reason,
                    "trigger": trigger,
                    "reps": cur.counted,
                }
            )
        else:
            try:
                await asyncio.to_thread(cur.save, self.ctx.user_id)
            except Exception as e:  # 存不進去：告訴手機，這一場即時照樣往下一組走
                logger.exception("live: saving set %s failed", cur.session_id)
                await self._error("save_failed", e, cur.session_id, set=cur.index)
                await self._discard_quietly(cur)
            else:
                await self._emit(
                    {
                        **extra,
                        "type": "set_end",
                        "set": cur.index,
                        "session_id": cur.session_id,
                        "reason": trigger,
                        "reps": cur.counted,
                    }
                )
                task = asyncio.create_task(self._report(cur.index, cur.session_id))
                self.reports.add(task)
                task.add_done_callback(self.reports.discard)
        cur.closed = True
        self.n_done += 1
        if trigger != END_CLOSED:
            self.cur = self._new_set(opened=False)

    async def _report(self, index: int, session_id: str) -> None:
        try:
            outcome: ReportOutcome = await self.eng.report_maker(
                session_id=session_id,
                user_id=self.ctx.user_id,
                exercise=self.ctx.exercise,
                lang=self.lang,
            )
        except ReportUnavailable as e:
            await self._error("report_unavailable", e, session_id)
            return
        except Exception as e:
            logger.exception("live: report for %s failed", session_id)
            await self._error("report_failed", e, session_id)
            return
        if outcome.ok:
            await self._emit(
                {
                    "type": "report_ready",
                    "set": index,
                    "session_id": session_id,
                    "job_id": outcome.job_id,
                }
            )
        else:
            detail = outcome.error or {}
            await self._error("report_failed", detail.get("message") or "report job failed",
                              session_id, detail=detail)  # fmt: skip

    # ---- 送事件 ----
    async def _emit(self, ev: dict, timing: tuple[float, float] | None = None) -> None:
        if timing is not None and self.settings.timing:
            ev["timing"] = {"t_recv": timing[0], "t_pose_done": timing[1], "t_emit": self.clock()}
        r = self.ctx.emit(ev)
        if inspect.isawaitable(r):
            await r

    async def _error(self, code: str, err: object, session_id: str, **more) -> None:
        await self._emit(
            {
                "type": "error",
                "code": code,
                "message": _one_line(err),
                "session_id": session_id,
                **more,
            }
        )

    async def _emit_stats(self) -> None:
        hub = _hub_counts(self.ctx)
        now = self.clock()
        dt = max(now - self._win_t0, 1e-6)
        lags = self._win_lags
        await self._emit(
            {
                "type": "stats",
                "received": hub.get("received"),
                "dropped": hub.get("dropped"),
                "processed": self.processed,
                "fps": round(self._win_n / dt, 2),
                "lag_ms_p95": round(float(np.percentile(lags, 95)) * 1000, 1) if lags else None,
                "set": self.cur.index if self.cur is not None else None,
                "reps": self.cur.counted if self.cur is not None else 0,
            }
        )
        self._win_n, self._win_lags, self._win_t0 = 0, [], now
        self._next_stats = now + self.eng.stats_every_sec


def _hub_counts(ctx) -> dict:
    """總機的收到幀數與丟幀數（D7b1 的最新一幀位置在算）；拿不到就是 None。"""
    stats = getattr(ctx, "stats", None)
    got = stats() if callable(stats) else stats
    return dict(got) if isinstance(got, Mapping) else {}


def _one_line(err: object) -> str:
    text = str(err).strip() or type(err).__name__
    return text.splitlines()[0][:300]
