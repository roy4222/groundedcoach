"""X7a 跨機器那一組的一鍵腳本（experiments/X7a_mcp_parallel/run_remote.sh）。

不連真的 Pi：PATH 前面放假的 ssh（在本機的假家目錄跑遠端指令）、假的 tailscale（記下每次呼叫、
serve 設定存在檔案）、假的 uv（不量測：用帶過來的 token 真的連一次 Pi 上的小 server，記下參數）。
小 server 是真的 bench_server.py，所以「token 走 stdin」「只停記下的 PID」「收尾一定跑」都是真的驗到。
驗的是步驟與收尾，不是跨機器的數字。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

# 假的 ssh 在本機跑「Pi 上的指令」，那些指令用 Linux 的 ss 與 /proc（和 Pi 一樣）
pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("ss") is None,
    reason="needs Linux ss and /proc, like the Pi side of run_remote.sh",
)

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "experiments" / "X7a_mcp_parallel" / "run_remote.sh"
PI_DNS = "pi.tailnet.example"  # 假的名稱；腳本照 tailscale status 給的用

FAKE_SSH = """\
#!/usr/bin/env bash
# ssh [-o X]... host cmd...：在假家目錄用 bash 跑 cmd（stdin 照樣接過去）
while [[ "$1" == -o ]]; do shift 2; done
shift  # host
cd "$FAKE_HOME" && HOME="$FAKE_HOME" exec bash -c "$*"
"""

FAKE_TAILSCALE = """\
#!/usr/bin/env bash
echo "$*" >> "$FAKE_STATE/tailscale.log"
cfg="$FAKE_STATE/serve.json"; [ -f "$cfg" ] || echo '{}' > "$cfg"
case "$*" in
  "status --json") echo '{"Self": {"DNSName": "__DNS__."}}' ;;
  "serve status --json") cat "$cfg" ;;
  "serve status") if grep -q 8443 "$cfg"; then echo "https://__DNS__:8443 (tailnet only)"; else echo "No serve config"; fi ;;
  "serve --bg --https=8443 http://127.0.0.1:"*)
    echo '{"TCP": {"8443": {"HTTPS": true}}, "Web": {"__DNS__:8443": {}}}' > "$cfg"
    [ -z "$FAKE_SERVE_DROP" ] || exit 255 ;;  # 設定已經套用、ssh 卻斷了
  "serve --https=8443 off") echo '{}' > "$cfg" ;;
  "ping -c 5 __DNS__") echo "pong from pi via endpoint-a in 3ms" ;;
  *) echo "fake tailscale: unexpected: $*" >&2; exit 9 ;;
esac
""".replace("__DNS__", PI_DNS)

# 假的 uv：`uv run --no-sync python -c …`（印版本）照跑；量測那一下改成用 token 真的連到小 server
FAKE_UV = """\
#!__PY__
import json, os, subprocess, sys

args = sys.argv[1:]
assert args[:3] == ["run", "--no-sync", "python"], args
rest = args[3:]
if rest[:1] == ["-c"]:
    sys.exit(subprocess.call([sys.executable, *rest]))
import asyncio
from fastmcp import Client

port = int(os.environ["FAKE_PI_PORT"])
token = os.environ["GC_BENCH_TOKEN"]

async def tools():
    async with Client(f"http://127.0.0.1:{port}/mcp", auth=token) as c:
        return sorted(t.name for t in await c.list_tools())

with open(os.path.join(os.environ["FAKE_STATE"], "token.txt"), "w") as fh:
    fh.write(token)  # 測試用的隨機值；測試拿來確認沒被印出來
record = {
    "argv": rest,
    "remote": os.environ.get("GC_BENCH_REMOTE"),
    "token_len": len(token),
    "tools": asyncio.run(tools()),
}
with open(os.path.join(os.environ["FAKE_STATE"], "bench.json"), "w") as fh:
    json.dump(record, fh)
