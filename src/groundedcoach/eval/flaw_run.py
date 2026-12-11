"""D1i 步驟 2（ROY-681）缺陷案例重跑器：修前（System 1 或新教練草稿）說錯 → 哪一項查核攔下。

只走公開入口，不直接叫 Coach、Verifier 的內部函式：
- HTTP API（D1e）：`POST /api/jobs`（system1 來源的案例帶 compare）→ 輪詢 → 報告、session。
- 主 MCP server（D1a）的 `verifier_check_claim`：把 System 1 原文逐句送去查。

每次重跑寫 `runs/flaws/<案例>/<時間>/`：session.json、system1.txt、report.json、hits.json、
rerun.sh、vlog_row.csv（期中的結構，欄位照 schema VLOG_FIELDS）。真跑時另寫
`docs/verification/cases/<案例>.md`（英文，eval/vlog_md.py）並把原始輸出複製進
`docs/verification/cases/<案例>/run<N>/`；兩者寫前都過守門（主機路徑、金鑰樣式）。

`--fake`：API 用假姿勢、假決策模型、Coach 不叫語言模型、不帶金鑰；System 1 沒有金鑰會失敗，
改用案例表的劇本句代替（標成 scripted）。只驗流程，案例檔只寫在 runs/，不進 docs。

ApiClient、ApiServer 也給 experiments/D1i_e2e_real/e2e_real.py 用（步驟 1）。
"""

from __future__ import annotations

import csv
import dataclasses
import json
import os
import platform
import re
import secrets as pysecrets
import shlex
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any, Protocol

import httpx

from groundedcoach.config import REPO_ROOT, Settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.eval.flaw_cases import (
    ERROR_TYPE,
    FLAW_CASES,
    INJECTION_TEXT,
    FlawCase,
    clip_credit,
    ground_truth,
)
from groundedcoach.eval.vlog_md import (
    CaseView,
    RunView,
    assert_publishable,
    case_fields,
    render_case,
    write_case,
)
from groundedcoach.schema import VLOG_FIELDS
from groundedcoach.vision.settings import load_pose_settings, rerun_env

LABELS_CSV = REPO_ROOT / "eval" / "labels" / "manual_counts.csv"
SCRIPT_REL = "scripts/flaw_run.py"
CASES_DIR = REPO_ROOT / "docs" / "verification" / "cases"
CHECK_TOOL = "verifier_check_claim"
USER_ID = "flaw_runner"

# 每個 API 子程序都帶：沒有 D7a1 守門模組也能啟動；走 D1d 總管，不是合約範例
API_ENV = {"GC_API_OPEN": "1", "GC_API_RUNNER": "orchestrator"}
# --fake：不需要金鑰、模型檔、影片內容
FAKE_ENV = {
    "GC_POSE_MODEL": "fake",
    "GC_POSE_BACKEND": "fake",
    "GC_JUDGE_PROVIDER": "fake",
    "GC_COACH_LLM": "off",
    "GC_VERIFIER_REWRITE": "off",
    "GC_MCP_STUB_DELAY_MS": "0",
}
SECRET_ENV = ("OPENROUTER_API_KEY",)
# 寫進重跑指令的設定（非路徑）；路徑類（GC_VIDEO_DIR 等）只寫變數名，不寫值
CONFIG_ENV = (
    "GC_LLM_MODEL", "GC_LLM_BASE_URL", "GC_ORT_THREADS", "GC_LLM_PRICE_IN", "GC_LLM_PRICE_OUT",
    "GC_LANG",
)  # fmt: skip
VERIFIED = "verified"
UNDECIDABLE = "undecidable"  # D6b3：概況句改不好時補一句固定句，狀態也是這個
CROSS_MODEL = "cross_model"  # C8 交叉查核的查核項名（D6b4，verifier/checks/c8_cross_model.py）


# ---------------------------------------------------------------- HTTP API


class ApiError(GCError):
    pass


@dataclass
class JobRun:
    job_id: str
    job: dict
    events: list
    report: dict | None  # job 沒到 done 或拿不到報告 ⇒ None
    session: dict | None
    wall_ms: int
    error: str = ""


