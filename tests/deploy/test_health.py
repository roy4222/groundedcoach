"""deploy/pi（ROY-658 步驟 2）：start.sh／stop.sh／status.sh 與 scripts/health。

大多用假的後端測：暫存 HOME 底下建 ~/fitness_coach/gc-final/.venv/bin/python（指到目前的
Python），GC_BACKEND_MODULE 換成測試寫的小 HTTP server，它回 /api/health，並把收到的環境變數寫進
runs/env.json。test_real_backend_* 用 D1e 真的 groundedcoach.api（.venv 指到目前的 venv）。
每個測試結束時只停自己啟動的那個 PID。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT

DEPLOY = REPO_ROOT / "deploy" / "pi"
HEALTH = REPO_ROOT / "scripts" / "health"

FAKE_BACKEND = r'''
"""Stand-in for groundedcoach.api: GET /api/health only."""
import json, os, socket
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

if os.environ.get("FAKE_EXIT"):
    raise SystemExit("fake backend: refusing to start (FAKE_EXIT)")
Path(os.environ["GC_RUNS_DIR"], "env.json").write_text(json.dumps(dict(os.environ)))


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/api/health":
            self.send_response(404); self.end_headers(); return
        body = json.dumps({
            "status": "ok", "version": "0.1.0", "commit": os.environ.get("GC_COMMIT", "unknown"),
            "hostname": socket.gethostname(), "runner": "fixture",
            "namespaces": json.loads(os.environ.get("FAKE_NAMESPACES", "{}")),
        }).encode()
        self.send_response(int(os.environ.get("FAKE_STATUS", "200")))
        self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", int(os.environ["GC_API_PORT"])), H).serve_forever()
'''

# 照 D1e 真的 /api/health：每個掛載的 namespace 都列，值是工具數；standards 只有 resource 範本，
# 所以是 0 個工具（掛著、但沒有工具）。
NAMESPACES = {"judge": 1, "standards": 0, "vision": 2}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    root = home / "fitness_coach" / "gc-final"
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").symlink_to(sys.executable)
    mods = tmp_path / "mods"
    mods.mkdir()
    (mods / "fake_gc_backend.py").write_text(FAKE_BACKEND)
    bin_dir = tmp_path / "bin"  # 假 systemctl：預設回「沒在跑」，測試可改成 active
    bin_dir.mkdir()
    (bin_dir / "systemctl").write_text('#!/bin/sh\nexit "${FAKE_SYSTEMCTL_RC:-3}"\n')
    (bin_dir / "systemctl").chmod(0o755)
    e = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("GC_", "XDG_", "FAKE_")) and k not in ("PYTHONPATH",)
    }
    e.update(
        HOME=str(home),
        PATH=f"{bin_dir}{os.pathsep}{e['PATH']}",
        PYTHONPATH=str(mods),
        GC_BACKEND_MODULE="fake_gc_backend",
        GC_API_PORT=str(_free_port()),
        GC_START_TIMEOUT="20",
        GC_STOP_TIMEOUT="5",
        FAKE_NAMESPACES=json.dumps(NAMESPACES),
    )
    yield e
    pidfile = root / "run" / "gc-backend.pid"  # 收尾：只停這個測試自己啟動的後端
    if pidfile.exists():
        subprocess.run(["bash", str(DEPLOY / "stop.sh")], env=e, capture_output=True, timeout=30)


def _root(e: dict[str, str]) -> Path:
    return Path(e["HOME"]) / "fitness_coach" / "gc-final"


def sh(script: str, e: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(DEPLOY / script), *args], env=e, capture_output=True, text=True, timeout=60
    )


def health(e: dict[str, str], *args: str, **extra: str) -> subprocess.CompletedProcess:
    url = f"http://127.0.0.1:{e['GC_API_PORT']}"
    return subprocess.run(
        [sys.executable, str(HEALTH), "--url", url, *args],
        env={**e, **extra},
        capture_output=True,
        text=True,
        timeout=60,
    )


def _pid(out: str) -> int:
    word = next(w for w in out.split() if w.startswith("pid="))
    return int(word.removeprefix("pid="))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _backend_env(e: dict[str, str]) -> dict[str, str]:
    return json.loads((_root(e) / "runs" / "env.json").read_text())


# ---- start／status／health／stop 一輪 ------------------------------------------------------


def test_start_status_health_stop(env):
    r = sh("start.sh", env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "api open: no env file" in r.stdout
    assert r.stdout.splitlines()[-1].startswith("started pid=")
    pid = _pid(r.stdout)
    assert _alive(pid)

    seen = _backend_env(env)  # start.sh 給後端的環境
    root = _root(env)
    assert seen["GC_API_OPEN"] == "1"
    assert seen["GC_RUNS_DIR"] == str(root / "runs")
    assert seen["GC_ENV_FILE"] == str(root / "env" / "gc.env")
    assert seen["XDG_CACHE_HOME"] == str(root / ".cache")

    s = sh("status.sh", env)
    assert s.returncode == 0, s.stdout + s.stderr
    assert f"running pid={pid}" in s.stdout and "health=200" in s.stdout

    h = health(env, "--expect", "judge,standards,vision")
    assert h.returncode == 0, h.stdout
    assert "namespace judge: 1 tools" in h.stdout and "namespace standards: 0 tools" in h.stdout

    t = sh("stop.sh", env)
    assert t.returncode == 0 and f"stopped pid={pid}" in t.stdout
    assert not _alive(pid)
    s = sh("status.sh", env)
    assert s.returncode == 3 and s.stdout.strip() == "not running"


def test_start_twice_keeps_the_first(env):
    first = sh("start.sh", env)
    assert first.returncode == 0, first.stderr
    again = sh("start.sh", env)
    assert again.returncode == 0
    assert f"already running pid={_pid(first.stdout)}" in again.stdout


def test_health_checks_the_running_commit(env):
    r = sh("start.sh", {**env, "GC_COMMIT": "abc1234def"})
    assert r.returncode == 0, r.stderr
    h = health(env, "--commit", "abc1234", "--expect", "judge")
    assert h.returncode == 0, h.stdout
    h = health(env, "--commit", "fff9999", "--expect", "judge")
    assert h.returncode == 1 and "commit differs: running abc1234def" in h.stdout


# ---- 守門開關的三種情況 ---------------------------------------------------------------------


def test_env_file_present_does_not_open_the_api(env):
    gc_env = _root(env) / "env" / "gc.env"
    gc_env.parent.mkdir(parents=True)
    gc_env.write_text("# placeholder\n")
    r = sh("start.sh", env)
    assert r.returncode == 0, r.stderr
    assert "api open" not in r.stdout
    assert "GC_API_OPEN" not in _backend_env(env)


def test_api_keys_on_the_command_line_do_not_open_the_api(env):
    r = sh("start.sh", {**env, "GC_API_KEYS": "test-only"})
    assert r.returncode == 0, r.stderr
    assert "api open" not in r.stdout
    assert "GC_API_OPEN" not in _backend_env(env)


# ---- 拒絕與失敗 ---------------------------------------------------------------------------


def test_stop_refuses_a_pid_that_is_another_program(env):
    other = subprocess.Popen(["sleep", "60"])
    try:
        run = _root(env) / "run"
        run.mkdir(parents=True)
        (run / "gc-backend.pid").write_text(f"{other.pid}\n")
        r = sh("stop.sh", env)
        assert r.returncode == 2
        assert f"pid {other.pid} is not the gc backend" in r.stderr and "(sleep)" in r.stderr
        assert other.poll() is None  # 沒被送訊號
        assert (run / "gc-backend.pid").exists()
        assert sh("status.sh", env).returncode == 3
    finally:
        other.kill()
        other.wait()


def test_stop_refuses_same_module_with_another_start_time(env):
    """PID 被重用、而且剛好也是同一支模組：靠啟動時間分辨。"""
    r = sh("start.sh", env)
    assert r.returncode == 0, r.stderr
    pid = _pid(r.stdout)
    state = _root(env) / "run" / "gc-backend.state"
    real = state.read_text()
    state.write_text(
        "".join(
            "started=Mon Jan  1 00:00:00 2001\n" if line.startswith("started=") else line
            for line in real.splitlines(keepends=True)
        )
    )
    t = sh("stop.sh", env)
    assert t.returncode == 2 and _alive(pid)
    state.write_text(real)
    assert sh("stop.sh", env).returncode == 0
    assert not _alive(pid)


def test_stale_pidfile_is_cleaned_by_stop(env):
    gone = subprocess.Popen(["true"])
    gone.wait()
    run = _root(env) / "run"
    run.mkdir(parents=True)
    (run / "gc-backend.pid").write_text(f"{gone.pid}\n")
    assert sh("status.sh", env).returncode == 3
    r = sh("stop.sh", env)
    assert r.returncode == 0 and "stale pidfile" in r.stdout
    assert not (run / "gc-backend.pid").exists()


def test_systemd_active_refuses_start(env):
    r = sh("start.sh", {**env, "FAKE_SYSTEMCTL_RC": "0"})
    assert r.returncode == 3
    assert "managed by systemd" in r.stderr
    assert not (_root(env) / "run" / "gc-backend.pid").exists()
    s = sh("status.sh", {**env, "FAKE_SYSTEMCTL_RC": "0"})
    assert "managed by systemd" in s.stdout


def test_backend_that_exits_at_start_is_reported(env):
    first = sh("start.sh", {**env, "FAKE_EXIT": "1"})
    assert first.returncode == 1
    assert "exited during start" in first.stderr
    assert "refusing to start (FAKE_EXIT)" in first.stderr
    assert not (_root(env) / "run" / "gc-backend.pid").exists()
    again = sh("start.sh", {**env, "FAKE_EXIT": "1"})  # 只印這一次啟動的輸出，不混前一次
    assert again.stderr.count("refusing to start (FAKE_EXIT)") == 1


def test_port_in_use_is_refused(env):
    with socket.socket() as s:
        s.bind(("127.0.0.1", int(env["GC_API_PORT"])))
        s.listen()
        r = sh("start.sh", env)
    assert r.returncode == 1 and "already in use" in r.stderr


def test_not_installed(env):
    (_root(env) / ".venv" / "bin" / "python").unlink()
    r = sh("start.sh", env)
    assert r.returncode == 1 and "not installed" in r.stderr


def test_root_outside_fitness_coach_is_refused(env):
    for script in ("start.sh", "stop.sh", "status.sh"):
        r = sh(script, {**env, "GC_DEPLOY_ROOT": "~/pinto_bench"})
        assert r.returncode == 2, script
        assert "refuse: deploy root must be under ~/fitness_coach" in r.stderr


def test_survives_the_caller_going_away(env):
    """SSH 登出的近似：start.sh 的那個 shell 連同它的程序群組收到 HUP 後，後端還在。"""
    p = subprocess.Popen(
        ["bash", "-c", f'bash "{DEPLOY}/start.sh"; sleep 30'],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    line = ""
    while not line.startswith("started pid="):
        line = p.stdout.readline()
        assert line or p.poll() is None, "start.sh ended without starting"
    pid = _pid(line)
    os.killpg(p.pid, signal.SIGHUP)
    p.wait(timeout=10)
    time.sleep(0.5)
    assert _alive(pid)
    s = sh("status.sh", env)
    assert s.returncode == 0 and f"running pid={pid}" in s.stdout


# ---- scripts/health -----------------------------------------------------------------------


def test_health_red_then_green(env):
    assert sh("start.sh", env).returncode == 0
    expect = "vision,judge,standards,no_such_server"
    red = health(env, GC_HEALTH_EXPECT=expect)
    assert red.returncode == 1
    assert "missing: no_such_server (not mounted)" in red.stdout
    green = health(env, GC_HEALTH_EXPECT="vision,judge,standards")
    assert green.returncode == 0, green.stdout
    assert health(env, "--expect", "judge").returncode == 0  # --expect 優先於環境變數


def test_health_name_alone_means_mounted_even_with_zero_tools(env):
    """Prompt 或 resource 專用的子 server（coach、standards）沒有工具，照樣算在。"""
    assert sh("start.sh", env).returncode == 0
    r = health(env, "--expect", "standards")
    assert r.returncode == 0, r.stdout


def test_health_minimum_tool_count(env):
    """name:N＝至少 N 個工具。經 proxy 掛的子 server 斷線時名字還在、工具變 0，要靠這個抓。"""
    fake = {**env, "FAKE_NAMESPACES": '{"judge": 0, "standards": 4}'}
    assert sh("start.sh", fake).returncode == 0
    r = health(env, "--expect", "judge:1,standards")
    assert r.returncode == 1, r.stdout
    assert "missing: judge (0 tools, want at least 1)" in r.stdout
    assert health(env, "--expect", "standards:4").returncode == 0
    r = health(env, "--expect", "standards:5")
    assert r.returncode == 1 and "missing: standards (4 tools, want at least 5)" in r.stdout
    assert health(env, GC_HEALTH_EXPECT="judge:1").returncode == 1


def test_health_bad_expect_item_is_a_usage_error(env):
    assert sh("start.sh", env).returncode == 0
    for bad in ("judge:x", "judge:-1", "Judge", "judge:"):
        r = health(env, "--expect", bad)
        assert r.returncode == 2, (bad, r.stdout, r.stderr)
        assert "bad expect item" in r.stderr, bad


def test_health_default_expectation_reads_the_servers_dir(env, tmp_path):
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "judge.py").write_text('NAMESPACE = "judge"\n')
    (servers / "extra.py").write_text("NAMESPACE = 'extra'\n")
    (servers / "_helpers.py").write_text('NAMESPACE = "ignored"\n')
    assert sh("start.sh", env).returncode == 0
    r = health(env, GC_MCP_SERVERS_DIR=str(servers))
    assert r.returncode == 1
    assert "expect: extra, judge" in r.stdout and "missing: extra" in r.stdout


def test_health_default_expectation_ignores_how_many_tools(env, tmp_path):
    servers = tmp_path / "servers"
    servers.mkdir()
    (servers / "standards.py").write_text('NAMESPACE = "standards"\n')
    assert sh("start.sh", env).returncode == 0
    r = health(env, GC_MCP_SERVERS_DIR=str(servers))
    assert r.returncode == 0, r.stdout


def test_health_unreachable_and_not_200(env):
    r = health(env)  # 沒啟動
    assert r.returncode == 2 and "cannot reach" in r.stdout
    assert sh("start.sh", {**env, "FAKE_STATUS": "500"}).returncode == 1  # start 等不到 200
    r = health(env)
    assert r.returncode == 2 and "-> 500" in r.stdout


# ---- D1e 真的後端（groundedcoach.api） -------------------------------------------------------


@pytest.fixture
def real_env(env):
    """同一個暫存根目錄，但 .venv 指到目前的 venv、模組用預設的 groundedcoach.api。"""
    venv = _root(env) / ".venv"
    shutil.rmtree(venv)  # 只刪 env fixture 自己在暫存目錄建的那個
    venv.symlink_to(Path(sys.prefix), target_is_directory=True)
    e = {k: v for k, v in env.items() if k not in ("GC_BACKEND_MODULE", "PYTHONPATH")}
    e.update(GC_START_TIMEOUT="90", GC_COMMIT="0123456789abcdef0123456789abcdef01234567")
    yield e
    pidfile = _root(e) / "run" / "gc-backend.pid"
    if pidfile.exists():
        subprocess.run(["bash", str(DEPLOY / "stop.sh")], env=e, capture_output=True, timeout=60)
    venv.unlink()  # 只拿掉連結，不動它指到的 venv


def test_real_backend_start_health_stop(real_env):
    r = sh("start.sh", real_env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "api open: no env file" in r.stdout
    pid = _pid(r.stdout.splitlines()[-1])

    h = health(real_env, "--commit", real_env["GC_COMMIT"])  # 預設清單：servers/*.py 宣告的
    assert h.returncode == 0, h.stdout
    assert f"commit: {real_env['GC_COMMIT']}" in h.stdout
    assert f"host: {socket.gethostname()}" in h.stdout
    for ns in ("coach", "judge", "standards"):
        assert f"namespace {ns}: " in h.stdout, h.stdout

    red = health(real_env, GC_HEALTH_EXPECT="judge,standards,no_such_server")
    assert red.returncode == 1 and "missing: no_such_server (not mounted)" in red.stdout

    t = sh("stop.sh", real_env)
    assert t.returncode == 0 and f"stopped pid={pid}" in t.stdout, t.stdout + t.stderr
    assert not _alive(pid)
    assert sh("status.sh", real_env).stdout.strip() == "not running"
