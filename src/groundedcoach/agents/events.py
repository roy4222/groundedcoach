"""進度事件（D1d）：一則一個 dict，欄位和合約 C1 的 ProgressEvent 是同一組。

每則都有全部 14 個鍵，不適用的填 None（合約慣例「不省略 key」）：
  seq（從 1 連續遞增）、ts（UTC ISO 8601，到毫秒，Z 結尾）、job_id、step_id、step_name、
  phase（start｜progress｜end｜mcp_call）、state（running｜done｜failed｜timeout｜skipped）、
  ms（只有 end 與 mcp_call 有）、progress（{current, total}）、error（{code, message}）、
  kind／name／ok（只有 mcp_call 有；kind 是 tool｜resource｜prompt）、
  stub（只有 mcp_call 有：MCP 回應的 meta 標了 stub＝true，沒標＝false；其他 phase 是 None）。
事件不放參數值、不放影像：這裡沒有任何收參數的欄位。
emit() 也照合約的跨欄位規則檢查（state 是 failed／timeout 才有 error、mcp_call 的 state 跟 ok 一致、
start／progress 是 running、progress 是 current ≤ total 的非負整數…），不合就丟 ValueError、不佔 seq。
"""

from __future__ import annotations

import copy
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Literal

logger = logging.getLogger(__name__)

Phase = Literal["start", "progress", "end", "mcp_call"]
State = Literal["running", "done", "failed", "timeout", "skipped"]
Kind = Literal["tool", "resource", "prompt"]

EVENT_KEYS: tuple[str, ...] = (
    "seq",
    "ts",
    "job_id",
    "step_id",
    "step_name",
    "phase",
    "state",
    "ms",
    "progress",
    "error",
    "kind",
    "name",
    "ok",
    "stub",
)
PHASES: tuple[str, ...] = ("start", "progress", "end", "mcp_call")
STATES: tuple[str, ...] = ("running", "done", "failed", "timeout", "skipped")
KINDS: tuple[str, ...] = ("tool", "resource", "prompt")

MESSAGE_MAX = 300

EventListener = Callable[[dict[str, Any]], None]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ms_since(t0: float) -> int:
    """t0 是 time.perf_counter() 的值；回整數毫秒。"""
    return round((time.perf_counter() - t0) * 1000)


def one_line(text: object, limit: int = MESSAGE_MAX) -> str:
    """錯誤訊息壓成一行：換行與連續空白變一個空白，超過 limit 字截斷。"""
    s = re.sub(r"\s+", " ", str(text)).strip()
    return s if len(s) <= limit else s[: limit - 1] + "…"


def _count(x: object, what: str) -> int:
    """合約 C1 的 Count：大於等於 0 的整數。2.0 這種整數值的浮點數收，0.5 不收。"""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise ValueError(f"progress.{what} 要是整數，收到 {x!r}")
    if isinstance(x, float):
        if not x.is_integer():
            raise ValueError(f"progress.{what} 要是整數，收到 {x!r}")
        x = int(x)
    if x < 0:
        raise ValueError(f"progress.{what} 不能是負數，收到 {x!r}")
    return x


def make_error(code: str, message: object) -> dict[str, str]:
    return {"code": str(code), "message": one_line(message)}


class EventLog:
    """一個工作（job）的事件序列。seq 由這裡發，D1e 自己發的事件（upload、done）也走同一個。

    listener 收到的是副本；listener 丟例外只記 log，不中斷工作。
    """

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.events: list[dict[str, Any]] = []
        self._seq = 0
        self._listeners: list[EventListener] = []

    @contextmanager
    def listen(self, listener: EventListener | None) -> Iterator[None]:
        if listener is None:
            yield
            return
        self._listeners.append(listener)
        try:
            yield
        finally:
            self._listeners.remove(listener)

    def emit(
        self,
        *,
        step_id: str | None,
        step_name: str | None,
        phase: Phase,
        state: State,
        ms: int | None = None,
        progress: dict[str, Any] | None = None,
        error: dict[str, str] | None = None,
        kind: Kind | None = None,
        name: str | None = None,
        ok: bool | None = None,
        stub: bool | None = None,
    ) -> dict[str, Any]:
        if phase not in PHASES:
            raise ValueError(f"phase 不合法：{phase!r}")
        if state not in STATES:
            raise ValueError(f"state 不合法：{state!r}")
        timed = phase in ("end", "mcp_call")
        if timed and ms is None:
            raise ValueError(f"{phase} 事件一定要有 ms")
        if not timed and ms is not None:
            raise ValueError(f"{phase} 事件不放 ms")
        is_call = phase == "mcp_call"
        if is_call and (kind not in KINDS or not name or ok is None):
            raise ValueError("mcp_call 事件要有 kind（tool｜resource｜prompt）、name、ok")
        if not is_call and (kind is not None or name is not None or ok is not None):
            raise ValueError("kind／name／ok 只放在 mcp_call 事件")
        if is_call:
            stub = False if stub is None else stub  # 回應沒標 stub＝真的（合約：預設 false）
            if not isinstance(stub, bool):
                raise ValueError(f"mcp_call 事件的 stub 要是布林，收到 {stub!r}")
        elif stub is not None:
            raise ValueError("stub 只放在 mcp_call 事件")
        # 以下照合約 C1 ProgressEvent 的跨欄位規則（contracts/src/job.ts）
        if phase in ("start", "progress") and state != "running":
            raise ValueError(f"{phase} 事件的 state 要是 running")
        if phase == "end" and state == "running":
            raise ValueError("end 事件的 state 不能是 running")
        if is_call and state != ("done" if ok else "failed"):
            raise ValueError("mcp_call 成功時 state 是 done，失敗時是 failed")
        if (state in ("failed", "timeout")) != (error is not None):
            raise ValueError("state 是 failed／timeout 時才有 error，其他時候填 None")
        if phase == "progress" and progress is None:
            raise ValueError("progress 事件一定要有 progress")
        if progress is not None:
            current = _count(progress["current"], "current")
            total = _count(progress["total"], "total")
            if current > total:
                raise ValueError(f"progress.current（{current}）不能大於 total（{total}）")
            progress = {"current": current, "total": total}
        if error is not None:
            error = make_error(error["code"], error["message"])

        self._seq += 1
        event: dict[str, Any] = {
            "seq": self._seq,
            "ts": utc_now_iso(),
            "job_id": self.job_id,
            "step_id": step_id,
            "step_name": step_name,
            "phase": phase,
            "state": state,
            "ms": ms,
            "progress": progress,
            "error": error,
            "kind": kind,
            "name": name,
            "ok": ok,
            "stub": stub,
        }
        self.events.append(event)
        for listener in list(self._listeners):
            try:
                listener(copy.deepcopy(event))
            except Exception:
                logger.exception("事件 listener 失敗（seq=%s），工作照跑", event["seq"])
        return event