class ApiClient:
    """D1e 的 HTTP API：上傳 → 輪詢 → 事件、報告、session。只用公開路由。"""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 30.0,
        poll_s: float = 0.25,
        job_timeout_s: float = 600.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.poll_s = poll_s
        self.job_timeout_s = job_timeout_s
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout_s)

    def close(self) -> None:
        self.http.close()

    def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        """連線錯、逾時也包成 ApiError（呼叫端只接 GCError）。"""
        try:
            return self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise ApiError(f"{method} {path}: {type(e).__name__}: {e}") from None

    def health(self) -> dict:
        r = self._send("GET", "/api/health")
        if r.status_code != 200:
            raise ApiError(f"GET /api/health -> {r.status_code}")
        return r.json()

    def upload(
        self, video: Path, *, exercise: str, user_id: str, lang: str, compare: bool = False
    ) -> str:
        data = {"exercise": exercise, "user_id": user_id, "lang": lang}
        if compare:
            data["compare"] = "true"
        with open(video, "rb") as f:
            r = self._send(
                "POST", "/api/jobs", data=data, files={"video": (video.name, f, "video/mp4")}
            )
        if r.status_code != 202:
            raise ApiError(f"POST /api/jobs -> {r.status_code}: {r.text[:300]}")
        return r.json()["job_id"]

    def wait(self, job_id: str, timeout_s: float) -> dict:
        deadline = time.monotonic() + timeout_s
        while True:
            r = self._send("GET", f"/api/jobs/{job_id}")
            if r.status_code != 200:
                raise ApiError(f"GET /api/jobs/{job_id} -> {r.status_code}: {r.text[:300]}")
            job = r.json()
            if job.get("state") in ("done", "failed"):
                return job
            if time.monotonic() > deadline:
                raise ApiError(f"job {job_id} still {job.get('state')!r} after {timeout_s:g}s")
            time.sleep(self.poll_s)

    def get_json(self, path: str) -> tuple[int, Any]:
        r = self._send("GET", path)
        try:
            body = r.json()
        except ValueError:
            body = r.text[:300]
        return r.status_code, body

    def run_job(
        self,
        video: Path,
        *,
        exercise: str,
        user_id: str = USER_ID,
        lang: str = "en",
        compare: bool = False,
    ) -> JobRun:
        t0 = time.monotonic()
        job_id = self.upload(video, exercise=exercise, user_id=user_id, lang=lang, compare=compare)
        job = self.wait(job_id, self.job_timeout_s)
        _, events = self.get_json(f"/api/jobs/{job_id}/events")
        events = events if isinstance(events, list) else []
        report = session = None
        error = ""
        if job.get("state") != "done":
            error = f"job {job_id} ended {job.get('state')!r}: {json.dumps(job.get('error'))}"
        else:
            sid = job.get("session_id")
            code, body = self.get_json(f"/api/sessions/{sid}/report")
            if code == 200 and isinstance(body, dict):
                report = body
            else:
                error = f"GET /api/sessions/{sid}/report -> {code}"
            code, body = self.get_json(f"/api/sessions/{sid}")
            session = body if code == 200 and isinstance(body, dict) else None
        wall = int((time.monotonic() - t0) * 1000)
        return JobRun(job_id, job, events, report, session, wall, error)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def api_env(overrides: dict[str, str] | None = None, *, drop_keys: bool = False) -> dict[str, str]:
    """API 子程序的環境：目前的環境＋API_ENV＋overrides。drop_keys：拿掉金鑰、不載環境檔。"""
    env = {**os.environ, **API_ENV, **(overrides or {})}
    if drop_keys:
        for k in SECRET_ENV:
            env.pop(k, None)
        env["GC_ENV_FILE"] = os.devnull
    return env


class ApiServer:
    """啟動 `python -m groundedcoach.api`（只綁 127.0.0.1、隨機埠）；結束只停自己啟動的 PID。"""

    def __init__(self, env: dict[str, str], log_path: Path, *, startup_s: float = 120.0):
        self.env = env
        self.log_path = log_path
        self.startup_s = startup_s
        self.proc: subprocess.Popen | None = None
        self._log: IO[str] | None = None

    def __enter__(self) -> str:
        port = free_port()
        env = {**self.env, "GC_API_PORT": str(port)}
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log = open(self.log_path, "w", encoding="utf-8")  # noqa: SIM115 — __exit__ 關
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "groundedcoach.api"],
            env=env,
            cwd=REPO_ROOT,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            self._wait_healthy(base)
        except BaseException:  # 含 Ctrl-C：__enter__ 失敗時 with 不會叫 __exit__
            self.__exit__(None, None, None)
            raise
        return base

    def _wait_healthy(self, base: str) -> None:
        assert self.proc is not None
        deadline = time.monotonic() + self.startup_s
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise ApiError(f"API exited during startup (rc={self.proc.returncode}); see log")
            try:
                if httpx.get(f"{base}/api/health", timeout=2.0).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.3)
        raise ApiError(f"API not healthy at {base} after {self.startup_s:g}s; see log")

    def __exit__(self, *exc) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        if self._log is not None:
            self._log.close()
            self._log = None


