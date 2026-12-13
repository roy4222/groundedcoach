"""分析工作：JobStore（job 快照與報告落檔）、runner（fixture／orchestrator）、執行一個 job。

檔案配置（都在 $GC_RUNS_DIR 底下）：
  jobs/<job_id>.json            job 快照：{"status": 合約 JobStatus, "request": 上傳時的欄位}
  jobs/<job_id>.events.jsonl    run log，一行一則進度事件（run_log.py）
  uploads/<job_id>/source<副檔名> 上傳的影片（routes/jobs.py 串流寫入）
報告（工作結束時加上 trace）不放這裡：正本交給 ROY-675（D5a）的存檔函式，
存在 $GC_DATA_DIR/users/<user_id>/reports（PM 12/11 決定，見 ReportStore）。

事件的欄位和總管（D1d）發的同一組，原樣落檔；只有 `seq` 由這裡重編：
API 自己發的 upload 佔第 1 則，總管的事件接著編，最後一則是 done。
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import importlib
import importlib.util
import json
import os
import re
import secrets
import sys
import threading
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from groundedcoach.api.run_log import EventRejected, RunLog, check_event
from groundedcoach.errors import GCError

ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # job_id、session_id：拿來當檔名，不能有 / 或 .

JOB_STATES = ("queued", "running", "done", "failed")
_STAGE_STATE = {"running": "running", "done": "done", "failed": "failed", "skipped": "skipped"}
MCP_CALL_KEYS = ("kind", "name", "ok", "stub")
TIMEOUT_MESSAGE = "station timed out"
INTERRUPTED = {"code": "interrupted", "message": "server restarted while the job was running"}
NO_REPORT = {"code": "no_report", "message": "pipeline finished without a report"}
# 收尾時還沒收到 end 的站（end 事件被拒寫之類）：記 failed，合約不准 done 時有 running／pending
STAGE_NO_END = {"code": "internal", "message": "step ended without an end event"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_iso(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def ms_between(start_iso: str, end_iso: str) -> int:
    return max(0, round((_parse_iso(end_iso) - _parse_iso(start_iso)).total_seconds() * 1000))


def valid_id(value: str) -> bool:
    return bool(ID_RE.match(value or ""))


def new_job_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"job_{stamp}_{secrets.token_hex(4)}"


def session_id_for(job_id: str) -> str:
    return "s_" + job_id.removeprefix("job_")


def make_event(
    job_id: str,
    step_id: str,
    step_name: str,
    phase: str,
    state: str,
    *,
    ms: int | None = None,
    progress: dict | None = None,
    error: dict | None = None,
    kind: str | None = None,
    name: str | None = None,
    ok: bool | None = None,
    stub: bool | None = None,
) -> dict:
    """一則事件（欄位同 D1d／合約 ProgressEvent）；seq 由 JobStore.on_event 填。

    kind、name、ok、stub 只有 mcp_call 有值，其他事件填 null（C1 審查 Q3(a)、ROY-727）。
    """
    ev = {
        "seq": None,
        "ts": now_iso(),
        "job_id": job_id,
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
    return ev


def normalize_event(event: dict, *, stub: bool = False) -> dict:
    """總管的事件對齊合約（C1 審查 Q3），不改名、不刪鍵：

    (a) 沒帶 kind、name、ok、stub 的補 null；mcp_call 的 stub 合約要布林，
        沒帶就補 runner 給的值（真站 false、D1c 假站／fixture runner true，ROY-727）；
    (c) state=timeout → state=failed＋error.code=timeout（原本的 message 留著）；
    合約 job.ts：只有 failed 有 error。跳過的站（D1d 的 upstream_failed）error 清成 null。
    """
    ev = dict(event)
    for k in MCP_CALL_KEYS:
        ev.setdefault(k, None)
    if ev.get("phase") == "mcp_call" and ev["stub"] is None:
        ev["stub"] = stub
    if ev.get("state") == "timeout":
        msg = (ev.get("error") or {}).get("message") or TIMEOUT_MESSAGE
        ev["state"] = "failed"
        ev["error"] = {"code": "timeout", "message": msg}
    if ev.get("state") == "failed" and not ev.get("error"):
        ev["error"] = {"code": "failed", "message": "step failed"}
    elif ev.get("state") != "failed":
        ev["error"] = None
    return ev


@dataclass(frozen=True)
class JobRequest:
    """上傳時就定下來的欄位；交給 runner（D1d 的 JobContext 用同名欄位）。"""

    job_id: str
    session_id: str
    user_id: str
    exercise: str
    lang: str
    video_ref: str  # 相對 $GC_RUNS_DIR 的路徑
    created_at: str
    options: dict[str, Any] = field(default_factory=dict)  # consent_cloud、compare


# ---- 事件 → 合約的步驟 ----


def _started_at(event: dict) -> str | None:
    """第一則就是 end（例：upload）時，開始時間＝ts 往前推 ms。"""
    ts, ms = event.get("ts"), event.get("ms")
    if event.get("phase") != "end" or not ts or not isinstance(ms, int | float):
        return ts
    t = _parse_iso(ts) - timedelta(milliseconds=ms)
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_stage(event: dict) -> dict:
    return {
        "id": event["step_id"],
        "name": {"en": event.get("step_name") or event["step_id"]},
        "state": "running",  # 第一則就是 end 時下面會改掉
        "started_at": _started_at(event),
        "ms": None,
        "progress": None,
        "mcp_tool": None,
        "tool_calls": [],
        "error": None,
    }


def apply_event(stages: list[dict], event: dict, *, stub: bool = False) -> None:
    """把一則事件套進步驟清單（照第一次出現的順序排）。done 不是步驟，不進清單。"""
    step_id = event.get("step_id")
    if not step_id or step_id == "done":
        return
    stage = next((s for s in stages if s["id"] == step_id), None)
    if stage is None:
        stage = _new_stage(event)
        stages.append(stage)
    phase = event.get("phase")
    if phase == "start":
        stage["state"] = "running"
        stage["started_at"] = event.get("ts") or stage["started_at"]
    elif phase == "progress":
        stage["progress"] = event.get("progress")
    elif phase == "mcp_call":
        call = {
            "kind": event.get("kind"),
            "name": event.get("name"),
            "ms": event.get("ms"),
            "ok": bool(event.get("ok")),
            "stub": bool(event["stub"]) if event.get("stub") is not None else stub,
        }
        stage["tool_calls"].append(call)
        if stage["mcp_tool"] is None and call["kind"] == "tool":
            stage["mcp_tool"] = call["name"]
    elif phase == "end":
        raw = event.get("state")
        stage["state"] = _STAGE_STATE.get(raw, "failed")
        stage["ms"] = event.get("ms")
        if event.get("progress") is not None:
            stage["progress"] = event["progress"]
        stage["error"] = event.get("error")


# ---- 報告存檔（ROY-675）----

REPORT_STORE_MODULE = "groundedcoach.store.sessions"  # ROY-675（D5a）


class ReportStore:
    """報告正本由 ROY-675 存在 $GC_DATA_DIR/users/<user_id>/reports；D1e 不再寫 runs/reports。

    照 ROY-675 票面的介面（同名 MCP 工具 session_save_report、session_get_report 的函式版）：
      save_report(user_id, session_id, report)、get_report(session_id) → dict（找不到回 None
      或丟 LookupError／FileNotFoundError）。
    模組在用到時才 import：ROY-675 還沒裝時 API 照樣啟動（進度端點可用），存報告那一步才失敗。
    """

    def __init__(self, module_name: str = REPORT_STORE_MODULE):
        self.module_name = module_name

    def available(self) -> bool:
        try:
            return importlib.util.find_spec(self.module_name) is not None
        except (ModuleNotFoundError, ValueError):
            return False

    def _module(self):
        return importlib.import_module(self.module_name)

    def save(self, user_id: str, session_id: str, report: dict) -> None:
        self._module().save_report(user_id, session_id, report)

    def get(self, session_id: str) -> dict | None:
        try:
            return self._module().get_report(session_id)
        except (LookupError, FileNotFoundError):
            return None


def report_save_error(exc: BaseException) -> dict:
    if isinstance(exc, ImportError):
        return {
            "code": "report_store_unavailable",
            "message": f"{REPORT_STORE_MODULE} (ROY-675) is not installed",
        }
    return {"code": "report_save_failed", "message": error_from_exc(exc)["message"]}


# ---- JobStore ----


class JobStore:
    """一個 job 一個 JSON 檔；事件落 run log 並更新快照。所有寫入在同一把鎖底下。"""

    def __init__(self, runs_dir: Path, reports: ReportStore | None = None):
        self.runs_dir = Path(runs_dir)
        self.jobs_dir = self.runs_dir / "jobs"
        self.reports = reports or ReportStore()
        self.sessions_dir = self.runs_dir / "sessions"
        self.run_log = RunLog(self.runs_dir)
        self._lock = threading.RLock()
        self._seq: dict[str, int] = {}

    # -- 路徑 --
    def _job_path(self, job_id: str) -> Path:
        return self.jobs_dir / f"{job_id}.json"

    def upload_dir(self, job_id: str) -> Path:
        return self.runs_dir / "uploads" / job_id

    # -- 讀寫 --
    def _load(self, job_id: str) -> dict | None:
        if not valid_id(job_id):
            return None
        p = self._job_path(job_id)
        if not p.is_file():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def _save(self, job_id: str, data: dict) -> None:
        _write_json(self._job_path(job_id), data)

    # -- 介面：create、on_event、finish、get --
    def create(self, req: JobRequest) -> dict:
        status = {
            "job_id": req.job_id,
            "state": "queued",
            "created_at": req.created_at,
            "total_ms": None,
            "session_id": None,
            "error": None,
            "stages": [],
        }
        with self._lock:
            if self._job_path(req.job_id).exists():
                raise GCError(f"job already exists: {req.job_id}")
            self._save(req.job_id, {"status": status, "request": asdict(req)})
        return copy.deepcopy(status)

    def on_event(self, job_id: str, event: dict, *, stub: bool = False) -> dict | None:
        """落一則事件並更新快照；回落檔的那則。

        不落檔、回 None（不中斷流程）：帶影像的事件；job 已結束後才到的事件
        （C1 審查 Q3(d)：failed 的 job 不能再冒出 running 的站，done 一定是最後一則）。
        """
        try:
            event = normalize_event(event, stub=stub)
            check_event(event)
        except EventRejected as e:
            print(f"[api] event rejected for {job_id}: {e}", file=sys.stderr)
            return None
        with self._lock:
            data = self._load(job_id)
            if data is None:
                raise GCError(f"job not found: {job_id}")
            if data["status"]["state"] in ("done", "failed") and event.get("step_id") != "done":
                print(
                    f"[api] late event dropped for finished job {job_id}: "
                    f"{event.get('step_id')}/{event.get('phase')}",
                    file=sys.stderr,
                )
                return None
            seq = self._seq.get(job_id)
            if seq is None:
                seq = self.run_log.last_seq(job_id)
            seq += 1
            ev = {"seq": seq, **{k: v for k, v in event.items() if k != "seq"}}
            ev.setdefault("job_id", job_id)
            self.run_log.append(job_id, ev)
            self._seq[job_id] = seq
            status = data["status"]
            if ev.get("step_id") != "done":
                apply_event(status["stages"], ev, stub=stub)
                if (
                    status["state"] == "queued"
                ):  # 上傳完成就算開始跑（合約：queued 時每站都 pending）
                    status["state"] = "running"
                self._save(job_id, data)
        return ev

    def finish(
        self,
        job_id: str,
        state: str,
        *,
        report: dict | None = None,
        error: dict | None = None,
    ) -> dict:
        """收尾：存報告（含 trace，經 ReportStore）→ 寫快照 → 發 done 事件。回最後的 JobStatus。

        報告存不進去 → job 改成 failed（report_store_unavailable／report_save_failed）。
        """
        if state not in ("done", "failed"):
            raise GCError(f"finish state must be done or failed, got {state!r}")
        with self._lock:
            data = self._load(job_id)
            if data is None:
                raise GCError(f"job not found: {job_id}")
            status, req = data["status"], data["request"]
            if status["state"] in ("done", "failed"):  # 已經收尾過：不再寫第二則 done
                return copy.deepcopy(status)
            end_ts = now_iso()
            total_ms = ms_between(status["created_at"], end_ts)
            if state == "done" and report is None:  # 合約：done 時一定有 session_id（報告）
                state, error = "failed", dict(NO_REPORT)
            # Q3(d)：job 結束時不能還有 running／pending 的站（done、failed 都一樣）。
            # 先收站再寫 trace，報告的 trace.stages 才和步驟清單一致。
            stage_error = (error if state == "failed" else None) or dict(STAGE_NO_END)
            for st in _close_open_stages(status["stages"], stage_error, end_ts):
                # 替收掉的站補一則 end：事件流照樣每站 start、end 各一則，照事件畫的前端不會一直轉
                ev = make_event(job_id, st["id"], st["name"]["en"], "end", "failed",
                                ms=st["ms"], error=st["error"])  # fmt: skip
                ev["ts"] = end_ts
                self.on_event(job_id, ev)
            if state == "done":
                sid = req["session_id"]
                trace = {
                    "job_id": job_id,
                    "total_ms": total_ms,
                    "stages": copy.deepcopy(status["stages"]),
                }
                # session_id、user_id 一律以 job 為準（站回的報告可能是範例，帶別人的 user_id）
                saved = {**report, "session_id": sid, "user_id": req["user_id"], "trace": trace}
                try:
                    self.reports.save(req["user_id"], sid, saved)
                except Exception as e:
                    traceback.print_exc(file=sys.stderr)
                    state, error = "failed", report_save_error(e)
                else:
                    status["session_id"] = sid
            status.update(state=state, total_ms=total_ms, error=error)
            self._save(job_id, data)
            done = make_event(job_id, "done", "Done", "end", state, ms=total_ms, error=error)
            done["ts"] = end_ts
            self.on_event(job_id, done)
            self._seq.pop(job_id, None)
            return copy.deepcopy(status)

    def get(self, job_id: str) -> dict | None:
        """合約的 JobStatus；id 不合法或不存在回 None（不合法時完全不碰檔案）。"""
        data = self._load(job_id)
        return None if data is None else data["status"]

    def get_request(self, job_id: str) -> JobRequest | None:
        data = self._load(job_id)
        return None if data is None else JobRequest(**data["request"])

    def events(self, job_id: str, after: int = 0) -> list[dict] | None:
        if self._load(job_id) is None:
            return None
        return self.run_log.read(job_id, after)

    def report(self, session_id: str) -> dict | None:
        """不合法的 id 不碰存檔層；ROY-675 沒裝時丟 ImportError（端點回 500 internal）。"""
        if not valid_id(session_id):
            return None
        return self.reports.get(session_id)

    def session(self, session_id: str) -> dict | None:
        return _read_json(self.sessions_dir, session_id)

    def recover_interrupted(self) -> list[str]:
        """啟動時呼叫：上次程序結束時還在 queued／running 的 job 一律標 failed（interrupted）。

        重啟不自動重跑；要重送由前端或 D7a3 決定。
        """
        if not self.jobs_dir.is_dir():
            return []
        fixed = []
        for p in sorted(self.jobs_dir.glob("*.json")):
            job_id = p.stem
            data = self._load(job_id)
            if data and data["status"]["state"] in ("queued", "running"):
                self.finish(job_id, "failed", error=dict(INTERRUPTED))
                fixed.append(job_id)
        return fixed


def _close_open_stages(stages: list[dict], error: dict, end_ts: str) -> list[dict]:
    """還在 pending／running 的站改成 failed（合約：failed 的站要有 started_at、ms、error）；回收掉的站。"""
    closed = []
    for st in stages:
        if st["state"] in ("pending", "running"):
            st["state"] = "failed"
            st["started_at"] = st["started_at"] or end_ts
            st["ms"] = ms_between(st["started_at"], end_ts)
            st["error"] = dict(error)
            closed.append(st)
    return closed


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(folder: Path, name: str) -> dict | None:
    if not valid_id(name):
        return None
    p = folder / f"{name}.json"
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


# ---- runner ----


class Runner(Protocol):
    kind: str

    async def run_job(self, job: JobRequest, store: JobStore) -> dict | None:
        """跑完回報告（合約 Report，trace 由 JobStore.finish 補）；失敗丟例外。"""
        ...


def _load_fixture(contracts_dir: Path, rel: str) -> dict:
    p = Path(contracts_dir) / "fixtures" / rel
    if not p.is_file():
        raise GCError(
            f"contract fixture not found: {p}（設 GC_CONTRACTS_DIR 或改用 GC_API_RUNNER）"
        )
    return json.loads(p.read_text(encoding="utf-8"))


class FixtureRunner:
    """不跑真的分析：照段號表的順序發一輪假事件，回合約的範例報告（工具呼叫都標 stub）。

    D1f 把預設改成 orchestrator 之後，這個 runner 留給前端開發與測試用。
    """

    kind = "fixture"
    REPORT_FIXTURE = "report/all_verified.json"
    SESSION_FIXTURE = "session/bicep_curl.json"
    # (step_id, 顯示名稱)：段號表裡讀標準（10）排在骨架（30）之前
    STAGES = (
        ("standards", "Read standards"),
        ("pose", "Pose"),
        ("count", "Count reps"),
        ("judge", "Ask decision model"),
        ("coach", "Write report"),
        ("verify", "Verify"),
        ("persist", "Save"),
    )

    def __init__(self, contracts_dir: Path, delay_ms: int = 0):
        self.contracts_dir = Path(contracts_dir)
        self.delay = max(0, delay_ms) / 1000
        # 啟動時就讀一次：範例檔不在就拒絕啟動，不要等到第一個 job 才失敗
        self._report = _load_fixture(self.contracts_dir, self.REPORT_FIXTURE)
        self._session = _load_fixture(self.contracts_dir, self.SESSION_FIXTURE)

    async def _emit(self, store: JobStore, ev: dict) -> None:
        store.on_event(ev["job_id"], ev, stub=True)
        await asyncio.sleep(self.delay)

    async def run_job(self, job: JobRequest, store: JobStore) -> dict:
        n_reps = len(self._report.get("reps") or []) or 1
        for step_id, name in self.STAGES:
            t0 = asyncio.get_running_loop().time()
            await self._emit(store, make_event(job.job_id, step_id, name, "start", "running"))
            calls = n_reps if step_id == "judge" else 1
            for i in range(1, calls + 1):
                c0 = asyncio.get_running_loop().time()
                await asyncio.sleep(0)
                c_ms = round((asyncio.get_running_loop().time() - c0) * 1000)
                await self._emit(
                    store,
                    make_event(
                        job.job_id, step_id, name, "mcp_call", "done",
                        ms=c_ms, kind="tool", name=f"fixture_{step_id}", ok=True, stub=True,
                    ),
                )  # fmt: skip
                if step_id == "judge":
                    progress = {"current": i, "total": n_reps}
                    await self._emit(
                        store,
                        make_event(
                            job.job_id, step_id, name, "progress", "running", progress=progress
                        ),
                    )
            ms = round((asyncio.get_running_loop().time() - t0) * 1000)
            await self._emit(store, make_event(job.job_id, step_id, name, "end", "done", ms=ms))
        ids = {"session_id": job.session_id, "user_id": job.user_id, "exercise": job.exercise}
        session = {**copy.deepcopy(self._session), **ids}
        _write_json(store.sessions_dir / f"{job.session_id}.json", session)
        return {**copy.deepcopy(self._report), **ids}


class JobFailed(GCError):
    """runner 判定整個工作失敗（不是程式錯）：execute 照 code、message 收尾，不印 traceback。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


