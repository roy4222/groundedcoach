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

from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.contracts import validate
from tests.fixtures.llm.synth_video import write_synth_mp4

REAL_CONTRACTS = REPO_ROOT / "contracts"
_ALIASES = {"event_list": "progress_event_list", "error": "error_response"}


def contract_errors(name: str, obj) -> list[str]:
    """回不合約的地方（空＝合法）。用 D1c 的 groundedcoach.contracts.validate
    （和 scripts/contract_check.py 同一個）；只驗 JSON Schema，跨欄位規則看 zod_errors。"""
    return validate(_ALIASES.get(name, name), obj)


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
def contracts_dir() -> Path:
    """fixture runner 讀的範例檔：合約正本的 fixtures/session、fixtures/report。"""
    return REAL_CONTRACTS


@pytest.fixture(autouse=True)
def _api_open(monkeypatch):
    monkeypatch.setenv("GC_API_OPEN", "1")


@pytest.fixture(autouse=True)
def report_store(monkeypatch, tmp_path):
    """報告存檔層用真的（ROY-675 的 groundedcoach.store.sessions）；GC_DATA_DIR 指到暫存資料夾，回它。

    GC_RUNS_DIR 也指到 api_settings 的 runs：存檔層存報告時讀 runs/sessions（這個 job 寫的那份），
    不能讀到開發機的 runs/ 或 .env 指的地方。
    """
    data = tmp_path / "data"
    monkeypatch.setenv("GC_DATA_DIR", str(data))
    monkeypatch.setenv("GC_RUNS_DIR", str(tmp_path / "runs"))
    return data


@pytest.fixture
def save_calls(monkeypatch) -> list[tuple[str, str]]:
    """包住真的 sessions.save_report（照樣存檔）：記每次呼叫的 (user_id, session_id)。
    同一組重存時索引仍只有一列，要靠這個抓「存了兩次」。只對同一個程序裡的 server 有效。"""
    from groundedcoach.store import sessions

    calls: list[tuple[str, str]] = []
    real = sessions.save_report

    def spy(user_id, session_id, report, **kw):
        calls.append((user_id, session_id))
        return real(user_id, session_id, report, **kw)

    monkeypatch.setattr(sessions, "save_report", spy)
    return calls


def stored_report(data_dir: Path, user_id: str, session_id: str) -> dict:
    """存檔層落檔的報告正本（$GC_DATA_DIR/users/<user_id>/reports/<session_id>.json）；
    同時檢查索引剛好一列、session_owners 記這組是 user_id 的。"""
    user = data_dir / "users" / user_id
    rows = json.loads((user / "index.json").read_text(encoding="utf-8"))
    assert [r["session_id"] for r in rows].count(session_id) == 1, rows
    owner = json.loads((data_dir / "session_owners" / f"{session_id}.json").read_text("utf-8"))
    assert owner["user_id"] == user_id
    return json.loads((user / "reports" / f"{session_id}.json").read_text(encoding="utf-8"))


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
    """跑 `python -m groundedcoach.api` 的子程序（真的存檔層，GC_DATA_DIR 在 runs 旁邊）；
    只停自己開的這個 PID。"""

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
            [sys.executable, "-m", "groundedcoach.api"],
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
