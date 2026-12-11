"""流程總管（D1d）：照段號跑 agents/stations/ 底下的每一站，不用 LLM、不用 agent 框架。

- 站的檔名是 `<nn>_<名>.py`，`<nn>` 是兩位數段號：小的先跑；同段號在 parallel 模式一起跑
  （asyncio.gather，同一個 fastmcp.Client 同時發出多個呼叫），sequential 模式一站一站跑。
  加一站只要加一個檔。
- 段號分配寫在 agents/stations/__init__.py。
- 每站開始發 start、結束發 end（帶 state 與 ms）；被 skip_if 跳過的站只發一則 end（skipped）。
- 站丟例外 → 該站 failed，後面的站照跑；required 的站 failed 或 timeout → 這一段跑完後，
  後面的站全部標 skipped、只發一則 end（error 照合約 C1 填 None；原因 upstream_failed 記在
  StageRecord.error_code），job_state() 回 failed。
- 站超過 GC_ORCH_STATION_TIMEOUT（或站自己的 timeout_s）→ 取消該站，status 是 timeout。
- 整個工作被取消（一次或好幾次，例：anyio 的 cancel scope）→ 跑到一半的站一定補 end
  （failed＋cancelled）再往外丟；那一段的紀錄也接進 ctx.stages。
- 站的 end 發出前，還開著的 substep 先補 end（failed＋取消原因），然後關上這站的閘門：
  站不要吞掉 CancelledError，吞掉的話總管最多等 CANCEL_GRACE_S 秒，之後它發的事件一律丟掉。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.util
import inspect
import logging
import re
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from types import ModuleType
from typing import Any

from groundedcoach.agents.base import (
    CancelCode,
    JobContext,
    StageRecord,
    StepScope,
    bind_scope,
    station_error,
)
from groundedcoach.agents.events import EventListener, State, make_error, ms_since, utc_now_iso
from groundedcoach.agents.settings import Mode, load_mode, load_station_timeout, parse_mode
from groundedcoach.errors import GCError

logger = logging.getLogger(__name__)

STATION_FILE_RE = re.compile(r"^(\d{2})_([a-z0-9_]+)\.py$")
STATION_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
DEFAULT_STATIONS_DIR = Path(__file__).resolve().parent / "stations"
_DEFAULT_PACKAGE = "groundedcoach.agents.stations"
CANCEL_GRACE_S = 5.0
FAILED_STATES: tuple[State, ...] = ("failed", "timeout")


class StationLoadError(GCError, ValueError):
    """站的檔寫錯（沒有 station、缺屬性、名字重複…）。這是部署前就該修的錯，直接丟出來。"""


@dataclass(frozen=True)
class LoadedStation:
    stage: int
    path: Path
    station: Any

    @property
    def name(self) -> str:
        return self.station.name

    @property
    def timeout_s(self) -> float | None:
        return getattr(self.station, "timeout_s", None)


def _import_station_module(path: Path, *, in_package: bool) -> ModuleType:
    if in_package:
        return importlib.import_module(f"{_DEFAULT_PACKAGE}.{path.stem}")
    digest = hashlib.sha1(str(path.parent).encode()).hexdigest()[:10]
    mod_name = f"_gc_station_{digest}_{path.stem}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise StationLoadError(f"{path}: 載入失敗")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[mod_name]
        raise
    return module


def _validate(station: Any, path: Path) -> None:
    where = path.name
    name = getattr(station, "name", None)
    if not isinstance(name, str) or not STATION_NAME_RE.match(name):
        raise StationLoadError(f"{where}: station.name 要是小寫英數與底線，收到 {name!r}")
    display = getattr(station, "display_name", None)
    if not isinstance(display, str) or not display.strip():
        raise StationLoadError(f"{where}: station.display_name 要是非空字串")
    if not isinstance(getattr(station, "required", None), bool):
        raise StationLoadError(f"{where}: station.required 要是 bool")
    if not inspect.iscoroutinefunction(getattr(station, "run", None)):
        raise StationLoadError(f"{where}: station.run 要是 async def run(ctx)")
    skip_if = getattr(station, "skip_if", None)
    if skip_if is not None and not callable(skip_if):
        raise StationLoadError(f"{where}: station.skip_if 要能呼叫")
    timeout_s = getattr(station, "timeout_s", None)
    if timeout_s is not None and not (isinstance(timeout_s, (int, float)) and timeout_s > 0):
        raise StationLoadError(f"{where}: station.timeout_s 要是正數或 None")


def load_stations(stations_dir: Path | str | None = None) -> list[LoadedStation]:
    """掃 `<nn>_<名>.py`，照（段號、檔名）排好。其他 .py（例：__init__.py、_共用.py）不算站。"""
    base = Path(stations_dir).resolve() if stations_dir is not None else DEFAULT_STATIONS_DIR
    in_package = base == DEFAULT_STATIONS_DIR
    loaded: list[LoadedStation] = []
    seen: dict[str, Path] = {}
    for path in sorted(base.glob("*.py")):
        m = STATION_FILE_RE.match(path.name)
        if not m:
            continue
        module = _import_station_module(path, in_package=in_package)
        station = getattr(module, "station", None)
        if station is None:
            raise StationLoadError(f"{path.name}: 模組裡沒有 station")
        _validate(station, path)
        if station.name in seen:
            raise StationLoadError(
                f"{path.name}: station.name {station.name!r} 和 {seen[station.name].name} 重複"
            )
        seen[station.name] = path
        loaded.append(LoadedStation(stage=int(m.group(1)), path=path, station=station))
    loaded.sort(key=lambda s: (s.stage, s.path.name))
    return loaded


def job_state(records: Iterable[StageRecord]) -> str:
    """整個工作的結果：有 required 的站 failed 或 timeout 就是 failed，否則 done。"""
    failed = any(r.required and r.status in FAILED_STATES for r in records)
    return "failed" if failed else "done"


def _new_record(ls: LoadedStation) -> StageRecord:
    st = ls.station
    return StageRecord(
        name=st.name, display_name=st.display_name, stage=ls.stage, required=st.required
    )


def _finish(
    ctx: JobContext,
    record: StageRecord,
    state: State,
    ms: int,
    error: dict[str, str] | None = None,
    scope: StepScope | None = None,
) -> StageRecord:
    if scope is not None:
        scope.shut()  # 開著的 substep 先補 end，再關閘門
    record.status = state
    record.ms = ms
    if error is not None:
        record.error_code = error["code"]
        record.error = error["message"]
    ctx.events.emit(
        step_id=record.name,
        step_name=record.display_name,
        phase="end",
        state=state,
        ms=ms,
        error=error,
    )
    return record


async def _scoped_run(ls: LoadedStation, ctx: JobContext, scope: StepScope) -> None:
    # 在這個站自己的 task 裡設定 contextvar，不會漏到別站。
    bind_scope(scope)
    await ls.station.run(ctx)


async def _run_one(
    ctx: JobContext, ls: LoadedStation, timeout_s: float, sink: list[StageRecord]
) -> StageRecord:
    """跑一站。紀錄一結束就放進 sink：工作被取消時，run_stations 也拿得到這一段的紀錄。"""
    record = _new_record(ls)
    try:
        return await _run_station(ctx, ls, record, timeout_s)
    finally:
        if record.status != "pending":
            sink.append(record)


async def _run_station(
    ctx: JobContext, ls: LoadedStation, record: StageRecord, timeout_s: float
) -> StageRecord:
    skip_if = getattr(ls.station, "skip_if", None)
    if skip_if is not None:
        try:
            skip = skip_if(ctx)
            if inspect.isawaitable(skip):
                skip = await skip
        except Exception as exc:
            record.started_at = utc_now_iso()
            ctx.events.emit(
                step_id=record.name, step_name=record.display_name, phase="start", state="running"
            )
            err = station_error(exc)
            return _finish(ctx, record, "failed", 0, make_error("skip_if_error", err["message"]))
        if skip:
            return _finish(ctx, record, "skipped", 0)

    record.started_at = utc_now_iso()
    ctx.events.emit(
        step_id=record.name, step_name=record.display_name, phase="start", state="running"
    )
    scope = StepScope(ctx.events, record, record.name, record.display_name)
    t0 = time.perf_counter()
    task = asyncio.create_task(_scoped_run(ls, ctx, scope), name=f"station:{record.name}")
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout_s)
    except asyncio.CancelledError:
        # 整個工作被取消：先停這一站、一定補 end（收尾時又被取消也一樣），才往外丟
        ms = ms_since(t0)
        try:
            await _stop(task, scope, "cancelled")
        finally:
            _finish(ctx, record, "failed", ms, make_error("cancelled", "job cancelled"), scope)
        raise

    if not done:
        ms = ms_since(t0)  # 算到決定取消為止，不含寬限時間
        error = make_error("timeout", f"station exceeded {timeout_s:g}s timeout")
        try:
            await _stop(task, scope, "timeout")
        finally:
            _finish(ctx, record, "timeout", ms, error, scope)
        return record

    exc = task.exception() if not task.cancelled() else asyncio.CancelledError()
    if exc is None:
        return _finish(ctx, record, "done", ms_since(t0), scope=scope)
    if not isinstance(exc, Exception) and not isinstance(exc, asyncio.CancelledError):
        _finish(ctx, record, "failed", ms_since(t0), station_error(exc, scope), scope)
        raise exc  # KeyboardInterrupt、SystemExit 之類不吞
    return _finish(ctx, record, "failed", ms_since(t0), station_error(exc, scope), scope)


async def _stop(task: asyncio.Task, scope: StepScope, reason: CancelCode) -> None:
    """取消站的 task，最多等 CANCEL_GRACE_S 秒讓它收尾（substep 的 end、被砍的 mcp_call 照 reason 記）。

    等的時候又被取消（anyio 的 cancel scope 每個 await 都會重新取消）會直接丟出去；
    呼叫端用 finally 保證 end 一定發。
    """
    scope.gate.cancel(reason)
    task.cancel()
    await asyncio.wait({task}, timeout=CANCEL_GRACE_S)
    if not task.done():
        logger.warning(
            "站 %s 取消後 %.2f 秒仍未停止（吞掉了 CancelledError？）",
            scope.record.name,
            CANCEL_GRACE_S,
        )


def _skip_upstream(ctx: JobContext, ls: LoadedStation, cause: StageRecord) -> StageRecord:
    record = _finish(ctx, _new_record(ls), "skipped", 0)  # 合約 C1：skipped 的 error 填 None
    record.error_code = "upstream_failed"  # 原因只留在紀錄（給 log 與 D1e）
    record.error = f"required station {cause.name} {cause.status}"
    return record


async def run_stations(
    ctx: JobContext,
    *,
    stations_dir: Path | str | None = None,
    mode: Mode | str | None = None,
    on_event: EventListener | None = None,
) -> list[StageRecord]:
    """照段號跑完所有站，回每站的 StageRecord（照段號、檔名排）。

    mode 沒給就用 GC_ORCH_MODE（預設 parallel）；on_event 每則事件收到一份副本。
    回傳的紀錄也會接在 ctx.stages 後面；整個工作成功與否用 job_state(records)。
    """
    run_mode = parse_mode(mode) if mode is not None else load_mode()  # 有給 mode 就不讀環境變數
    default_timeout = load_station_timeout()
    stations = load_stations(stations_dir)
    order = {ls.name: i for i, ls in enumerate(stations)}
    records: list[StageRecord] = []
    blocker: StageRecord | None = None

    with ctx.events.listen(on_event):
        for _stage, group_iter in groupby(stations, key=lambda s: s.stage):
            group = list(group_iter)
            done: list[StageRecord] = []  # 照結束順序收；這一段結束（或被取消）時再照檔名排
            try:
                if blocker is not None:
                    done.extend(_skip_upstream(ctx, ls, blocker) for ls in group)
                elif run_mode == "parallel":
                    await asyncio.gather(
                        *(_run_one(ctx, ls, ls.timeout_s or default_timeout, done) for ls in group)
                    )
                else:
                    for ls in group:
                        await _run_one(ctx, ls, ls.timeout_s or default_timeout, done)
            finally:
                done.sort(key=lambda r: order[r.name])
                records.extend(done)
                ctx.stages.extend(done)
            if blocker is None:
                blocker = next((r for r in done if r.required and r.status in FAILED_STATES), None)
    return records