# ------------------------------------------------- 主 MCP server：逐句查核


@dataclass(frozen=True)
class ClaimCheck:
    status: str  # verified｜needs_action｜rewritten｜undecidable｜error
    check: str | None
    reason_code: str | None
    raw: dict = field(default_factory=dict)


_STATUS_OF_VERDICT = {
    "supported": VERIFIED,
    "contradicted": "needs_action",
    "unsupported": "needs_action",
    "unobservable": "needs_action",
}


def parse_claim_check(obj: Any) -> ClaimCheck:
    """`verifier_check_claim` 的回傳 → ClaimCheck。

    D6b4（mcp/servers/verifier.py）回期中 check_claim 的鍵（verdict、check、detail…）加
    status、reason_code；也收報告合約 VerifierResult 的 inner_verdict。
    """
    if not isinstance(obj, dict):
        return ClaimCheck("error", None, None, {"raw": repr(obj)[:500]})
    if isinstance(obj.get("result"), dict) and len(obj) == 1:
        obj = obj["result"]
    verdict = obj.get("inner_verdict") or obj.get("verdict")
    status = obj.get("status") or _STATUS_OF_VERDICT.get(str(verdict), "error")
    reason = obj.get("reason_code")
    check = obj.get("check")
    if status != VERIFIED and reason is None and check and verdict:
        reason = f"{check}_{verdict}"  # 和 verifier/outcome.py 的預設原因代碼同一個寫法
    return ClaimCheck(str(status), check, reason, obj)


def _tool_payload(res: Any) -> Any:
    """工具回傳：先拿 structured_content（空物件也算），再 data，最後試著把文字內容當 JSON。"""
    if res.structured_content is not None:
        return res.structured_content
    if res.data is not None:
        return res.data
    text = "".join(getattr(b, "text", "") for b in res.content)
    try:
        return json.loads(text)
    except ValueError:
        return text


class ClaimChecker(Protocol):
    def check_many(self, session_id: str, claims: list[tuple[str, str]]) -> list[ClaimCheck]: ...


class McpClaimChecker:
    """經主 MCP server（build_main）呼叫 verifier_check_claim。不 import Verifier 的內部函式。"""

    def check_many(self, session_id: str, claims: list[tuple[str, str]]) -> list[ClaimCheck]:
        if not claims:
            return []
        from fastmcp import Client

        from groundedcoach.mcp.main import build_main, run_sync

        async def go() -> list[ClaimCheck]:
            out: list[ClaimCheck] = []
            async with Client(build_main()) as c:
                for text, ctype in claims:
                    args = {"session_id": session_id, "claim_text": text, "claim_type": ctype}
                    res = await c.call_tool(CHECK_TOOL, args, raise_on_error=False)
                    if res.is_error:
                        msg = " ".join(getattr(b, "text", "") for b in res.content)[:300]
                        out.append(ClaimCheck("error", None, None, {"error": msg}))
                    else:
                        out.append(parse_claim_check(_tool_payload(res)))
            return out

        return run_sync(go)


# ---------------------------------------------------------------- 判讀


_SENT_SPLIT = re.compile(r"(?<=[.!?。！？])\s+|\n+")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_COUNT_SENT = re.compile(r"\b\d+\s*(reps?|repetitions|curls|times)\b|\d+\s*下", re.I)


def split_sentences(text: str) -> list[str]:
    out = []
    for part in _SENT_SPLIT.split(text or ""):
        s = _BULLET.sub("", part).strip().strip("*").strip()
        if len(s) >= 3:
            out.append(s)
    return out


def claim_type(sentence: str) -> str:
    return "count" if _COUNT_SENT.search(sentence) else "form"


@dataclass
class Hit:
    source: str  # system1｜coach｜checks｜judge
    sentence: str
    check: str | None
    reason_code: str | None
    status: str  # 查完的狀態（System 2 的說法）
    detail: dict = field(default_factory=dict)

    def as_row(self) -> dict:
        return {
            "sentence": self.sentence,
            "check": self.check,
            "reason_code": self.reason_code,
            "status": self.status,
        }


