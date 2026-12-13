"""即時引擎測試的共用件：假報告、建引擎、照步驟跑一場。"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from groundedcoach.config import Settings
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.engine.finalize import ReportOutcome
from groundedcoach.stream.engine.settings import LiveEngineSettings
from tests.stream_engine.c1f import assert_c1f
from tests.stream_engine.fakes import FakeLiveContext, feed, stop
from tests.stream_engine.synth import AngleImageBackend


class FakeReports:
    """固定流程的替身：記下被要求產報告的 session，delay 秒後回成功（ok=False 回失敗）。"""

    def __init__(self, ok: bool = True, delay: float = 0.01):
        self.ok = ok
        self.delay = delay
        self.calls: list[dict] = []
        self.finished: list[str] = []  # 做完的 session_id（被取消的不算）

    async def __call__(self, **kw) -> ReportOutcome:
        self.calls.append(kw)
        await asyncio.sleep(self.delay)
        self.finished.append(kw["session_id"])
        err = None if self.ok else {"code": "failed", "message": "boom"}
        return ReportOutcome(kw["session_id"], job_id="job_fake", ok=self.ok, error=err)

    async def wait_idle(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        while len(self.finished) < len(self.calls) and time.monotonic() < deadline:
            await asyncio.sleep(0.01)


async def no_context(exercise: str, user_id: str | None) -> dict:
    return {}


def make_engine(
    runs_dir: Path,
    *,
    set_end_sec: float = 1.0,
    min_reps: int = 1,
    timing: bool = False,
    delay_sec: float = 0.0,
    reports=None,
    backends: list | None = None,
    **kw,
) -> LiveCountEngine:
    def backend_factory(_settings):
        b = AngleImageBackend(delay_sec)
        if backends is not None:
            backends.append(b)
        return b

    kw.setdefault("context_loader", no_context)
    return LiveCountEngine(
        settings=LiveEngineSettings(set_end_sec=set_end_sec, min_reps=min_reps, timing=timing),
        app_settings=Settings(data_dir=runs_dir.parent, runs_dir=runs_dir),
        backend_factory=backend_factory,
        report_maker=reports if reports is not None else FakeReports(),
        **kw,
    )


async def run_live(
    engine, steps, *, timeout: float = 60.0, close: str = "stopped", check_c1f: bool = True
) -> FakeLiveContext:
    """steps：依序執行的 (動作, 參數)。("frames", (影格, fps)) 照真實時間送；
    ("control", dict) 送一則手機訊息；("wait", 秒)；("until", (事件型別, 最多等幾秒))。
    最後照總機結束這一場（取消引擎、等它收尾、送 closed），再等背景的假報告做完。
    check_c1f：整段事件照 C1f 檢查（每則的欄位與 schema、時間軸的跨則規則）。"""
    ctx = FakeLiveContext()
    task = asyncio.create_task(engine.run(ctx))
    for kind, arg in steps:
        if kind == "frames":
            frames, fps = arg[0], arg[1]
            jpeg = len(arg) > 2 and arg[2] == "jpeg"
            ctx.late += await feed(ctx, frames, fps, jpeg=jpeg)
        elif kind == "control":
            ctx.control(arg)
        elif kind == "wait":
            await asyncio.sleep(arg)
        elif kind == "until":
            kind_, limit = arg
            deadline = time.monotonic() + limit
            while not ctx.of_type(kind_) and time.monotonic() < deadline and not task.done():
                await asyncio.sleep(0.05)
        else:
            raise ValueError(kind)
        if task.done():  # 引擎提早掛掉：直接把例外丟出來
            task.result()
    await asyncio.wait_for(stop(ctx, task, close), timeout)
    if isinstance(engine.report_maker, FakeReports):
        await engine.report_maker.wait_idle(5.0)
    if check_c1f:
        assert_c1f(ctx.events)
    return ctx


def saved_sessions(runs_dir: Path) -> list[Path]:
    """session 檔（D2a4 的逐幀序列 <id>.series.json 寫在同一個資料夾，不算）。"""
    return sorted(
        p for p in (runs_dir / "sessions").glob("*.json") if not p.name.endswith(".series.json")
    )
