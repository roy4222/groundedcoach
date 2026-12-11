"""ROY-639 步驟 2：deploy/tailscale/serve.sh 只開、只關自己那一條，不開 Funnel、不 reset。

用假的 `tailscale`（放在 PATH 最前面）：設定存在一個 JSON 檔，格式照 `tailscale serve status --json`
（ServeConfig：Web["主機:埠"].Handlers[路徑].Proxy、TCP、AllowFunnel）。每次呼叫都記一行，
測試最後確認沒有呼叫過 reset、funnel、sudo。真的 Pi 上的行為由驗收第 5–8 條實跑。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT

SERVE = REPO_ROOT / "deploy" / "tailscale" / "serve.sh"
NODE = "pi.tailnet.example"  # 假的機器名；真的 ts.net 名稱不進 repo

FAKE_TAILSCALE = r"""#!/usr/bin/env python3
import json, os, sys
state_path, log_path = os.environ["FAKE_TS_STATE"], os.environ["FAKE_TS_LOG"]
args = sys.argv[1:]
with open(log_path, "a") as f:
    f.write(" ".join(args) + "\n")
cfg = json.load(open(state_path)) if os.path.exists(state_path) else {}
node = os.environ["FAKE_TS_NODE"]

def save():
    json.dump(cfg, open(state_path, "w"))

if args[:1] != ["serve"]:
    sys.exit("fake tailscale: only serve is supported")
rest = args[1:]
if rest == ["status", "--json"]:
    print(json.dumps(cfg, indent=2) if cfg else "{}")
    sys.exit(0)
if rest == ["status"]:
    if not cfg.get("Web"):
        print("No serve config")
    for hp, web in cfg.get("Web", {}).items():
        print("https://" + hp + " (tailnet only)")
        for m, h in web.get("Handlers", {}).items():
            print("|-- " + m + " proxy " + h.get("Proxy", "?"))
    sys.exit(0)
if os.environ.get("FAKE_TS_DENY"):
    print("sending serve config: Access denied: serve config denied", file=sys.stderr)
    print("Use 'sudo tailscale serve' or 'tailscale set --operator=$USER'", file=sys.stderr)
    sys.exit(1)
flags = {a.split("=", 1)[0]: a.split("=", 1)[1] for a in rest if a.startswith("--") and "=" in a}
pos = [a for a in rest if not a.startswith("--")]
if "--https" not in flags or "--set-path" not in flags or len(pos) != 1:
    sys.exit("fake tailscale: unexpected serve call: %r" % rest)
port, mount, hp = flags["--https"], flags["--set-path"], node + ":" + flags["--https"]
if pos == ["off"]:
    handlers = cfg.get("Web", {}).get(hp, {}).get("Handlers", {})
    if mount not in handlers:
        sys.exit("error: handler does not exist")
    del handlers[mount]
    if not handlers:
        del cfg["Web"][hp]
        cfg.get("TCP", {}).pop(port, None)
else:
    if "--bg" not in rest:
        sys.exit("fake tailscale: foreground serve would block")
    cfg.setdefault("TCP", {})[port] = {"HTTPS": True}
    cfg.setdefault("Web", {}).setdefault(hp, {}).setdefault("Handlers", {})[mount] = {"Proxy": pos[0]}
    print("Available within your tailnet: https://" + node + "/")