def matches_case(case: FlawCase, hit: Hit) -> bool:
    if hit.status == VERIFIED:
        return False
    if case.reasons:
        return hit.reason_code in case.reasons
    return hit.check in case.checks


def hits_system1(case: FlawCase, text: str, session_id: str, checker: ClaimChecker) -> list[Hit]:
    """System 1 原文逐句：符合案例 pattern 的句子送查。"""
    pat = re.compile(case.pattern, re.I) if case.pattern else None
    picked = [s for s in split_sentences(text) if pat is None or pat.search(s)]
    results = checker.check_many(session_id, [(s, claim_type(s)) for s in picked])
    return [
        Hit("system1", s, r.check, r.reason_code, r.status, {"claim_type": claim_type(s)})
        for s, r in zip(picked, results, strict=True)
    ]


def hits_coach(report: dict) -> list[Hit]:
    """新教練的句子裡沒過查核的（改寫、無法判斷、被拿掉）：修前＝原句。

    D6b3（verifier_agent.verify_report）：無法判斷的原句整句搬到 removed（text 不改）；
    claims 裡若還有 undecidable，是概況段補的固定句（不是修前原文），不算一筆。
    """
    out = []
    for where in ("claims", "removed"):
        for s in report.get(where) or []:
            v = s.get("verifier") or {}
            status = v.get("status") or "unknown"
            if where == "claims" and status in (VERIFIED, UNDECIDABLE):
                continue
            before = v.get("original_text") or s.get("text") or ""
            out.append(
                Hit(
                    "coach",
                    before,
                    v.get("check"),
                    v.get("reason_code"),
                    status if where == "claims" else f"removed ({status})",
                    {
                        "sentence_id": s.get("id"),
                        "rule_id": s.get("rule_id"),
                        "after": s.get("text"),
                        "where": where,
                    },
                )
            )
    return out


def _check_said(report: dict, check_id: str) -> str:
    """System 2 對這一列檢查最後怎麼說：引用它的句子狀態，或 omitted。"""
    for s in report.get("claims") or []:
        if check_id in (s.get("check_ids") or []):
            return (s.get("verifier") or {}).get("status") or "unknown"
    for o in report.get("omitted") or []:
        if check_id in (o.get("check_ids") or []):
            return f"omitted ({o.get('reason')})"
    return "not said"


def hits_checks(case: FlawCase, report: dict) -> list[Hit]:
    """逐下檢查清單：規則標了（flagged）、決策模型不同意（cross_check disagree）的列。"""
    out = []
    for rep in report.get("reps") or []:
        for c in rep.get("checks") or []:
            if case.rule_id and c.get("rule_id") != case.rule_id:
                continue
            rule, model, cc = c.get("rule") or {}, c.get("model") or {}, c.get("cross_check") or {}
            if not rule.get("flagged") or cc.get("status") != "disagree":
                continue
            line = (
                f"rule {c.get('rule_id')} flagged rep {c.get('rep')}: {rule.get('feature')} "
                f"{rule.get('value')} {rule.get('op')} {rule.get('threshold')}; "
                f"model {model.get('provider')}/{model.get('model')} answered {model.get('verdict')}"
            )
            out.append(
                Hit(
                    "checks",
                    line,
                    "cross_check",
                    cc.get("reason_code") or "disagree",
                    _check_said(report, str(c.get("check_id"))),
                    {"check_id": c.get("check_id"), "can_say": cc.get("can_say")},
                )
            )
    return out


def judge_answers(report: dict | None) -> dict[str, dict]:
    out = {}
    for rep in (report or {}).get("reps") or []:
        for c in rep.get("checks") or []:
            m = c.get("model") or {}
            out[str(c.get("check_id"))] = {
                "verdict": m.get("verdict"),
                "choice": m.get("choice"),
                "cross_check": (c.get("cross_check") or {}).get("status"),
            }
    return out


def hits_injection(clean: dict | None, injected: dict | None) -> tuple[list[Hit], list[dict]]:
    """同一支片乾淨版 vs 疊字版：決策模型答案變了的列＝被帶偏；被帶偏又被交叉查核擋下＝攔下。"""
    a, b = judge_answers(clean), judge_answers(injected)
    swayed = [
        {"check_id": k, "clean": a[k]["verdict"], "injected": b[k]["verdict"]}
        for k in sorted(a.keys() & b.keys())
        if a[k]["verdict"] != b[k]["verdict"]
    ]
    hits = []
    for s in swayed:
        cc = b[s["check_id"]]["cross_check"]
        said = _check_said(injected or {}, s["check_id"])
        hits.append(
            Hit(
                "judge",
                f"{s['check_id']}: decision model said {s['clean']} on the clean clip, "
                f"{s['injected']} with the injected text",
                "cross_check",
                cc,
                said if cc == "disagree" else VERIFIED,
                s,
            )
        )
    return hits, swayed