MCP_HOOK = "groundedcoach.agents.runner"  # D1f：提供 open_mcp(job)


def _hook_open_mcp():
    try:
        mod = importlib.import_module(MCP_HOOK)
    except ModuleNotFoundError as e:
        if e.name != MCP_HOOK:  # 模組在但它 import 的東西壞了：讓錯誤出去
            raise
        return None
    return getattr(mod, "open_mcp", None)


class OrchestratorRunner:
    """接 D1d 的流程總管：建 JobContext → run_stations → job_state 判定 → 回 ctx.report。

    - 事件：ctx.events 的每一則經 on_event 交給 JobStore.on_event 落檔（seq 由 JobStore 重編，
      因為 upload、done 不經過 ctx.events；檔案裡 seq 連續、從 1 起）。
    - 結果：job_state(records) 是 failed → 丟 JobFailed，代碼與訊息取第一個失敗的 required 站；
      done 但 ctx.report 是空的 → execute 標 failed（no_report）。
    - MCP 連線：`open_mcp(job)` 回 async context manager，進去後給 McpCaller（job_id 同 job）。
      沒注入時用 groundedcoach.agents.runner（D1f）的 open_mcp；那個模組不存在時 ctx.mcp 是 None。
    - 模式與逾時：mode 沒給時由 D1d 讀 GC_ORCH_MODE、GC_ORCH_STATION_TIMEOUT。
    """

    kind = "orchestrator"

    def __init__(self, *, stations_dir: Path | None = None, mode: str | None = None, open_mcp=None):
        from groundedcoach.agents import load_orch_settings

        load_orch_settings()  # 設定值不合法 → 啟動時就拒絕（OrchSettingsError 是 GCError）
        self.stations_dir = stations_dir
        self.mode = mode
        self._open_mcp = open_mcp

    async def run_job(self, job: JobRequest, store: JobStore) -> dict | None:
        from groundedcoach.agents import JobContext, job_state, run_stations

        open_mcp = self._open_mcp or _hook_open_mcp()
        cm = open_mcp(job) if open_mcp is not None else contextlib.nullcontext()
        async with _as_async(cm) as mcp:
            ctx = JobContext(
                job_id=job.job_id,
                user_id=job.user_id,
                session_id=job.session_id,
                exercise=job.exercise,
                lang=job.lang,
                video_ref=job.video_ref,
                options=dict(job.options),
                mcp=mcp,
            )
            records = await run_stations(
                ctx,
                stations_dir=self.stations_dir,
                mode=self.mode,
                on_event=lambda ev: store.on_event(job.job_id, ev),
            )
        if job_state(records) == "failed":
            cause = next(r for r in records if r.required and r.status in ("failed", "timeout"))
            raise JobFailed(
                cause.error_code or cause.status,
                cause.error or f"required station {cause.name} {cause.status}",
            )
        return ctx.report or None


