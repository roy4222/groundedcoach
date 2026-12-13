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
        GC_POSE_CHECK="0",  # 假後端用的 python 沒有 groundedcoach；姿勢模型預檢在 real_env 測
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


def test_stop_under_systemd_refuses(env):
    """systemd 在管：stop.sh 不能說「沒在跑」然後結束碼 0（自查第 1 條）。"""
    r = sh("stop.sh", {**env, "FAKE_SYSTEMCTL_RC": "0"})
    assert r.returncode == 3, r.stdout + r.stderr
    assert "managed by systemd" in r.stderr and "not running" not in r.stdout


def test_bad_timeouts_are_refused_before_anything_happens(env):
    """逾時不是整數：先拒絕（結束碼 2），不啟動、不送訊號（自查第 6 條）。"""
    r = sh("start.sh", {**env, "GC_START_TIMEOUT": "abc"})
    assert r.returncode == 2 and "GC_START_TIMEOUT" in r.stderr, r.stdout + r.stderr
    assert not (_root(env) / "run" / "gc-backend.pid").exists()
    first = sh("start.sh", env)
    assert first.returncode == 0, first.stderr
    pid = _pid(first.stdout)
    r = sh("stop.sh", {**env, "GC_STOP_TIMEOUT": "20s"})
    assert r.returncode == 2 and "GC_STOP_TIMEOUT" in r.stderr, r.stdout + r.stderr
    assert _alive(pid)


def test_start_and_stop_agree_across_time_zones(env):
    """start 與 stop 的時區不同，照樣認得自己的後端（自查第 3 條）。"""
    r = sh("start.sh", {**env, "TZ": "America/New_York"})
    assert r.returncode == 0, r.stderr
    pid = _pid(r.stdout)
    s = sh("status.sh", {**env, "TZ": "Asia/Taipei"})
    assert s.returncode == 0 and f"running pid={pid}" in s.stdout, s.stdout
    t = sh("stop.sh", {**env, "TZ": "UTC"})
    assert t.returncode == 0, t.stdout + t.stderr
    assert not _alive(pid)


def test_spawned_command_line_names_the_module_from_the_start(env, tmp_path):
    """後端剛 fork、還沒 exec 成 -m <module> 的那一刻，指令列就要有 -m <module>，
    status／stop 才不會把它當成別的程式（自查第 9 條）。用包一層的 python 記下第一次的參數。"""
    py = _root(env) / ".venv" / "bin" / "python"
    py.unlink()
    argv_log = tmp_path / "argv.log"
    py.write_text(
        f'#!/bin/bash\nprintf "%s\\n" "$*" >> "{argv_log}"\nexec "{sys.executable}" "$@"\n'
    )
    py.chmod(0o755)
    r = sh("start.sh", env)
    assert r.returncode == 0, r.stdout + r.stderr
    first = argv_log.read_text().replace("\n", " ")
    assert " -m fake_gc_backend" in f" {first} ", first


def test_a_second_start_waits_for_the_lock(env):
    """兩個 start.sh 同時跑：後到的那個不動前一個的 pidfile（自查第 5 條）。"""
    lock = _root(env) / "run" / "start.lock"
    lock.mkdir(parents=True)
    holder = subprocess.Popen(["sleep", "60"])
    try:
        (lock / "pid").write_text(f"{holder.pid}\n")
        r = sh("start.sh", env)
        assert r.returncode == 1 and f"another start.sh (pid {holder.pid})" in r.stderr, r.stderr
        assert not (_root(env) / "run" / "gc-backend.pid").exists()
    finally:
        holder.kill()
        holder.wait()
    r = sh("start.sh", env)  # 持有人已經不在：接手，跑完把鎖還掉
    assert r.returncode == 0, r.stdout + r.stderr
    assert "taking over" in r.stderr
    assert not lock.exists()


