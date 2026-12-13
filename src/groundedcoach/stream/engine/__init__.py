"""即時計次引擎（D14a）：邊做邊數次數，一組做完自動存成一場並交給固定流程產報告。

實作 D7b1 的引擎插槽 `LiveEngine.run(ctx)`；總機用 GC_LIVE_ENGINE 指到這個模組，每一場呼叫一次
`make_engine()` 拿一個引擎。一場即時（一支手機的一次連線）裡可以做好幾組。

每一輪：處理手機的控制訊息 → 拿最新一幀（拿不到就等一下，順便看計時）→ 丟到工作執行緒做
姿勢＋計次（D2a2 的 FrameProcessor，和上傳同一份）→ 完成一下就送 rep_counted、問提示插槽 →
看這一組結束了沒（set_end.py）。逐幀不走 MCP（延遲）；一組開始時經 MCP 取標準
與個人化設定交給提示插槽；一組結束後的報告由固定流程自己經 MCP 呼叫各站（finalize.py）。

下行事件（一則一個 dict，格式照 C1f 的 LiveEvent：contracts/src/live.ts；seq、t 由總機蓋）：
  keypoints     kp（17 點 COCO，每點 [y, x, score]，夾到 0–1）、timing；給畫面疊骨架，前端不靠它計次。
                相鄰兩則至少隔 1/KEYPOINTS_MAX_HZ 秒（每秒最多 10 則）；看不到人（17 點沒有一點的
                score 到後端的 conf_min）就不送。
  rep_counted   set、count（這一組第幾下）、timing
  cue           提示插槽回的每一則，加上 set、timing
  set_end       set、count、session_id、reason（idle｜end_set｜closed）、cues_suppressed（插槽的 on_set_end()）
  report_ready  set、session_id
  set_discarded set、count、reason（no_reps｜too_few_reps）；不存檔
timing：GC_LIVE_TIMING=1 時是 {t_recv, t_pose_done, t_emit}，從 ctx.t0（建立場次）起算的秒數，和事件的 t
同一條時間軸；沒開是 null。hello、stats、pong、stalled、closed 是總機送的。
出錯：引擎不送 error（C1f 的 code 只有 bad_frame、bad_message、engine_error）。
  存檔失敗 ⇒ 清掉那一組的關鍵幀並丟例外，總機送 error（engine_error）再 closed（error）。
  產報告失敗或接不上 ⇒ 只記 log；session 已經存好，報告可以用一般的產報告端點另外觸發。
引擎被取消時（總機結束這一場：手機按停止、閒置、被新場次取代…）：總機會等最多 2 秒再送 closed，
引擎在 CANCEL_FINISH_SEC 秒內收尾（重的事丟工作執行緒，不卡事件迴圈）：進行中的一組照一般規則結束
（夠下數就存檔並送 set_end，reason 是 closed；不夠送 set_discarded）。產報告的工作不隨引擎取消，
在背景做完（closed 之後的 report_ready 總機會丟掉，手機用 session_id 取報告）。
已知限制：收尾時存檔失敗或超過時限，這一組只記 log，手機只收到 closed（C1f 在 closed 前沒有可送的）。
時間一律用 time.monotonic（和傳輸蓋 Frame.t_recv 的時鐘相同；只拿來相減，不是牆上時間）。

提示插槽（D14b 實作，本檔只定介面）：模組 `groundedcoach.stream.engine.cue_policy` 存在就載入，
要有 `create(ctx: CueContext) -> 物件`，物件要有：
  `on_rep(row: RepRow, now: float) -> list[dict]`：每一下（算進去的）結束時呼叫，回要送出的提示。
      now＝偵測到這一下的時間（這一幀姿勢＋計次做完時），和影格的 t_recv 同一個時鐘；
      D14b 用它擋掉太晚的提示（GC_LIVE_CUE_MAX_LAG_SEC）。
  `on_set_end() -> dict`：每一組結束時呼叫（idle、end_set、closed 三種都算；丟掉的組也呼叫），
      回 {"cues_suppressed": [...]}（C1f 的 SuppressedCue），引擎只取這個欄位放進 set_end（set_end 是
      strict，其他欄位不送）。呼叫後這一組的提示狀態歸零：引擎下一組另外 create 一個新的，
      插槽自己也要在這裡清掉跨組的狀態。
模組不在 ⇒ 不提示（NullCuePolicy，兩個呼叫都接受）。
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import logging
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from groundedcoach import contracts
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
    END_IDLE,
    SetEndTimer,
    discard_reason,
)
from groundedcoach.stream.engine.settings import LiveEngineSettings, load_engine_settings

logger = logging.getLogger(__name__)

CUE_POLICY_MODULE = "groundedcoach.stream.engine.cue_policy"
POLL_SEC = 0.25  # 沒有新的一幀時，最多等多久就回頭看控制訊息與計時
CONTEXT_TIMEOUT_SEC = 10.0
CANCEL_FINISH_SEC = 1.5  # 被取消時最多花幾秒收尾（D7b1 總機最多等 2 秒就送 closed）
KEYPOINTS_MAX_HZ = 10  # keypoints 事件每秒最多幾則（相鄰兩則至少隔 1/KEYPOINTS_MAX_HZ 秒）
KP_NDIGITS = 4  # kp 的值取到小數幾位（17×3 個數字，一則約 0.6 KB）
# 產報告的背景工作。不隨引擎取消（做完一組馬上按停止，報告照樣做完）；放在模組層級留住參照，
# 引擎物件不在了，工作也不會被回收。
_REPORT_TASKS: set[asyncio.Task] = set()

__all__ = [
    "CUE_POLICY_MODULE",
    "KEYPOINTS_MAX_HZ",
    "CueContext",
    "LiveCountEngine",
    "NullCuePolicy",
    "keypoints_payload",
    "load_cue_policy",
    "make_engine",
    "mcp_set_context",
]


def keypoints_payload(keypoints, conf_min: float) -> list[list[float]] | None:
    """FramePose.keypoints（17×3，[y, x, score]）→ C1f keypoints 事件的 kp；看不到人回 None。

    看不到人＝17 點沒有一點的 score ≥ conf_min（MediaPipe 沒抓到人時 17 點全 0）。
    C1f 要三個值都在 0–1：關節出畫面時模型給的略小於 0 或大於 1 的值夾到 0–1，NaN 當 0。
    形狀不是 17×3 也回 None（不送壞的事件）。
    """
    if keypoints is None:
        return None
    a = np.asarray(keypoints, dtype=np.float64)
    if a.shape != (17, 3):
        return None
    a = np.nan_to_num(a, nan=0.0, posinf=1.0, neginf=0.0)
    if not bool((a[:, 2] >= conf_min).any()):
        return None
    a = np.clip(a, 0.0, 1.0)
    return [[round(float(v), KP_NDIGITS) for v in row] for row in a]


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
        counter_mode: str = "hysteresis",
    ):
        self.settings = settings
        self.app_settings = app_settings
        self.backend_factory = backend_factory or _default_backend
        self.report_maker = report_maker or pipeline_report
        self.context_loader = context_loader or mcp_set_context
        # 要和總機蓋 Frame.t_recv、ctx.t0 的時鐘同一個：傳輸用 time.monotonic（PM 12/11，ROY-664）。
        # 換成 time.time 的話兩者差約 17 億秒，計時一到第一下就結束、timing 全錯。
        self.clock = clock
        self.counter_mode = counter_mode

    async def run(self, ctx) -> None:
        await _LiveRun(self, ctx).main()


def make_engine() -> LiveCountEngine:
    """D7b1 的入口（GC_LIVE_ENGINE 指到這個模組）：總機每一場呼叫一次。"""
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
        t0 = getattr(ctx, "t0", None)  # D7b1：建立場次的 monotonic 時間，事件的 t 從這裡起算
        self.t0 = self.clock() if t0 is None else float(t0)
        self.backend = None
        self.kp_conf_min = 0.0  # 「看得到」的門檻（後端的 conf_min；建好後端才知道）
        self.kp_last: float | None = None  # 上一則 keypoints 的送出時間（clock）
        self.cur: LiveSet | None = None
        self.n_done = 0  # 已經結束（存了或丟了）的組數
        self.set_context: dict = {}  # 一組開始時經 MCP 取的標準與個人化設定（整場共用）
        self._reset_set_state()

    def _reset_set_state(self) -> None:
        self.timer = SetEndTimer(self.settings.set_end_sec)
        self.policy = None
        self.announced = 0  # 這一組送出去的 rep_counted 數
        self.ending: str | None = None  # 這一組正在結束（存檔中）：觸發是哪一種
        self.suppressed: list = []  # 這一組的 cues_suppressed（on_set_end 每組只呼叫一次）
        self.end_sent = False  # 這一組的 set_end 或 set_discarded 已經送出

    async def main(self) -> None:
        # 先取標準、建姿勢後端，再開始逐幀：冷啟動的 import 不和計次搶 CPU。這段時間進來的影格
        # 由總機的「最新一幀」位置蓋掉（記 dropped），不會堆積。
        context_task = asyncio.create_task(self._load_context())
        try:
            self.backend = await asyncio.to_thread(self.eng.backend_factory, self.app)
        except BaseException:
            context_task.cancel()
            raise
        # 和 FrameProcessor 同一個門檻：後端自己的 conf_min，沒有才用規則檔的
        conf_min = getattr(self.backend, "conf_min", None)
        self.kp_conf_min = float(
            conf_min if conf_min is not None else self.rules.counter["conf_min"]
        )
        try:
            self.set_context = await context_task
            self.cur = self._new_set(opened=True)
            await self._loop()
        except asyncio.CancelledError:
            # 總機要結束這一場：在總機送 closed 之前收尾（有時限；再被取消就不管了）
            try:
                await asyncio.wait_for(self._end_set_on_cancel(), CANCEL_FINISH_SEC)
            except asyncio.CancelledError:
                raise
            except Exception:  # 含逾時
                logger.exception(
                    "live: ending set %s on cancel failed", self.cur and self.cur.index
                )
            raise
        finally:
            try:  # 收尾的錯只記 log，不蓋掉原本的例外
                self.backend.close()
            except Exception:
                logger.exception("live: closing the pose backend failed")

    # ---- 主迴圈 ----
    async def _loop(self) -> None:
        while True:
            await self._handle_controls()
            frame = await self._next_frame()
            now = self.clock()
            if frame is not None:
                out = await asyncio.to_thread(self.cur.push, frame)
                t_done = self.clock()
                self._maybe_keypoints(out.pose, frame.t_recv, t_done)
                if out.rep is not None and out.rep.counted:
                    self._on_rep(out.rep, frame.t_recv, t_done)
                now = frame.t_recv
                await self._maybe_recycle()
            if self.timer.due(now):
                await self._end_set(END_IDLE)

    async def _next_frame(self):
        """最新一幀；等不到（最多 POLL_SEC，計時快到時更短）回 None，回頭看控制訊息與計時。"""
        timeout = POLL_SEC
        left = self.timer.remaining(self.clock())
        if left is not None:
            timeout = min(timeout, max(left, 0.01))
        try:
            return await asyncio.wait_for(self.ctx.next_frame(), timeout)
        except (asyncio.TimeoutError, TimeoutError):  # 3.10 的 asyncio.TimeoutError 是另一個類別
            return None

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

    # ---- 每一幀 ----
    def _maybe_keypoints(self, pose, t_recv: float, t_done: float) -> None:
        """這一幀的骨架給畫面疊圖：看不到人、或離上一則不到 1/KEYPOINTS_MAX_HZ 秒就不送。

        節流看的是送出那一刻的時鐘（緊接著交給總機），不是姿勢做完的時間。
        """
        kp = keypoints_payload(getattr(pose, "keypoints", None), self.kp_conf_min)
        if kp is None:
            return
        now = self.clock()
        if self.kp_last is not None and now - self.kp_last < 1.0 / KEYPOINTS_MAX_HZ:
            return
        self.kp_last = now
        self._emit({"type": "keypoints", "kp": kp, "timing": self._timing(t_recv, t_done)})

    # ---- 每一下 ----
    def _on_rep(self, row, t_recv: float, t_done: float) -> None:
        cur = self.cur
        self.timer.on_rep(t_recv)
        self.announced = cur.counted
        timing = self._timing(t_recv, t_done)
        self._emit(
            {"type": "rep_counted", "set": cur.index, "count": cur.counted, "timing": timing}
        )
        try:
            cues = self._policy().on_rep(row, now=t_done) or []
        except Exception:  # 提示是附加功能：插槽壞了不能停掉計次
            logger.exception("live: cue policy on_rep failed")
            cues = []
        for cue in cues:
            timing = self._timing(t_recv, t_done)
            self._emit({**cue, "type": "cue", "set": cur.index, "timing": timing})

    def _timing(self, t_recv: float, t_done: float) -> dict | None:
        """C1f 的 timing：從 ctx.t0 起算，和事件的 t 同一條時間軸；沒開 GC_LIVE_TIMING 是 null。"""
        if not self.settings.timing:
            return None

        def rel(t: float) -> float:  # 和總機蓋的 t 一樣取到小數 3 位：t_emit 不會比事件的 t 晚
            return round(max(t - self.t0, 0.0), 3)

        return {"t_recv": rel(t_recv), "t_pose_done": rel(t_done), "t_emit": rel(self.clock())}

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
        self._reset_set_state()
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
            return
        self.ending = trigger
        suppressed = self._cues_suppressed()
        reason = discard_reason(cur.counted, self.settings.min_reps)
        if reason is not None:
            self._send_discarded(cur, reason)
            await self._discard_quietly(cur)
        else:
            try:
                await asyncio.to_thread(cur.save, self.ctx.user_id)
            except Exception as e:
                # C1f 沒有「這一組沒存成、照樣往下」的事件：讓這一場以 engine_error 結束（總機送）
                await self._discard_quietly(cur)
                raise GCError(f"saving set {cur.index} failed: {_one_line(e)}") from e
            self._send_set_end(cur, trigger, suppressed)
        self.n_done += 1
        self.cur = self._new_set(opened=False)

    async def _end_set_on_cancel(self) -> None:
        """引擎被取消時收尾（main 用 CANCEL_FINISH_SEC 限時）。重的事丟工作執行緒，不卡事件迴圈。"""
        cur = self.cur
        if cur is None or self.end_sent:
            return
        # 不再收幀：等工作執行緒裡進行中的 push、save 做完，之後 counted、saved 才是最終值
        await asyncio.to_thread(cur.seal)
        trigger = self.ending
        if trigger is None:  # 不是在結束一組的途中被取消：這一組照一般規則以 closed 結束
            self._announce_missing_reps()
            if not cur.opened:
                await self._discard_quietly(cur)
                return
            trigger = END_CLOSED
            suppressed = self._cues_suppressed()
            reason = discard_reason(cur.counted, self.settings.min_reps)
            if reason is not None:
                self._send_discarded(cur, reason)
                await self._discard_quietly(cur)
                return
        else:  # 正在存檔時被取消（丟掉的那條路在 await 之前就送了 set_discarded）
            suppressed = self.suppressed
        try:  # 工作執行緒已經存好的不會再寫；存失敗過的不再試
            await asyncio.to_thread(cur.save, self.ctx.user_id)
        except Exception:
            logger.exception("live: saving set %s on cancel failed", cur.session_id)
            await self._discard_quietly(cur)
            return
        self._send_set_end(cur, trigger, suppressed)

    def _announce_missing_reps(self) -> None:
        """取消時工作執行緒正好算完一下：已經算進這一組、rep_counted 還沒送，補送（沒量到延遲，timing 是 null）。"""
        cur = self.cur
        while self.announced < cur.counted:
            self.announced += 1
            self._emit(
                {"type": "rep_counted", "set": cur.index, "count": self.announced, "timing": None}
            )

    def _cues_suppressed(self) -> list:
        """這一組結束：呼叫插槽的 on_set_end（每組一次），只取 cues_suppressed（C1f 的 set_end 是 strict）。"""
        try:
            got = self._policy().on_set_end() or {}
        except Exception:
            logger.exception("live: cue policy on_set_end failed")
            got = {}
        out = got.get("cues_suppressed", []) if isinstance(got, Mapping) else []
        if not isinstance(out, list):
            logger.warning("live: cue policy cues_suppressed is %s, not a list", type(out).__name__)
            out = []
        self.suppressed = out
        return out

    def _send_discarded(self, cur: LiveSet, reason: str) -> None:
        self._emit(
            {"type": "set_discarded", "set": cur.index, "count": cur.counted, "reason": reason}
        )
        self.end_sent = True

    def _send_set_end(self, cur: LiveSet, trigger: str, suppressed: list) -> None:
        ev = {
            "type": "set_end",
            "set": cur.index,
            "count": cur.counted,
            "session_id": cur.session_id,
            "reason": trigger,
            "cues_suppressed": suppressed,
        }
        if suppressed and (bad := _suppressed_problems(ev)):
            # 插槽（D14b）給的不合 C1f：手機的合約檢查會整則擋掉 set_end，所以只丟掉這一欄
            logger.warning("live: cues_suppressed does not match C1f, sent as []: %s", bad[:3])
            ev["cues_suppressed"] = []
        self._emit(ev)
        self.end_sent = True
        report = _report(
            self.eng.report_maker,
            self.ctx.emit,
            index=cur.index,
            session_id=cur.session_id,
            user_id=self.ctx.user_id,
            exercise=self.ctx.exercise,
            lang=self.lang,
        )  # 只帶要用的值：報告做完之前，不留住姿勢後端與這一組的 FrameProcessor
        task = asyncio.get_running_loop().create_task(report)
        _REPORT_TASKS.add(task)
        task.add_done_callback(_REPORT_TASKS.discard)

    # ---- 送事件 ----
    def _emit(self, ev: dict) -> None:
        """交給總機（蓋 seq、t 後送給手機）；場次已經 closed 時總機會丟掉。"""
        self.ctx.emit(ev)


async def _report(maker: ReportMaker, emit, *, index: int, session_id: str, **job) -> None:
    """在背景產報告；做好送 report_ready。失敗只記 log（C1f 沒有對應的事件或錯誤代碼）。"""
    try:
        outcome: ReportOutcome = await maker(session_id=session_id, **job)
    except ReportUnavailable as e:
        logger.warning("live: report for %s not started (session is saved): %s",
                       session_id, _one_line(e))  # fmt: skip
        return
    except Exception:
        logger.exception("live: report for %s failed", session_id)
        return
    if outcome.ok:
        emit({"type": "report_ready", "set": index, "session_id": session_id})
    else:
        logger.warning("live: report job %s for %s failed: %s",
                       outcome.job_id, session_id, outcome.error)  # fmt: skip


def _suppressed_problems(set_end: dict) -> list[str]:
    """set_end 照 C1f 的 JSON Schema 驗（合約匯出檔不在就跳過），加上時間軸的「只指已算到的下」。"""
    out = []
    if contracts.has_schema("live_event"):
        out += contracts.validate("live_event", {**set_end, "seq": 1, "t": 0.0})
    for x in set_end["cues_suppressed"]:
        reps = x.get("reps") if isinstance(x, Mapping) else None
        if isinstance(reps, list) and reps and all(isinstance(r, int) for r in reps):
            if max(reps) > set_end["count"]:
                out.append(f"reps {reps} goes past rep {set_end['count']}")
    return out


def _one_line(err: object) -> str:
    text = str(err).strip() or type(err).__name__
    return text.splitlines()[0][:300]