save()
"""


@pytest.fixture
def ts(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "tailscale"
    fake.write_text(FAKE_TAILSCALE)
    fake.chmod(0o755)
    sudo = bin_dir / "sudo"
    sudo.write_text(f'#!/usr/bin/env bash\necho "sudo $*" >> "{tmp_path / "sudo.log"}"\nexit 1\n')
    sudo.chmod(0o755)
    state = tmp_path / "serve.json"
    log = tmp_path / "ts.log"

    class TS:
        def set(self, cfg: dict) -> None:
            state.write_text(json.dumps(cfg))

        def cfg(self) -> dict:
            return json.loads(state.read_text()) if state.exists() else {}

        def calls(self) -> list[str]:
            return log.read_text().splitlines() if log.exists() else []

        def mutating(self) -> list[str]:
            return [c for c in self.calls() if not c.startswith("serve status")]

        def run(self, *args: str, **env_extra: str):
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith("GC_TS_") and k not in ("GC_PORT", "GC_API_PORT")
            }
            env.update(
                PATH=f"{bin_dir}:{env['PATH']}",
                FAKE_TS_STATE=str(state),
                FAKE_TS_LOG=str(log),
                FAKE_TS_NODE=NODE,
                TMPDIR=str(tmp_path),
            )
            env.update(env_extra)
            return subprocess.run(
                ["bash", str(SERVE), *args], env=env, capture_output=True, text=True, timeout=60
            )

    yield TS()
    calls = log.read_text().splitlines() if log.exists() else []
    assert not any(c.startswith(("serve reset", "funnel")) for c in calls), calls
    assert not any("reset" in c.split() for c in calls), calls
    assert not (tmp_path / "sudo.log").exists()


def _handlers(cfg: dict, port: str = "443") -> dict:
    return cfg.get("Web", {}).get(f"{NODE}:{port}", {}).get("Handlers", {})


def test_on_adds_our_api_entry_with_path_kept(ts):
    r = ts.run("on")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _handlers(ts.cfg()) == {"/api": {"Proxy": "http://127.0.0.1:8080/api"}}
    assert ts.mutating() == ["serve --bg --https=443 --set-path=/api http://127.0.0.1:8080/api"]
    assert (
        f"on: https://{NODE}/api -> http://127.0.0.1:8080/api (tailnet only, no Funnel)" in r.stdout
    )


def test_on_twice_is_a_no_op(ts):
    assert ts.run("on").returncode == 0
    r = ts.run("on")
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("already on:")
    assert len(ts.mutating()) == 1


def test_off_removes_only_ours_and_keeps_other_entries(ts):
    others = {
        "TCP": {"443": {"HTTPS": True}, "8443": {"HTTPS": True}},
        "Web": {
            f"{NODE}:443": {"Handlers": {"/grafana": {"Proxy": "http://127.0.0.1:3000"}}},
            f"{NODE}:8443": {"Handlers": {"/api": {"Proxy": "http://127.0.0.1:9999/api"}}},
        },
    }
    ts.set(others)
    r = ts.run("on")
    assert r.returncode == 0, r.stderr
    assert "other paths on port 443 (left as they are): /grafana" in r.stdout
    assert set(_handlers(ts.cfg())) == {"/api", "/grafana"}

    r = ts.run("off")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "still on port 443: /grafana" in r.stdout
    assert ts.cfg() == others  # 別人的兩條原封不動
    assert ts.mutating()[-1] == "serve --https=443 --set-path=/api off"

    r = ts.run("off")
    assert r.returncode == 0 and r.stdout.startswith("already off")


def test_foreign_entry_on_our_path_is_left_alone(ts):
    foreign = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {f"{NODE}:443": {"Handlers": {"/api": {"Proxy": "http://127.0.0.1:5000/api"}}}},
    }
    ts.set(foreign)
    for cmd in ("on", "off"):
        r = ts.run(cmd)
        assert r.returncode == 3, r.stdout + r.stderr
        assert "http://127.0.0.1:5000/api" in r.stderr
    assert ts.cfg() == foreign
    assert ts.mutating() == []


def test_refuses_when_funnel_or_tcp_holds_the_port(ts):
    ts.set({"AllowFunnel": {f"{NODE}:443": True}})
    r = ts.run("on")
    assert r.returncode == 3 and "Funnel" in r.stderr
    ts.set({"TCP": {"443": {"TCPForward": "127.0.0.1:22"}}})
    r = ts.run("on")
    assert r.returncode == 3 and "TCP forwarding" in r.stderr
    assert ts.mutating() == []


def test_refuses_to_shadow_a_parent_path_of_another_entry(ts):
    root = {
        "TCP": {"443": {"HTTPS": True}},
        "Web": {f"{NODE}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}},
    }
    ts.set(root)
    r = ts.run("on")
    assert r.returncode == 3, r.stdout + r.stderr
    assert "already serves /" in r.stderr
    assert ts.cfg() == root and ts.mutating() == []
    # 換一個埠就沒有衝突
    assert ts.run("on", GC_TS_HTTPS_PORT="8443").returncode == 0


def test_other_port_and_backend_port(ts):
    r = ts.run("on", GC_TS_HTTPS_PORT="8443", GC_API_PORT="9000")
    assert r.returncode == 0, r.stderr
    assert _handlers(ts.cfg(), "8443") == {"/api": {"Proxy": "http://127.0.0.1:9000/api"}}
    assert f"https://{NODE}:8443/api" in r.stdout


def test_root_path_exposes_whole_origin(ts):
    r = ts.run("on", GC_TS_SERVE_PATH="/")
    assert r.returncode == 0, r.stderr
    assert _handlers(ts.cfg()) == {"/": {"Proxy": "http://127.0.0.1:8080"}}


def test_permission_denied_asks_boss_and_never_sudo(ts):
    r = ts.run("on", FAKE_TS_DENY="1")
    assert r.returncode == 4, r.stdout + r.stderr
    assert "sudo tailscale set --operator=$USER" in r.stderr
    assert ts.cfg() == {}


def test_status_shows_entry_and_funnel_off(ts):
    ts.run("on")
    r = ts.run("status")
    assert r.returncode == 0, r.stderr
    assert "|-- /api proxy http://127.0.0.1:8080/api" in r.stdout  # tailscale 自己的輸出
    assert f"ours: on (https://{NODE}/api)" in r.stdout
    assert "funnel on port 443: off" in r.stdout


@pytest.mark.parametrize(
    "args, env",
    [
        (("on",), {"GC_PORT": "8080", "GC_API_PORT": "9000"}),
        (("on",), {"GC_TS_SERVE_PATH": "/api/"}),
        (("on",), {"GC_TS_SERVE_PATH": "/../mcp"}),
        (("on",), {"GC_TS_HTTPS_PORT": "0"}),
        (("reset",), {}),
        (("on", "off"), {}),
        ((), {}),
    ],
)
def test_bad_usage_exits_2_without_touching_tailscale(ts, args, env):
    r = ts.run(*args, **env)
    assert r.returncode == 2, r.stdout + r.stderr
    assert ts.calls() == []