def test_env_file_path_is_made_absolute(env, tmp_path):
    """GC_ENV_FILE 寫 ~ 或相對路徑：start.sh 檢查的和後端載入的是同一個檔（自查第 8 條）。"""
    gc_env = _root(env) / "env" / "gc.env"
    gc_env.parent.mkdir(parents=True)
    gc_env.write_text("# placeholder\n")
    r = sh("start.sh", {**env, "GC_ENV_FILE": "~/fitness_coach/gc-final/env/gc.env"})
    assert r.returncode == 0, r.stderr
    assert "api open" not in r.stdout
    assert _backend_env(env)["GC_ENV_FILE"] == str(gc_env)
    assert sh("stop.sh", env).returncode == 0
    r = subprocess.run(
        ["bash", str(DEPLOY / "start.sh")],
        env={**env, "GC_ENV_FILE": "gc-final/env/gc.env"},
        cwd=_root(env).parent,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    assert "api open" not in r.stdout
    assert _backend_env(env)["GC_ENV_FILE"] == str(gc_env)


def test_foreground_writes_the_pidfile(env):
    """--foreground（systemd 或 tmux 裡用）也寫 pidfile，status／stop 才看得到（自查第 2 條）。"""
    p = subprocess.Popen(
        ["bash", str(DEPLOY / "start.sh"), "--foreground"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.time() + 20
        while health(env, "--expect", "judge").returncode != 0:
            assert p.poll() is None and time.time() < deadline, "foreground backend did not come up"
            time.sleep(0.3)
        s = sh("status.sh", env)
        assert s.returncode == 0 and f"running pid={p.pid}" in s.stdout, s.stdout
        t = sh("stop.sh", env)
        assert t.returncode == 0 and f"stopped pid={p.pid}" in t.stdout, t.stdout + t.stderr
        p.wait(timeout=10)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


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


def test_health_empty_expectation_is_unusable(env, tmp_path):
    """預期清單是空的（資料夾打錯、GC_HEALTH_EXPECT=","）：不能回 OK（自查第 4 條）。"""
    assert sh("start.sh", env).returncode == 0
    r = health(env, "--expect", "")
    assert r.returncode == 2 and "nothing to check" in r.stderr, r.stdout + r.stderr
    r = health(env, GC_HEALTH_EXPECT=",")
    assert r.returncode == 2 and "nothing to check" in r.stderr, r.stdout + r.stderr
    r = health(env, GC_MCP_SERVERS_DIR=str(tmp_path / "no_such_dir"))
    assert r.returncode == 2 and "no_such_dir" in r.stderr, r.stdout + r.stderr
    # 設了但是空字串（.env.example 裡就是這樣）＝沒設：照預設清單查
    r = health(env, GC_HEALTH_EXPECT="", GC_MCP_SERVERS_DIR=str(tmp_path / "no_such_dir"))
    assert r.returncode == 2 and "no_such_dir" in r.stderr, r.stdout + r.stderr


def test_health_prints_the_servers_dir_with_a_tilde(env):
    servers = Path(env["HOME"]) / "servers"
    servers.mkdir()
    (servers / "judge.py").write_text('NAMESPACE = "judge"\n')
    assert sh("start.sh", env).returncode == 0
    r = health(env, GC_MCP_SERVERS_DIR=str(servers))
    assert r.returncode == 0, r.stdout
    assert "(from NAMESPACE in ~/servers/*.py)" in r.stdout and env["HOME"] not in r.stdout


def test_health_url_without_scheme_is_unusable(env):
    """--url 少了 http://：結束碼 2，不是 traceback 加 1（自查第 7 條）。"""
    for url in ("", "http://127.0.0.1:notaport", "127.0.0.1"):
        r = subprocess.run(
            [sys.executable, str(HEALTH), "--url", url],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert r.returncode == 2, (url, r.stdout + r.stderr)
        assert "Traceback" not in r.stderr, url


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
    e = {
        k: v
        for k, v in env.items()
        if k not in ("GC_BACKEND_MODULE", "PYTHONPATH", "GC_POSE_CHECK")
    }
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
    # 預設 MediaPipe、暫存根目錄沒有模型：fixture runner 不分析影片，只警告、照樣啟動
    assert "pose: mediapipe model not found" in r.stderr, r.stderr
    assert "pose: warning only" in r.stderr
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


def test_real_runner_refuses_without_the_pose_model(real_env):
    """真的分析（orchestrator）缺 MediaPipe 模型：不啟動，印出在這台抓模型的指令（ROY-668 在 Pi 上遇到）。"""
    r = sh("start.sh", {**real_env, "GC_API_RUNNER": "orchestrator"})
    assert r.returncode == 1, r.stdout + r.stderr
    err = r.stderr
    assert "pose: mediapipe model not found: ~/fitness_coach/gc-final/models/mediapipe/" in err, err
    assert "scripts/fetch_pose_models.sh full" in err
    assert "GC_MODEL_DIR=~/fitness_coach/gc-final/models" in err
    assert real_env["HOME"] not in r.stdout + err  # 路徑一律印成 ~
    assert not (_root(real_env) / "run" / "gc-backend.pid").exists()
    assert "started pid=" not in r.stdout


def test_pose_backend_that_raises_something_else_follows_the_same_rule(real_env):
    """建後端丟的不是 GCError（例：壞掉的 .task 檔，MediaPipe 丟自己的例外）：
    fixture 只警告，orchestrator 不啟動，兩種都不算「預檢當掉」。"""
    models = _root(real_env) / "models" / "mediapipe"
    models.mkdir(parents=True)
    (models / "pose_landmarker_full.task").write_bytes(b"not a model")
    bad = {**real_env, "GC_POSE_BACKEND": "mediapipe", "GC_MEDIAPIPE_MODEL": "full"}
    r = sh("start.sh", bad)
    assert r.returncode == 0 and "pose: warning only" in r.stderr, r.stdout + r.stderr
    assert sh("stop.sh", real_env).returncode == 0
    r = sh("start.sh", {**bad, "GC_API_RUNNER": "orchestrator"})
    assert r.returncode == 1 and "pose: " in r.stderr, r.stdout + r.stderr
    assert "crashed" not in r.stderr


def test_pose_backend_ready_is_reported(real_env):
    r = sh("start.sh", {**real_env, "GC_POSE_BACKEND": "fake", "GC_API_RUNNER": "orchestrator"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "pose: fake_sine ready" in r.stdout, r.stdout  # 後端 meta() 的名字