print("fake bench: measured", flush=True)
import time
time.sleep(float(os.environ.get("FAKE_BENCH_SLEEP", "0")))
sys.exit(int(os.environ.get("FAKE_BENCH_RC", "0")))
""".replace("__PY__", sys.executable)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _write_exe(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


@pytest.fixture
def fake(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exe(bin_dir / "ssh", FAKE_SSH)
    _write_exe(bin_dir / "tailscale", FAKE_TAILSCALE)
    _write_exe(bin_dir / "uv", FAKE_UV)
    home = tmp_path / "pi-home"
    venv_bin = home / "fitness_coach" / "gc-final" / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    # Pi 的 venv python：exec 成這個測試的 python（有 fastmcp），PID 不變、指令列帶暫存資料夾
    _write_exe(venv_bin / "python", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    state = tmp_path / "state"
    state.mkdir()
    port = _free_port()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GC_PI_SSH": "pi-host",  # 假的 ssh 不看這個值
        "FAKE_HOME": str(home),
        "FAKE_STATE": str(state),
        "FAKE_PI_PORT": str(port),
    }
    env.pop("GC_BENCH_TOKEN", None)
    env.pop("GC_BENCH_REMOTE", None)
    yield {"env": env, "home": home, "state": state, "port": port, "tmp": tmp_path}
    # 保險：測試失敗時也不留下小 server（只收這個測試的 port 上的 PID）
    r = subprocess.run(["ss", "-ltnpH", f"sport = :{port}"], capture_output=True, text=True)
    for part in r.stdout.split("pid=")[1:]:
        pid = int(part.split(",")[0])
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _run(fake, *args: str, **env: str) -> subprocess.CompletedProcess:
    out = fake["tmp"] / "x7a_remote.json"
    return subprocess.run(
        ["bash", str(SCRIPT), "--port", str(fake["port"]), "--out", str(out), *args],
        cwd=ROOT,
        env={**fake["env"], **env},
        capture_output=True,
        text=True,
        timeout=120,
    )


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _pid_from(stdout: str) -> int:
    line = next(x for x in stdout.splitlines() if "小 server pid=" in x)
    return int(line.split("pid=")[1].split("（")[0])


def test_full_run_measures_then_cleans_up_only_its_own(fake):
    r = _run(fake, "--rounds", "3", "--remote-machine", "Fake Pi")
    assert r.returncode == 0, r.stdout + r.stderr
    rec = json.loads((fake["state"] / "bench.json").read_text())
    assert rec["tools"] == ["cpu", "wait"]  # token 經 ssh 的 stdin 到了 Pi，小 server 認得
    assert rec["token_len"] >= 40
    assert rec["remote"] == f"https://{PI_DNS}:8443/mcp"
    argv = rec["argv"]
    assert argv[0] == "scripts/bench_mcp.py"
    assert argv[argv.index("--targets") + 1] == "inproc,http,proxy,direct"
    assert argv[argv.index("--rounds") + 1] == "3"
    assert argv[argv.index("--pipeline-jobs") + 1] == "0"
    assert argv[argv.index("--remote-machine") + 1] == "Fake Pi"
    assert argv[argv.index("--network") + 1] == "tailnet direct, via tailscale serve (TLS)"
    assert "--remote" not in argv  # 網址只走環境變數，不在這台的程序清單

    pid = _pid_from(r.stdout)
    assert not _alive(pid)
    calls = (fake["state"] / "tailscale.log").read_text().splitlines()
    serve_calls = [c for c in calls if c.startswith("serve") and "status" not in c]
    assert serve_calls == [
        f"serve --bg --https=8443 http://127.0.0.1:{fake['port']}",
        "serve --https=8443 off",
    ]
    assert not any("reset" in c for c in calls)
    assert json.loads((fake["state"] / "serve.json").read_text()) == {}
    gc_final = fake["home"] / "fitness_coach" / "gc-final"
    assert not (gc_final / ".tmp").exists()  # 這次才建的 .tmp 也收掉
    assert (
        "收尾證據" in r.stdout and f"pid {pid} gone" in r.stdout and "No serve config" in r.stdout
    )
    assert "gone" in r.stdout.split("$ ls ")[1]


def test_existing_tmp_dir_is_kept(fake):
    keep = fake["home"] / "fitness_coach" / "gc-final" / ".tmp"
    keep.mkdir()
    (keep / "someone-else.txt").write_text("x")
    r = _run(fake, "--rounds", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sorted(p.name for p in keep.iterdir()) == ["someone-else.txt"]


def test_failed_bench_still_cleans_up_and_keeps_its_exit_code(fake):
    r = _run(fake, "--rounds", "1", FAKE_BENCH_RC="1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert not _alive(_pid_from(r.stdout))
    assert json.loads((fake["state"] / "serve.json").read_text()) == {}
    assert "收尾證據" in r.stdout


def test_ctrl_c_during_bench_still_cleans_up(fake):
    """量到一半按 Ctrl-C（整個前景程序群組收到 SIGINT）：照樣收尾，結束碼 130。"""
    out = fake["tmp"] / "x7a_remote.json"
    proc = subprocess.Popen(
        ["bash", str(SCRIPT), "--port", str(fake["port"]), "--rounds", "1", "--out", str(out)],
        cwd=ROOT,
        env={**fake["env"], "FAKE_BENCH_SLEEP": "60"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 60
        while not (fake["state"] / "bench.json").exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.2)
        time.sleep(0.5)
        os.killpg(proc.pid, signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
    assert proc.returncode == 130, stdout + stderr
    assert "收尾證據" in stdout
    assert not _alive(_pid_from(stdout))
    assert json.loads((fake["state"] / "serve.json").read_text()) == {}


def test_token_is_never_printed(fake):
    r = _run(fake, "--rounds", "1")
    assert r.returncode == 0, r.stdout + r.stderr
    log = next((fake["home"] / "fitness_coach" / "gc-final").rglob("server.log"), None)
    assert log is None  # 暫存資料夾整個刪了
    token = (fake["state"] / "token.txt").read_text()
    assert len(token) >= 40 and token not in r.stdout + r.stderr


def test_serve_applied_but_ssh_dropped_is_still_turned_off(fake):
    """tailscale serve 在 Pi 上套用了、ssh 卻斷了：收尾照樣關掉那一條、停掉小 server。"""
    r = _run(fake, "--rounds", "1", FAKE_SERVE_DROP="1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "tailscale serve 失敗" in r.stderr
    assert "serve --https=8443 off" in (fake["state"] / "tailscale.log").read_text()
    assert json.loads((fake["state"] / "serve.json").read_text()) == {}
    assert not _alive(_pid_from(r.stdout))
    assert not (fake["state"] / "bench.json").exists()  # 沒開始量


def test_busy_serve_port_stops_before_touching_the_pi(fake):
    (fake["state"] / "serve.json").write_text(
        json.dumps({"TCP": {"8443": {"HTTPS": True}}, "Web": {f"{PI_DNS}:8443": {}}})
    )
    r = _run(fake, "--rounds", "1")
    assert r.returncode == 2
    assert "8443" in r.stderr and "換 --serve-port" in r.stderr
    calls = (fake["state"] / "tailscale.log").read_text()
    assert "--bg" not in calls and "off" not in calls  # 別人的設定不動
    assert not (fake["home"] / "fitness_coach" / "gc-final" / ".tmp").exists()


def test_busy_local_port_on_the_pi_stops_early(fake):
    with socket.socket() as s:
        s.bind(("127.0.0.1", fake["port"]))
        s.listen()
        r = _run(fake, "--rounds", "1")
    assert r.returncode == 2 and "已經有人在聽" in r.stderr
    assert "--bg" not in (fake["state"] / "tailscale.log").read_text()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--rounds", "0"], "--rounds"),
        (["--serve-port", "80"], "埠要是"),
        (["--pi-root", "/etc"], "--pi-root"),
        (["--pi-root", "a/../b"], "--pi-root"),
        (["--targets", "inproc,http"], "proxy 或 direct"),
        (["--targets", "inproc,htp,direct"], "只能是"),
        (["--targets", "proxy,"], "逗號分隔"),
        (["--max-seconds", "30"], "--max-seconds"),
        (["--bogus"], "不認得"),
    ],
)
def test_bad_arguments_exit_2(fake, args, message):
    r = _run(fake, *args)
    assert r.returncode == 2 and message in r.stderr
    assert not (fake["state"] / "tailscale.log").exists()


def test_missing_ssh_target_exits_2(fake):
    env = dict(fake["env"])
    env.pop("GC_PI_SSH")
    r = subprocess.run(
        ["bash", str(SCRIPT)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30
    )
    assert r.returncode == 2 and "GC_PI_SSH" in r.stderr


def test_dry_run_prints_the_plan_without_ssh(fake):
    r = _run(fake, "--dry-run")
    assert r.returncode == 0
    assert "tailscale serve --bg --https=8443" in r.stdout
    assert "tailscale serve --https=8443 off" in r.stdout
    assert not (fake["state"] / "tailscale.log").exists()
    assert textwrap.dedent(r.stdout).count("\n") >= 8