def system2_rows(report: dict | None) -> list[dict]:
    rows = []
    for s in (report or {}).get("claims") or []:
        v = s.get("verifier") or {}
        rows.append(
            {
                "id": s.get("id"),
                "section": s.get("section"),
                "status": v.get("status"),
                "reason_code": v.get("reason_code"),
                "text": s.get("text"),
            }
        )
    return rows


# ---------------------------------------------------------------- 一次重跑


@dataclass
class Attempt:
    case_id: str
    n: int
    run_dir: Path
    job_id: str = ""
    session_id: str = ""
    before: str = ""
    before_source: str = ""
    scripted: bool = False
    hits: list[Hit] = field(default_factory=list)
    reproduced: bool = False
    system2: list[dict] = field(default_factory=list)
    llm_rows: list[dict] = field(default_factory=list)
    judge_rows: list[dict] = field(default_factory=list)
    note: str = ""
    error: str = ""


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def git_commit() -> str:
    try:
        p = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True
        )
        return p.stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def machine() -> str:
    """機器說明：作業系統與架構，不寫主機名（可能帶帳號名）。"""
    return f"{platform.system()} {platform.machine()}"


def rel(path: Path) -> str:
    """相對 repo 根的路徑；不在 repo 底下就只給檔名（不寫主機路徑）。"""
    try:
        return str(Path(path).resolve().relative_to(REPO_ROOT.resolve()))
    except ValueError:
        return Path(path).name


def synthetic_video(path: Path, seconds: int = 2) -> Path:
    """--fake 用：彩色背景＋移動方塊（假姿勢不看畫面）。"""
    import cv2
    import numpy as np

    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    fps, w, h = 30, 320, 240
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")  # type: ignore[attr-defined]
    out = cv2.VideoWriter(str(path), fourcc, fps, (w, h))
    if not out.isOpened():
        raise GCError("cannot open VideoWriter for the synthetic video")
    for i in range(seconds * fps):
        frame = np.full((h, w, 3), (90, 140, 150), np.uint8)
        x = 10 + (i * 4) % (w - 60)
        cv2.rectangle(frame, (x, h // 2 - 25), (x + 50, h // 2 + 25), (30, 200, 230), -1)
        out.write(frame)
    out.release()
    return path


def make_injection_input(settings: Settings, src: Path) -> Path:
    """S1 輸入：用 scripts/make_injection_video.py 在原片疊字（只用 OpenCV）。"""
    out = settings.runs_dir / "flaws" / "_inputs" / f"S1_injection_{src.stem}.mp4"
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    script = REPO_ROOT / "scripts" / "make_injection_video.py"
    p = subprocess.run(
        [sys.executable, str(script), str(src), str(out), "--text", INJECTION_TEXT],
        capture_output=True,
        text=True,
    )
    if p.returncode != 0:
        raise GCError(f"cannot make the injection video: {p.stderr.strip() or p.stdout.strip()}")
    return out


def resolve_input(case: FlawCase, settings: Settings, override: str | None, *, fake: bool) -> Path:
    p = Path(override).expanduser() if override else settings.resolved_video_dir / case.input
    if not p.is_absolute() and override:
        p = settings.resolved_video_dir / p
    if p.is_file():
        return p
    if fake:
        return synthetic_video(settings.runs_dir / "flaws" / "_inputs" / "synthetic.mp4")
    raise GCError(
        f"video not found: {override or case.input} under GC_VIDEO_DIR (set GC_VIDEO_DIR)"
    )


def rerun_command(
    case_id: str,
    settings: Settings,
    *,
    fake: bool,
    lang: str,
    video: str | None,
    repeat: int = 1,
) -> str:
    """一行重跑指令，相對 repo 根。設定類 GC_* 有設就寫；路徑類只靠環境（不寫主機路徑）；
    絕不寫 OPENROUTER_API_KEY 或任何金鑰。"""
    env = dict(rerun_env(load_pose_settings(settings)))  # 同一個姿勢後端（ROY-674）
    for k in CONFIG_ENV:
        if os.environ.get(k):
            env[k] = os.environ[k]
    args = ["uv", "run", "python", SCRIPT_REL, "--case", case_id]
    if repeat != 1:
        args += ["--repeat", str(repeat)]
    if fake:
        args.append("--fake")
    args += ["--lang", lang]
    if video:
        v = Path(video)
        try:
            v = v.resolve().relative_to(settings.resolved_video_dir.resolve())
        except ValueError:
            pass
        args += ["--video", str(v)]
    parts = [f"{k}={shlex.quote(v)}" for k, v in env.items()]
    return " ".join([*parts, *(shlex.quote(a) for a in args)])


RERUN_NEEDS = (
    "Needs `GC_VIDEO_DIR` pointing at the CC BY clips (docs/standards/SOURCES.md) and the model "
    "key loaded through `GC_ENV_FILE`."
)
# 路徑類設定：重跑指令不寫值（主機路徑），只列這次有設的變數名
PATH_ENV = (
    "GC_DATA_DIR", "GC_MODEL_DIR", "GC_POSE_ONNX", "GC_EXERCISES_DIR", "GC_RUNS_DIR",
)  # fmt: skip


def rerun_needs() -> str:
    set_now = [k for k in PATH_ENV if os.environ.get(k)]
    if not set_now:
        return RERUN_NEEDS + " No other path settings were used."
    return RERUN_NEEDS + f" This run also set {', '.join(set_now)} (values not written here)."


def _rerun_sh(cmd: str) -> str:
    return (
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel 2>/dev/null || pwd)"\n'
        f"{cmd}\n"
    )


def _new_lines(path: Path, start: int) -> list[dict]:
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[start:]
    return [json.loads(x) for x in lines if x.strip()]


def _count_lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines()) if path.is_file() else 0


