"""即時引擎測試的共用件：假報告、建引擎、照步驟跑一場。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from groundedcoach.config import Settings
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.engine.finalize import ReportOutcome
from groundedcoach.stream.engine.settings import LiveEngineSettings
from tests.stream_engine.fakes import FakeLiveContext, feed
from tests.stream_engine.synth import AngleImageBackend


class FakeReports:
    """固定流程的替身：記下被要求產報告的 session，回成功。"""

    def __init__(self, ok: bool = True):
        self.ok = ok
        self.calls: list[dict] = []

    async def __call__(self, **kw) -> ReportOutcome:
        self.calls.append(kw)
        await asyncio.sleep(0.01)
        err = None if self.ok else {"code": "failed", "message": "boom"}
        return ReportOutcome(kw["session_id"], job_id="job_fake", ok=self.ok, error=err)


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


async def run_live(engine, steps, *, timeout: float = 60.0) -> FakeLiveContext:
    """steps：依序執行的 (動作, 參數)。("frames", (影格, fps)) 照真實時間送；
    ("control", dict) 送一則手機訊息；("wait", 秒)。最後關掉場次並等引擎結束。"""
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
        else:
            raise ValueError(kind)
        if task.done():  # 引擎提早掛掉：直接把例外丟出來
            task.result()
    ctx.close()
    await asyncio.wait_for(task, timeout)
    return ctx


def saved_sessions(runs_dir: Path) -> list[Path]:
    return sorted((runs_dir / "sessions").glob("*.json"))
