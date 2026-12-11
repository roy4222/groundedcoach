"""tests/api 共用：預設 GC_API_OPEN=1、合約檢查、真的開埠的 server（執行緒或子程序）。

驗收不收「測試 client 直接呼叫函式」：這裡的 server 一律是 uvicorn 綁 127.0.0.1 的真埠，
用 httpx 打 HTTP。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from tests.api import fake_report_store
from tests.fixtures.llm.synth_video import write_synth_mp4

# 子程序的入口：先裝假的報告存檔層（ROY-675 合併前），再跑 python -m groundedcoach.api 同一個 main
LAUNCH = (
    "import sys; from tests.api.fake_report_store import install; install(); "
    "from groundedcoach.api.__main__ import main; sys.exit(main())"
)

# 合約正本在 contracts/；還沒合併的（C1 步驟 2 的 Report）用 _provisional_contract，合併後刪掉。
REAL_CONTRACTS = REPO_ROOT / "contracts"
PROVISIONAL = Path(__file__).parent / "_provisional_contract"
# --schema 名 → (匯出檔, 檔裡的 schema)，照 contracts/README.md 的對照表
SCHEMAS = {
    "job_status": ("job.schema.json", "JobStatus"),
    "event": ("job.schema.json", "ProgressEvent"),
    "event_list": ("job.schema.json", "ProgressEventList"),
    "job_created": ("job.schema.json", "JobCreated"),
    "error": ("job.schema.json", "ErrorResponse"),
    "report": ("report.schema.json", "Report"),
}


def schema_path(fname: str) -> Path:
    real = REAL_CONTRACTS / "schema" / fname
    return real if real.is_file() else PROVISIONAL / "schema" / fname


def _registry() -> Registry:
    names = {p.name for d in (REAL_CONTRACTS, PROVISIONAL) for p in (d / "schema").glob("*.json")}
    pairs = []
    for name in sorted(names):
        res = Resource.from_contents(
            json.loads(schema_path(name).read_text(encoding="utf-8")),
            default_specification=DRAFT202012,
        )
        pairs.append((name, res))
        if res.id():  # 正本帶 $id，檔內的 #/$defs/… 照 $id 解析
            pairs.append((res.id(), res))
    return Registry().with_resources(pairs)


def contract_errors(name: str, obj) -> list[str]:
    """回不合約的地方（空＝合法）。只驗 JSON Schema（形狀）；跨欄位規則要用 npm validate。

    D1c 的 scripts/contract_check.py 合併前用 jsonschema 直接驗同一份匯出檔。
    """
    fname, defname = SCHEMAS[name]
    doc = json.loads(schema_path(fname).read_text(encoding="utf-8"))
    ref = f"{fname}#/$defs/{defname}" if defname in doc.get("$defs", {}) else fname
    validator = Draft202012Validator({"$ref": ref}, registry=_registry())
    return [
        f"{'/'.join(map(str, e.absolute_path)) or '$'}: {e.message}"
        for e in validator.iter_errors(obj)
    ]


# Zod 驗證（含 JSON Schema 驗不到的跨欄位規則）：需要 node 和 npm --prefix contracts ci
needs_zod = pytest.mark.skipif(
    shutil.which("node") is None or not (REAL_CONTRACTS / "node_modules" / "zod").is_dir(),
    reason="需要 node 與 `npm --prefix contracts ci`（Zod 的跨欄位規則）",
)


def zod_errors(name: str, obj, tmp_dir: Path) -> list[str]:
    """用 contracts/scripts/validate.ts 驗（跟 npm run validate 同一支）；回 FAIL 的原因行。"""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    f = tmp_dir / f"zod_{name}_{len(list(tmp_dir.iterdir()))}.json"
    f.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    p = subprocess.run(
        ["node", "scripts/validate.ts", name, str(f)],
        cwd=REAL_CONTRACTS,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if p.returncode == 0:
        return []
    lines = [ln.strip() for ln in (p.stdout + p.stderr).splitlines() if ln.strip()]
    return lines or [f"validate rc={p.returncode}"]


@pytest.fixture(scope="session")
def contracts_dir(tmp_path_factory) -> Path:
    """fixture runner 讀的範例檔：真的 session 範例＋臨時的 report 範例（C1 步驟 2 前）。"""
    d = tmp_path_factory.mktemp("contracts")
    for src in (REAL_CONTRACTS / "fixtures", PROVISIONAL / "fixtures"):
        for f in src.glob("*/*.json"):
            dest = d / "fixtures" / f.parent.name / f.name
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(f, dest)
    return d


@pytest.fixture(autouse=True)
def _api_open(monkeypatch):
    monkeypatch.setenv("GC_API_OPEN", "1")


@pytest.fixture(autouse=True)
def report_store(monkeypatch, tmp_path):
    """報告存檔層（ROY-675）合併前用落檔的假模組；回 GC_DATA_DIR。"""
    data = tmp_path / "data"
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    for name, mod in fake_report_store.modules().items():
        monkeypatch.setitem(sys.modules, name, mod)
    fake_report_store.calls.clear()
    return data


@pytest.fixture
def api_settings(tmp_path, contracts_dir) -> ApiSettings:
    return ApiSettings(
        runs_dir=tmp_path / "runs",
        exercises_dir=EXERCISES_DIR,
        port=8080,
        open=True,
        contracts_dir=contracts_dir,
    )


@pytest.fixture
def tiny_mp4(tmp_path) -> Path:
    return write_synth_mp4(tmp_path / "tiny.mp4", seconds=0.5, fps=10, w=160, h=120)


class LiveServer:
    """同一個程序裡用執行緒跑 uvicorn（真的開埠）；測試可以 monkeypatch 程序內的東西。"""

    def __init__(self, app):
        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.url = ""

    def __enter__(self) -> LiveServer:
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.02)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        return self

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ApiProcess:
    """跑 groundedcoach.api 的 main() 的子程序（先裝假的報告存檔層）；只停自己開的這個 PID。"""

    def __init__(self, runs_dir: Path, log_path: Path, **env: str):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log_path = log_path
        self.env = {
            **os.environ,
            "GC_RUNS_DIR": str(runs_dir),
            "GC_DATA_DIR": str(runs_dir.parent / "data"),
            "GC_API_PORT": str(self.port),
            "GC_API_LOG_LEVEL": "warning",
            "GC_ENV_FILE": os.devnull,
            **env,
        }
        self.proc: subprocess.Popen | None = None

    def start(self, wait: bool = True) -> ApiProcess:
        log = open(self.log_path, "a", encoding="utf-8")  # noqa: SIM115
        self.proc = subprocess.Popen(
            [sys.executable, "-c", LAUNCH],
            env=self.env,
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=REPO_ROOT,
        )
        log.close()
        if wait:
            deadline = time.monotonic() + 30
            while True:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"api exited rc={self.proc.returncode}: {self.log()}")
                try:
                    if httpx.get(self.url + "/api/health", timeout=1).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    self.stop()
                    raise RuntimeError(f"api did not become healthy: {self.log()}")
                time.sleep(0.1)
        return self

    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8") if self.log_path.exists() else ""

    def stop(self, sig: int = signal.SIGTERM) -> int | None:
        if self.proc is None or self.proc.poll() is not None:
            return None if self.proc is None else self.proc.returncode
        self.proc.send_signal(sig)
        try:
            return self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            return self.proc.wait(timeout=5)


def post_job(base_url: str, video: Path, **fields: str) -> httpx.Response:
    data = {"exercise": "bicep_curl", "user_id": "demo", **fields}
    with open(video, "rb") as f:
        return httpx.post(
            base_url + "/api/jobs",
            data={k: v for k, v in data.items() if v is not None},
            files={"video": ("tiny.mp4", f, "video/mp4")},
            timeout=10,
        )


def poll_job(base_url: str, job_id: str, *, timeout: float = 15) -> list[dict]:
    """輪詢到 done／failed；回每次看到的快照（中間狀態也留著）。"""
    seen = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = httpx.get(f"{base_url}/api/jobs/{job_id}", timeout=5)
        assert r.status_code == 200, r.text
        seen.append(r.json())
        if seen[-1]["state"] in ("done", "failed"):
            return seen
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} not finished: {seen[-1] if seen else None}")