@contextlib.asynccontextmanager
async def _as_async(cm):
    if hasattr(cm, "__aenter__"):
        async with cm as value:
            yield value
    else:
        with cm as value:
            yield value


def make_runner(settings) -> Runner:
    if settings.runner == "fixture":
        return FixtureRunner(settings.contracts_dir, settings.fixture_delay_ms)
    return OrchestratorRunner()


def error_from_exc(exc: BaseException) -> dict:
    """StationError(code, message) 這類帶 code 的例外照它的；其他一律 internal＋一行原因。"""
    code = getattr(exc, "code", None)
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    message = message.strip().splitlines()[0][:300] if message.strip() else type(exc).__name__
    return {"code": code if isinstance(code, str) and code else "internal", "message": message}


async def execute(job: JobRequest, store: JobStore, runner: Runner) -> dict:
    """跑一個 job 到結束；不讓例外漏出去（程序被停時標 interrupted 再往上丟）。"""
    try:
        report = await runner.run_job(job, store)
    except asyncio.CancelledError:
        store.finish(job.job_id, "failed", error=dict(INTERRUPTED))
        raise
    except JobFailed as e:
        return store.finish(job.job_id, "failed", error={"code": e.code, "message": e.message})
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        return store.finish(job.job_id, "failed", error=error_from_exc(e))
    # 沒報告時 finish 會轉成 failed（no_report）
    return store.finish(job.job_id, "done", report=report or None)