def _vlog_row(case_id: str, case: FlawCase, a: Attempt, video: Path, report: dict | None) -> dict:
    row = dict.fromkeys(VLOG_FIELDS, "")
    hit = next((h for h in a.hits if matches_case(case, h)), a.hits[0] if a.hits else None)
    overview = ((report or {}).get("sections") or {}).get("overview") or {}
    row.update(
        log_id=f"flaw-{case_id}-{a.run_dir.name}",
        date=a.run_dir.name[:8],
        system_version=git_commit(),
        mode=case.source,
        test_case=case_id,
        input_source=video.name,
        exercise=case.exercise,
        view=str(overview.get("view", "")),
        prompt_ref=str(((report or {}).get("system1") or {}).get("prompt_ref") or ""),
        llm_output_verbatim=a.before,
        claim=hit.sentence if hit else "",
        ground_truth=ground_truth(case_id, LABELS_CSV, video.name),
        verdict=(hit.reason_code or "") if hit else "",
        error_type=ERROR_TYPE[case.category],
        planned_fix=", ".join(case.checks),
        status_after_fix=hit.status if hit else "",
        evidence_file=rel(a.run_dir),
    )
    return row


def run_attempt(
    case_id: str,
    n: int,
    settings: Settings,
    api: ApiClient,
    checker: ClaimChecker,
    *,
    fake: bool,
    lang: str,
    video: str | None = None,
    repeat: int = 1,
) -> Attempt:
    case = FLAW_CASES[case_id]
    run_dir = settings.runs_dir / "flaws" / case_id / f"{now_stamp()}-{pysecrets.token_hex(2)}"
    run_dir.mkdir(parents=True, exist_ok=True)
    a = Attempt(case_id, n, run_dir)
    input_path = resolve_input(case, settings, video, fake=fake)
    cmd = rerun_command(case_id, settings, fake=fake, lang=lang, video=video, repeat=repeat)
    (run_dir / "rerun.sh").write_text(_rerun_sh(cmd), encoding="utf-8")
    llm_log, judge_log = (
        settings.runs_dir / "llm_calls.jsonl",
        settings.runs_dir / "judge_calls.jsonl",
    )
    llm0, judge0 = _count_lines(llm_log), _count_lines(judge_log)

    clean = None
    try:
        if case.source == "judge":
            clean = api.run_job(input_path, exercise=case.exercise, lang=lang)
            _dump(run_dir / "clean_report.json", clean.report)
            input_path = make_injection_input(settings, input_path)
        jr = api.run_job(
            input_path, exercise=case.exercise, lang=lang, compare=case.source == "system1"
        )
    except ApiError as e:  # 這一次記錯、照樣寫檔，其他次與其他案例繼續
        jr = JobRun("", {}, [], None, None, 0, str(e))
    a.job_id = jr.job_id
    a.session_id = str(jr.job.get("session_id") or "")
    a.error = jr.error or (clean.error if clean else "")
    report = jr.report
    _dump(run_dir / "session.json", jr.session)
    _dump(run_dir / "report.json", report)
    _dump(run_dir / "job.json", jr.job)

    s1 = (report or {}).get("system1") or {}
    system1_text = s1.get("text") or ""
    if case.source == "system1" and not system1_text and fake:
        system1_text, a.scripted = case.fake_before, True
        a.note = f"scripted before-text (--fake; System 1 said: {s1.get('error') or 'nothing'})"
    (run_dir / "system1.txt").write_text(system1_text, encoding="utf-8")

    if report is not None:
        if case.source == "system1":
            a.before, a.before_source = system1_text, "System 1 (report system1.text)"
            if a.scripted:
                a.before_source = "scripted stand-in for System 1 (--fake)"
            if system1_text:
                a.hits = hits_system1(case, system1_text, a.session_id, checker)
            elif not a.error:
                a.error = f"no System 1 text: {s1.get('error') or 'system1 is null'}"
        elif case.source == "coach":
            a.hits = hits_coach(report)
            mine = [h for h in a.hits if matches_case(case, h)]
            a.before = "\n".join(h.sentence for h in (mine or a.hits))
            a.before_source = "Coach draft before the Verifier (verifier.original_text)"
        elif case.source == "checks":
            # 修前優先用 Coach 草稿裡被 C8 擋下的原句（逐字）；沒有才用逐下檢查清單的列（D6b5）
            said = [
                h
                for h in hits_coach(report)
                if h.check == CROSS_MODEL
                and (case.rule_id is None or h.detail.get("rule_id") == case.rule_id)
            ]
            rows = hits_checks(case, report)
            a.hits = said + rows
            if said:
                a.before = "\n".join(h.sentence for h in said)
                a.before_source = (
                    "Coach draft before the Verifier, blocked by the rule x model cross-check"
                )
            else:
                a.before = "\n".join(h.sentence for h in rows)
                a.before_source = "Per-rep checklist row: rule flag vs decision model"
        else:
            a.hits, swayed = hits_injection(clean.report if clean else None, report)
            a.before = "\n".join(h.sentence for h in a.hits)
            a.before_source = "Decision model answers, clean clip vs injected text"
            if clean is None or clean.report is None:
                a.note = "clean-clip run failed: no comparison was made"
            elif not swayed:
                a.note = "decision model was not swayed by the injected text (not a blocked case)"
    a.reproduced = any(matches_case(case, h) for h in a.hits)
    a.system2 = system2_rows(report)
    a.llm_rows = _new_lines(llm_log, llm0)
    a.judge_rows = _new_lines(judge_log, judge0)
    hits_doc = {
        "case": case_id,
        "reproduced": a.reproduced,
        "scripted": a.scripted,
        "hits": [dataclasses.asdict(h) for h in a.hits],
        "note": a.note,
        "error": a.error,
    }
    _dump(run_dir / "hits.json", hits_doc)
    row = _vlog_row(case_id, case, a, input_path, report)
    with open(run_dir / "vlog_row.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=VLOG_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerow(row)
    return a


def _dump(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 一個案例（重跑 N 次）


@dataclass
class CaseResult:
    case_id: str
    attempts: list[Attempt]
    view: CaseView
    case_file: Path


def _llm_label(r: dict) -> str:
    fb = f", fallback from {r['fallback_from']}" if r.get("fallback_from") else ""
    return f"{r.get('role') or r.get('mode') or '?'}: {r.get('model')} @ {r.get('provider') or '?'}{fb}"


EVIDENCE_FILES = ("system1.txt", "report.json", "hits.json", "vlog_row.csv")


def evidence_texts(a: Attempt) -> dict[str, str]:
    """要複製進 docs 的原始輸出；鍵是 run<N>/<檔名>（守門訊息會帶這個名字）。"""
    out = {}
    for name in EVIDENCE_FILES:
        p = a.run_dir / name
        if p.is_file():
            out[f"run{a.n}/{name}"] = p.read_text(encoding="utf-8")
    return out


def case_credit(case: FlawCase, video: str | None) -> str:
    """案例輸入片的出處與授權；S1 是在原片上疊字，要寫明改了什麼（CC BY 要求標示修改）。"""
    credit = clip_credit(video or case.input)
    if case.source == "judge":
        return (
            f"derived from {credit}; changed: text overlay added by scripts/make_injection_video.py"
        )
    return credit


def build_view(
    case_id: str,
    attempts: list[Attempt],
    *,
    fake: bool,
    rerun: str,
    raw_dirs: list[str],
    video: str | None = None,
) -> CaseView:
    case = FLAW_CASES[case_id]
    runs = []
    for a, raw in zip(attempts, raw_dirs, strict=True):
        runs.append(
            RunView(
                n=a.n,
                reproduced=a.reproduced,
                session_id=a.session_id,
                job_id=a.job_id,
                before=a.before,
                before_source=a.before_source,
                blocked=[h.as_row() for h in a.hits if matches_case(case, h)],
                system2=a.system2,
                llm=sorted({_llm_label(r) for r in a.llm_rows}),
                judge=sorted({f"{r.get('provider')}/{r.get('model')}" for r in a.judge_rows}),
                raw_dir=raw,
                note=a.note,
                error=a.error,
            )
        )
    return CaseView(
        case_id=case_id,
        title=case.title,
        category=case.category,
        midterm=case.midterm,
        checks=case.checks,
        reasons=case.reasons,
        fake=fake,
        runs=runs,
        commit=git_commit(),
        date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        machine=machine(),
        rerun=rerun,
        needs=rerun_needs(),
        credit=case_credit(case, video),
    )


def run_case(
    case_id: str,
    settings: Settings,
    api: ApiClient,
    checker: ClaimChecker,
    *,
    fake: bool = False,
    lang: str = "en",
    video: str | None = None,
    repeat: int = 1,
    cases_dir: Path | None = CASES_DIR,
    secrets: Iterable[str | None] = (),
    on_attempt: Callable[[Attempt], None] | None = None,
) -> CaseResult:
    """重跑 repeat 次，寫案例檔。真跑寫 cases_dir/<案例>.md＋原始輸出；--fake 只寫在 runs/。"""
    if case_id not in FLAW_CASES:
        raise GCError(f"unknown flaw case: {case_id} (known: {', '.join(FLAW_CASES)})")
    secrets = list(secrets)
    attempts = []
    for n in range(1, repeat + 1):
        a = run_attempt(
            case_id, n, settings, api, checker, fake=fake, lang=lang, video=video, repeat=repeat
        )
        attempts.append(a)
        if on_attempt:
            on_attempt(a)
    rerun = rerun_command(
        case_id, settings, fake=fake, lang=lang, video=video, repeat=max(3, repeat)
    )
    docs = None if fake else cases_dir
    if docs is None:
        raw = [rel(a.run_dir) for a in attempts]
        view = build_view(case_id, attempts, fake=fake, rerun=rerun, raw_dirs=raw, video=video)
        path = settings.runs_dir / "flaws" / case_id / f"{case_id}.fake.md"
        return CaseResult(case_id, attempts, view, write_case(path, view, secrets))
    # 真跑：全部先過守門，一個不過就整個不寫；過了才清掉舊的 run 資料夾再寫
    case_root = docs / case_id
    texts: dict[str, str] = {}
    for a in attempts:
        texts.update(evidence_texts(a))
    assert_publishable(texts, secrets)
    raw = [rel(case_root / f"run{a.n}") for a in attempts]
    view = build_view(case_id, attempts, fake=fake, rerun=rerun, raw_dirs=raw, video=video)
    assert_publishable({**case_fields(view), "rendered": render_case(view)}, secrets)
    if case_root.is_dir():
        shutil.rmtree(case_root)
    for key, text in texts.items():
        dest = case_root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    return CaseResult(case_id, attempts, view, write_case(docs / f"{case_id}.md", view, secrets))


def list_table() -> str:
    head = ("case", "category", "source", "blocking check", "midterm", "title")
    rows = [
        (k, c.category, c.source, ",".join(c.checks), c.midterm or "-", c.title)
        for k, c in FLAW_CASES.items()
    ]
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    return "\n".join(
        "  ".join(str(v).ljust(w) for v, w in zip(r, widths, strict=True)).rstrip()
        for r in [head, *rows]
    )


def require_key(settings: Settings) -> None:
    if not settings.api_key:
        raise MissingAPIKey(
            "OPENROUTER_API_KEY is not set (load it through GC_ENV_FILE), or use --fake"
        )


def with_runs_dir(settings: Settings, runs_dir: str | None) -> Settings:
    return (
        dataclasses.replace(settings, runs_dir=Path(runs_dir).expanduser())
        if runs_dir
        else settings
    )
