"""ROY-639 步驟 1：deploy/tunnel 的設定產生器、引導腳本、上限探針。

- render.sh：只放行「主機名＋^/api/」，其餘 404；缺值或值不對就不印設定；環境檔只讀那幾個名字、不 source。
- 有 cloudflared 才跑的實測：ingress validate 印 OK；/api/health 命中 #0、/mcp 命中 #1；
  拿掉路徑限制後 /mcp 變成命中 #0（先紅後綠）。沒有 cloudflared 就 skip（CI 沒裝）；
  GC_TEST_CLOUDFLARED 可以指到不在 PATH 上的執行檔。
- wizard.sh --dry-run 什麼都不執行；互動模式沒按 y 就不跑任何會改機器的指令。
  不是 dry-run 時拒絕佔位主機名（README 的 gc.example.com 留在 shell 裡也不會被拿去跑 DNS）；
  第 7 步的 Tunnel ID 一定來自 tunnel.env，環境變數裡別的 GC_TUNNEL_ID 蓋不過去。
- 第 2 步裝 cloudflared 前，自動跟同一個 release 的 release notes 比 SHA-256，不符就不裝。
- 印出來的路徑不帶使用者名稱（$HOME 寫成 ~ 或 "$HOME/..."）；GC_TUNNEL_PROTOCOL 存進 tunnel.env。
- probe_limits.sh 從回應內容分出是 Cloudflare 擋的還是後端擋的。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT

TUNNEL = REPO_ROOT / "deploy" / "tunnel"
RENDER = TUNNEL / "render.sh"
WIZARD = TUNNEL / "wizard.sh"
PROBE = TUNNEL / "probe_limits.sh"
HOST = "gc.example.com"
# wizard 的互動測試用：不是佔位字（尾巴像 example.com，但不是它的子網域）。只給替身指令看，不會連出去。
WIZ_HOST = "api.notexample.com"
TID = "11111111-2222-3333-4444-555555555555"
OUR_VARS = (
    "GC_PUBLIC_HOST",
    "GC_TUNNEL_ID",
    "GC_TUNNEL_NAME",
    "GC_TUNNEL_CREDENTIALS",
    "GC_TUNNEL_PROTOCOL",
    "GC_PORT",
    "GC_API_PORT",
    "GC_DEPLOY_ROOT",
    "GC_PROBE_TIMEOUT",
)


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in OUR_VARS}
    env["HOME"] = str(tmp_path / "home")
    env.update(extra)
    return env


def _run(script: Path, *args: str, env: dict[str, str], stdin: str = "", cwd: Path | None = None):
    return subprocess.run(
        ["bash", str(script), *args],
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=120,
        cwd=cwd,
    )


def _render(tmp_path: Path, *args: str, **extra: str):
    base = {"GC_PUBLIC_HOST": HOST, "GC_TUNNEL_ID": TID}
    base.update(extra)
    return _run(RENDER, *args, env=_env(tmp_path, **{k: v for k, v in base.items() if v}))


def _config_lines(stdout: str) -> list[str]:
    return [ln for ln in stdout.splitlines() if ln and not ln.startswith("#")]


# ---------------------------------------------------------------- render.sh


def test_render_only_api_path_reaches_backend(tmp_path: Path):
    r = _render(tmp_path)
    assert r.returncode == 0, r.stderr
    assert _config_lines(r.stdout) == [
        f"tunnel: {TID}",
        f"credentials-file: {tmp_path / 'home' / '.cloudflared' / (TID + '.json')}",
        "ingress:",
        f"  - hostname: {HOST}",
        "    path: ^/api/",
        "    service: http://127.0.0.1:8080",
        "  - service: http_status:404",
    ]
    assert "credentials file not there yet" in r.stderr  # 提醒，但不擋 validate


@pytest.mark.parametrize("slash", ["", "/"])
def test_render_note_writes_home_as_tilde(tmp_path: Path, slash: str):
    # 輸出可能被貼進 PR：路徑裡不能有使用者名稱（HOME 尾巴多一個 / 也一樣）
    r = _render(tmp_path, HOME=f"{tmp_path / 'home'}{slash}")
    assert r.returncode == 0, r.stderr
    assert f"(~/.cloudflared/{TID}.json)" in r.stderr
    assert str(tmp_path) not in r.stderr


def test_render_port_protocol_credentials_and_case(tmp_path: Path):
    creds = tmp_path / "c.json"
    creds.write_text("{}")
    r = _render(
        tmp_path,
        GC_PUBLIC_HOST="GC.Example.COM",
        GC_TUNNEL_ID=TID.upper(),
        GC_API_PORT="9000",
        GC_TUNNEL_PROTOCOL="http2",
        GC_TUNNEL_CREDENTIALS=str(creds),
    )
    assert r.returncode == 0, r.stderr
    lines = _config_lines(r.stdout)
    assert f"tunnel: {TID}" in lines
    assert f"credentials-file: {creds}" in lines
    assert "protocol: http2" in lines
    assert f"  - hostname: {HOST}" in lines
    assert "    service: http://127.0.0.1:9000" in lines
    assert r.stderr == ""


@pytest.mark.parametrize(
    "extra, needle",
    [
        ({"GC_PUBLIC_HOST": ""}, "GC_PUBLIC_HOST is not set"),
        ({"GC_TUNNEL_ID": ""}, "GC_TUNNEL_ID is not set"),
        ({"GC_PUBLIC_HOST": "https://gc.example.com"}, "plain hostname"),
        ({"GC_PUBLIC_HOST": "gc.example.com/api"}, "plain hostname"),
        ({"GC_PUBLIC_HOST": "gc.example.com:443"}, "plain hostname"),
        ({"GC_PUBLIC_HOST": "*.example.com"}, "plain hostname"),
        ({"GC_PUBLIC_HOST": "localhost"}, "plain hostname"),
        ({"GC_TUNNEL_ID": "gc-pi"}, "tunnel UUID"),
        ({"GC_PORT": "8080", "GC_API_PORT": "9000"}, "disagree"),
        ({"GC_PORT": "0"}, "1-65535"),
        ({"GC_PORT": "70000"}, "1-65535"),
        ({"GC_TUNNEL_PROTOCOL": "h3"}, "auto, http2 or quic"),
        ({"GC_TUNNEL_CREDENTIALS": "relative.json"}, "absolute path"),
        ({"GC_TUNNEL_CREDENTIALS": "/x y.json"}, "absolute path"),
    ],
)
def test_render_refuses_bad_input_and_prints_no_config(tmp_path: Path, extra, needle):
    r = _render(tmp_path, **extra)
    assert r.returncode == 2, r.stdout + r.stderr
    assert r.stdout == ""
    assert needle in r.stderr


def test_render_env_file_reads_only_its_names_and_never_sources(tmp_path: Path):
    marker = tmp_path / "sourced"
    secret = "zz-" + "not-a-real-value-" * 2
    env_file = tmp_path / "host.env"
    env_file.write_text(
        f"OPENROUTER_API_KEY={secret}\n"
        f"touch {marker}\n"
        f"GC_API_KEYS=$(touch {marker})\n"
        f"export GC_TUNNEL_ID='{TID}'\n"
        f'GC_PUBLIC_HOST="api.example.org"\r\n'
        "GC_PORT=9100\n"
    )
    r = _run(RENDER, "--env-file", str(env_file), env=_env(tmp_path))
    assert r.returncode == 0, r.stderr
    lines = _config_lines(r.stdout)
    assert f"tunnel: {TID}" in lines
    assert "  - hostname: api.example.org" in lines
    assert "    service: http://127.0.0.1:9100" in lines
    assert secret not in r.stdout + r.stderr
    assert not marker.exists()

    # 環境變數優先於檔案
    r = _run(RENDER, "--env-file", str(env_file), env=_env(tmp_path, GC_PUBLIC_HOST=HOST))
    assert r.returncode == 0, r.stderr
    assert f"  - hostname: {HOST}" in _config_lines(r.stdout)

    r = _run(RENDER, "--env-file", str(tmp_path / "missing.env"), env=_env(tmp_path))
    assert r.returncode == 2 and r.stdout == ""


def test_render_stops_when_template_loses_the_path_rule(tmp_path: Path):
    copy = tmp_path / "tunnel"
    shutil.copytree(TUNNEL, copy)
    tpl = copy / "config.example.yml"
    tpl.write_text("".join(ln for ln in tpl.read_text().splitlines(True) if "path:" not in ln))
    env = _env(tmp_path, GC_PUBLIC_HOST=HOST, GC_TUNNEL_ID=TID)
    r = _run(copy / "render.sh", env=env)
    assert r.returncode == 3, r.stdout + r.stderr
    assert r.stdout == ""


def test_example_has_placeholders_only_and_the_two_rules():
    lines = [
        ln
        for ln in (TUNNEL / "config.example.yml").read_text().splitlines()
        if ln and not ln.startswith("#")
    ]
    assert lines == [
        "tunnel: 00000000-0000-0000-0000-000000000000",
        "credentials-file: /etc/cloudflared/00000000-0000-0000-0000-000000000000.json",
        "ingress:",
        "  - hostname: gc.example.com",
        "    path: ^/api/",
        "    service: http://127.0.0.1:8080",
        "  - service: http_status:404",
    ]


def test_service_template_has_placeholders_and_no_install_side_effects():
    text = (TUNNEL / "cloudflared-gc.service.example").read_text()
    for ph in ("__GC_USER__", "__GC_DEPLOY_ROOT__", "__GC_CLOUDFLARED__"):
        assert ph in text
    exec_start = next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))
    assert "--no-autoupdate" in exec_start
    assert "__GC_DEPLOY_ROOT__/tunnel/config.yml tunnel run" in exec_start


# ------------------------------------------------------- cloudflared 實測（有才跑）


def _cloudflared() -> str:
    path = os.environ.get("GC_TEST_CLOUDFLARED") or shutil.which("cloudflared")
    if not path:
        pytest.skip("cloudflared not installed (set GC_TEST_CLOUDFLARED to its path to run this)")
    return path


def _matched(cf: str, cfg: Path, url: str) -> str:
    r = subprocess.run(
        [cf, "tunnel", "--config", str(cfg), "ingress", "rule", url],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr  # 不管命中哪條都是 0，所以要看文字
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("Matched rule #"))
    return line.removeprefix("Matched rule ")


def test_cloudflared_only_api_matches_backend_red_without_path(tmp_path: Path):
    cf = _cloudflared()
    r = _render(tmp_path, GC_TUNNEL_PROTOCOL="http2")
    assert r.returncode == 0, r.stderr
    cfg = tmp_path / "config.yml"
    cfg.write_text(r.stdout)

    v = subprocess.run(
        [cf, "tunnel", "--config", str(cfg), "ingress", "validate"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert v.returncode == 0, v.stdout + v.stderr
    assert "OK" in v.stdout.splitlines()

    assert _matched(cf, cfg, f"https://{HOST}/api/health") == "#0"
    assert _matched(cf, cfg, f"https://{HOST}/api/jobs/abc/events?after=3") == "#0"
    for url in (
        f"https://{HOST}/mcp",
        f"https://{HOST}/mcp/",
        f"https://{HOST}/apix",
        f"https://{HOST}/api",
        f"https://{HOST}/",
        f"https://{HOST}/API/health",
        "https://other.example.com/api/health",
    ):
        assert _matched(cf, cfg, url) == "#1", url

    # 先紅：拿掉路徑限制，/mcp 就會進後端
    nopath = tmp_path / "nopath.yml"
    nopath.write_text("".join(ln for ln in cfg.read_text().splitlines(True) if "path:" not in ln))
    assert _matched(cf, nopath, f"https://{HOST}/mcp") == "#0"


# ------------------------------------------------------------------ wizard.sh

DANGEROUS = (
    "cloudflared",
    "sudo",
    "systemctl",
    "dpkg",
    "curl",
    "tee",
    "mkdir",
    "mv",
    "getent",
    "timeout",
    "python3",
    "kill",
    "journalctl",
)


def _stub_bin(
    tmp_path: Path,
    fail: tuple[str, ...] = (),
    real: tuple[str, ...] = (),
    bodies: dict[str, str] | None = None,
) -> tuple[Path, Path]:
    """每個 DANGEROUS 指令換成只記一行的替身；fail 裡的回 1，其他回 0。
    real 裡的用真的指令；bodies 給某個替身記完那一行之後要跑的 bash（自己決定輸出與結束碼）。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    for name in DANGEROUS:
        if name in real:
            continue
        rest = (bodies or {}).get(name, f"exit {1 if name in fail else 0}")
        stub = bin_dir / name
        stub.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{log}"\n{rest}\n')
        stub.chmod(0o755)
    return bin_dir, log


def _wizard_env(tmp_path: Path, bin_dir: Path, **extra: str) -> dict[str, str]:
    env = _env(tmp_path, **{"GC_DEPLOY_ROOT": str(tmp_path / "root"), **extra})
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    (tmp_path / "home").mkdir(exist_ok=True)
    return env


def test_wizard_dry_run_prints_every_step_and_runs_nothing(tmp_path: Path):
    bin_dir, log = _stub_bin(tmp_path)
    r = _run(WIZARD, "--dry-run", env=_wizard_env(tmp_path, bin_dir), stdin="y\n" * 50)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stderr == ""
    assert not log.exists(), log.read_text()  # 一個指令都沒跑
    assert list((tmp_path / "home").iterdir()) == []
    assert not (tmp_path / "root").exists()

    out = r.stdout
    assert "DRY RUN" in out and "Dry run done: nothing was executed." in out
    steps = out.split("== Step ")[1:]
    assert len(steps) == 12
    for n, block in enumerate(steps, start=1):
        assert block.startswith(f"{n}/12: ")
        assert "Confirm" in block and "Expect:" in block and "If it fails:" in block
    for needle in (
        "cloudflared tunnel login",
        'cloudflared tunnel create "$GC_TUNNEL_NAME"',
        "ingress validate",
        "Matched rule #0",
        "Matched rule #1",
        "cloudflared tunnel route dns",
        "--pidfile",
        "probe_limits.sh",
        "systemctl enable --now cloudflared-gc.service",
        "region1.v2.argotunnel.com/7844",
        "GC_TUNNEL_PROTOCOL=http2",
        "sha256sum -c",
    ):
        assert needle in out, needle


def test_wizard_interactive_quit_runs_only_the_read_only_check(tmp_path: Path):
    bin_dir, log = _stub_bin(tmp_path, fail=("curl",))
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST=WIZ_HOST)
    r = _run(WIZARD, env=env, stdin="q\n")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "stopped at step 1/12" in r.stdout
    calls = log.read_text().splitlines()
    assert calls == ["curl -fsS http://127.0.0.1:8080/api/health"]


def test_wizard_interactive_skipping_never_changes_the_machine(tmp_path: Path):
    bin_dir, log = _stub_bin(tmp_path, fail=("curl", "cloudflared", "getent", "timeout"))
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST=WIZ_HOST)
    r = _run(WIZARD, env=env, stdin="s\n" * 40)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "you skipped step(s): 1 2 3 4 5 6 7 8 9 10 11 12" in r.stdout
    calls = log.read_text().splitlines() if log.exists() else []
    # 只有唯讀的檢查：版本、列 tunnel、health；沒有 sudo、安裝、登入、建立、DNS、systemd
    for call in calls:
        assert call.split()[0] in ("curl", "cloudflared", "timeout", "getent", "python3"), call
        assert not call.startswith(("cloudflared tunnel login", "cloudflared tunnel create")), call
        assert "route dns" not in call and " run" not in call, call
    assert not (tmp_path / "root").exists()


# macOS（BSD md5）的 sha256sum -c：格式不對的行只警告、跳過，沒有 --strict 就結束碼 0
# （apple-oss-distributions/text_cmds md5/md5.c 的 gnu_check 與 main 結尾）。GNU 的會回 1。
SHA256SUM_BSD_LENIENT = """cat > /dev/null
for a in "$@"; do [ "$a" = --strict ] && exit 1; done
echo "sha256sum: WARNING: 1 line is improperly formatted" >&2
exit 0"""


@pytest.mark.parametrize("sha256sum", ["host", "bsd-lenient"])
def test_wizard_failed_command_is_never_confirmed_by_its_check(tmp_path: Path, sha256sum: str):
    # 第 2 步：cloudflared --version 先失敗（還沒裝）→ 按 y → python3 是替身、拿不到 SHA-256
    # → 不能再跑檢查來「確認」，也不能走到 sudo dpkg。不管這台的 sha256sum 是 GNU 還是 macOS 的。
    bin_dir, log = _stub_bin(tmp_path, fail=("cloudflared",))
    if sha256sum == "bsd-lenient":
        stub = bin_dir / "sha256sum"
        stub.write_text(
            f'#!/usr/bin/env bash\necho "sha256sum $*" >> "{log}"\n{SHA256SUM_BSD_LENIENT}\n'
        )
        stub.chmod(0o755)
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST="API.NotExample.com", TMPDIR=str(tmp_path))
    r = _run(WIZARD, env=env, stdin="y\nq\n")
    assert r.returncode == 1, r.stdout + r.stderr
    step2 = r.stdout.split("== Step 2/12")[1]
    assert "the command failed" in step2 and "not confirmed" in step2
    assert "-> OK" not in step2
    calls = log.read_text().splitlines()
    assert calls.count("cloudflared --version") == 1  # 只有事前檢查那一次
    assert not any(c.startswith(("sudo", "dpkg -i", "sha256sum")) for c in calls), calls
    assert "no valid SHA-256" in r.stderr  # 在 sha256sum 之前就擋下，不靠它的結束碼
    assert f'GC_PUBLIC_HOST="{WIZ_HOST}"' in r.stdout  # 環境變數的大寫也轉小寫


@pytest.mark.parametrize(
    "host",
    [
        "gc.example.com",
        "example.org",
        "API.EXAMPLE.NET",
        "gc.example",
        "gc.test",
        "gc.invalid",
        "x.localhost",
    ],
)
def test_wizard_refuses_placeholder_hosts_before_any_step(tmp_path: Path, host: str):
    # README 驗規則那段的 gc.example.com 若留在 shell 裡，wizard 不能默默沿用、拿去 Boss 的真網域跑 DNS
    bin_dir, log = _stub_bin(tmp_path)
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST=host)
    r = _run(WIZARD, env=env, stdin="y\n" * 50)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "placeholder" in r.stderr
    assert "== Step" not in r.stdout
    assert not log.exists(), log.read_text()  # 一個指令都沒跑
    # dry-run 只印、不跑，佔位字照樣可以拿來看步驟
    r = _run(WIZARD, "--dry-run", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not log.exists(), log.read_text()


def test_wizard_refuses_a_typed_placeholder_host(tmp_path: Path):
    bin_dir, log = _stub_bin(tmp_path)
    r = _run(WIZARD, env=_wizard_env(tmp_path, bin_dir), stdin="gc.example.com\n" + "y\n" * 50)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "placeholder" in r.stderr
    assert not log.exists(), log.read_text()


# 第 6、7 步實際跑：cloudflared 用替身回答（列 tunnel、validate、rule），python3／mkdir／mv 用真的。
CLOUDFLARED_STUB = """case "$*" in
  --version) echo "cloudflared version 2026.12.0 (stub)" ;;
  "tunnel list --name gc-pi -o json") echo '[{"id":"%s","name":"gc-pi"}]' ;;
  *" ingress validate") echo OK ;;
  *" ingress rule "*/api/*) echo "Matched rule #0" ;;
  *" ingress rule "*) echo "Matched rule #1" ;;
  *) exit 1 ;;
esac"""


def _wizard_to_step_8(tmp_path: Path, stdin: str = "y\ny\nq\n", again: bool = False, **extra: str):
    """第 1–5 步都已完成（替身回 0、cert.pem 和憑證檔都在），第 6、7 步答 y，第 8 步（DNS）答 q。
    again=True：沿用上一次的替身和 home，模擬在新的 shell 重跑。"""
    home = tmp_path / "home"
    if again:
        bin_dir, log = tmp_path / "bin", tmp_path / "calls.log"
    else:
        bin_dir, log = _stub_bin(
            tmp_path,
            real=("python3", "mkdir", "mv"),
            bodies={"cloudflared": CLOUDFLARED_STUB % TID},
        )
        (home / ".cloudflared").mkdir(parents=True)
        (home / ".cloudflared" / "cert.pem").write_text("stub\n")
        (home / ".cloudflared" / f"{TID}.json").write_text("{}\n")
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST=WIZ_HOST, **extra)
    r = _run(WIZARD, env=env, stdin=stdin)
    return r, log, home, tmp_path / "root" / "tunnel"


def test_wizard_step7_takes_the_tunnel_id_from_tunnel_env_not_the_environment(tmp_path: Path):
    # README 那段的 export 留下 GC_TUNNEL_ID（還有自訂的憑證路徑）時，第 7 步產生的設定仍要用
    # 第 6 步寫進 tunnel.env 的真 ID 和它的憑證檔。
    other = "99999999-8888-7777-6666-555555555555"
    r, log, home, tdir = _wizard_to_step_8(
        tmp_path, GC_TUNNEL_ID=other, GC_TUNNEL_CREDENTIALS=str(tmp_path / "elsewhere.json")
    )
    assert r.returncode == 1, r.stdout + r.stderr
    assert "stopped at step 8/12" in r.stdout
    assert f"GC_TUNNEL_ID={TID}" in (tdir / "tunnel.env").read_text().splitlines()
    cfg = (tdir / "config.yml").read_text()
    lines = _config_lines(cfg)
    assert lines[0] == f"tunnel: {TID}"
    assert lines[1] == f"credentials-file: {home}/.cloudflared/{TID}.json"
    assert f"  - hostname: {WIZ_HOST}" in lines
    assert other not in cfg and "elsewhere" not in cfg
    assert not any("route dns" in c for c in log.read_text().splitlines())


def test_wizard_keeps_the_protocol_in_tunnel_env_for_later_runs(tmp_path: Path):
    # 7844/UDP 不通時設的 http2 要存進 tunnel.env：換一個 shell 重跑第 7 步，protocol 不能不見
    r, _, _, tdir = _wizard_to_step_8(tmp_path, GC_TUNNEL_PROTOCOL="http2")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "GC_TUNNEL_PROTOCOL=http2" in (tdir / "tunnel.env").read_text().splitlines()
    assert "protocol: http2" in _config_lines((tdir / "config.yml").read_text())

    r, _, _, tdir = _wizard_to_step_8(tmp_path, again=True)  # 新的 shell：沒有 GC_TUNNEL_PROTOCOL
    assert r.returncode == 1, r.stdout + r.stderr
    assert 'GC_TUNNEL_PROTOCOL="http2"' in r.stdout  # export 那行也帶著
    assert "GC_TUNNEL_PROTOCOL=http2" in (tdir / "tunnel.env").read_text().splitlines()
    assert "protocol: http2" in _config_lines((tdir / "config.yml").read_text())


def test_wizard_step7_does_not_confirm_a_protocol_that_step6_did_not_save(tmp_path: Path):
    # 換了 GC_TUNNEL_PROTOCOL 卻跳過第 6 步：第 7 步照 tunnel.env 產生設定，檢查要擋下來，
    # 不能讓這次的設定有 http2、下次換個 shell 重跑又不見。
    r, _, _, tdir = _wizard_to_step_8(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    r, _, _, tdir = _wizard_to_step_8(
        tmp_path, again=True, stdin="s\ny\nq\n", GC_TUNNEL_PROTOCOL="http2"
    )
    assert r.returncode == 1, r.stdout + r.stderr
    step7 = r.stdout.split("== Step 7/12")[1]
    assert "not confirmed" in step7 and "-> OK" not in step7
    assert "stopped at step 7/12" in r.stdout
    assert "protocol:" not in (tdir / "config.yml").read_text()


def test_wizard_reads_the_saved_protocol_like_render_does(tmp_path: Path):
    # 手改過的 tunnel.env（export、引號、CRLF）：render.sh 讀得懂，wizard 也要讀得懂
    bin_dir, log = _stub_bin(tmp_path)
    tdir = tmp_path / "root" / "tunnel"
    tdir.mkdir(parents=True)
    (tdir / "tunnel.env").write_bytes(b'GC_PUBLIC_HOST=x\r\nexport GC_TUNNEL_PROTOCOL="http2"\r\n')
    r = _run(WIZARD, "--dry-run", env=_wizard_env(tmp_path, bin_dir))
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'GC_TUNNEL_PROTOCOL="http2"' in r.stdout
    assert not log.exists()


@pytest.mark.parametrize("slash", ["", "/"])
def test_wizard_export_line_writes_home_as_a_variable(tmp_path: Path, slash: str):
    # export 那行要能直接貼到第二個終端機，又不能帶出使用者名稱（HOME 尾巴多一個 / 也一樣）
    bin_dir, log = _stub_bin(tmp_path)
    home = tmp_path / "home"
    env = _wizard_env(
        tmp_path,
        bin_dir,
        HOME=f"{home}{slash}",
        GC_DEPLOY_ROOT=str(home / "fitness_coach" / "gc-final"),
    )
    r = _run(WIZARD, "--dry-run", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    line = next(ln for ln in r.stdout.splitlines() if ln.lstrip().startswith("export "))
    assert 'GC_DEPLOY_ROOT="$HOME/fitness_coach/gc-final"' in line
    assert str(home) not in r.stdout
    assert not log.exists()


CURL_RELEASE_STUB = """out=""; url=""
while [ $# -gt 0 ]; do case "$1" in -o) out=$2; shift 2 ;; -*) shift ;; *) url=$1; shift ;; esac; done
case "$url" in
  https://api.github.com/repos/cloudflare/cloudflared/releases/latest) cp "%(fix)s/release.json" "$out" ;;
  https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-linux-arm64.deb)
    cp "%(fix)s/cloudflared.deb" "$out" ;;
  *github.com*) exit 22 ;;
esac"""


def _release_stubs(tmp_path: Path, notes: str) -> tuple[Path, Path, Path]:
    """GitHub 的替身：release.json（tag 2026.12.0，release notes 上的 arm64 SHA-256 相符／不符／缺）
    和一個假的 .deb；dpkg 說自己是 arm64；cloudflared 還沒裝。回傳 (bin_dir, log, TMPDIR)。"""
    fix = tmp_path / "fix"
    fix.mkdir()
    deb = b"not really a deb\n"
    (fix / "cloudflared.deb").write_bytes(deb)
    arm64 = {"match": hashlib.sha256(deb).hexdigest(), "mismatch": "f" * 64}.get(notes)
    lines = ["### SHA256 Checksums:", "```", f"cloudflared-linux-amd64.deb: {'0' * 64}"]
    if arm64:
        lines.append(f"cloudflared-linux-arm64.deb: {arm64}")
    body = "\r\n".join([*lines, "```"])
    (fix / "release.json").write_text(json.dumps({"tag_name": "2026.12.0", "body": body}))
    bin_dir, log = _stub_bin(
        tmp_path,
        fail=("cloudflared",),
        real=("python3",),
        bodies={
            "curl": CURL_RELEASE_STUB % {"fix": fix},
            "dpkg": '[ "$1" = --print-architecture ] && echo arm64; exit 0',
        },
    )
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    return bin_dir, log, tmp


def _printed_run(stdout: str, step: int) -> str:
    """dry-run 印的第 step 步「Run:」那段，去掉縮排：Boss 複製去貼的就是這段。"""
    block = stdout.split(f"== Step {step}/12")[1]
    run = block.split("   Run:\n", 1)[1].split("   Confirm", 1)[0]
    return "\n".join(ln[5:] for ln in run.splitlines())


@pytest.mark.parametrize("how", ["wizard", "pasted"])
@pytest.mark.parametrize("notes", ["match", "mismatch", "missing"])
def test_wizard_installs_cloudflared_only_when_the_release_checksum_matches(
    tmp_path: Path, notes: str, how: str
):
    # 第 2 步：從同一個 release 拿 tag 和 release notes 上的 SHA-256，下載那個 tag 的 .deb，
    # sha256sum -c 過了才 sudo dpkg -i；下載的暫存資料夾不管成敗都刪掉。
    # pasted：把 dry-run 印的指令貼進一般的 shell（沒有 -e）也一樣擋得住，trap 也不會留在那個 shell。
    bin_dir, log, tmp = _release_stubs(tmp_path, notes)
    env = _wizard_env(tmp_path, bin_dir, GC_PUBLIC_HOST=WIZ_HOST, TMPDIR=str(tmp))
    if how == "wizard":
        r = _run(WIZARD, env=env, stdin="y\nq\n")
        assert r.returncode == 1, r.stdout + r.stderr
    else:
        text = _printed_run(_run(WIZARD, "--dry-run", env=env).stdout, 2)
        assert not log.exists()
        r = subprocess.run(
            ["bash"],
            input=text + "\ntrap -p EXIT\necho pasted-end\n",
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert "pasted-end" in r.stdout and "trap --" not in r.stdout, r.stdout + r.stderr
    calls = log.read_text().splitlines()
    sudo = [c for c in calls if c.startswith("sudo")]
    if notes == "match":
        assert len(sudo) == 1 and sudo[0].startswith("sudo dpkg -i "), calls
        assert sudo[0].endswith("/cloudflared-linux-arm64.deb"), sudo
        assert "cloudflared-linux-arm64.deb: OK" in r.stdout
    else:
        assert sudo == [], calls
        if how == "wizard":
            assert "the command failed" in r.stdout.split("== Step 2/12")[1]
        assert ("FAILED" in r.stdout) if notes == "mismatch" else ("no SHA-256" in r.stderr)
    assert list(tmp.iterdir()) == []  # 暫存資料夾刪掉了


def test_wizard_rejects_unknown_option(tmp_path: Path):
    r = _run(WIZARD, "--yes", env=_env(tmp_path))
    assert r.returncode == 2


# ------------------------------------------------------------ probe_limits.sh


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 測試不印存取紀錄
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        if self.path == "/backend":
            code, ctype = 413, "application/json"
            body = json.dumps({"error": {"code": "too_large", "message": "max 95 MB"}})
        elif self.path == "/edge":
            code, ctype = 413, "text/html"
            body = "<html><head><title>413 Request Entity Too Large</title></head>"
            body += "<body><center>cloudflare</center></body></html>"
        elif self.path == "/passes":
            code, ctype = 401, "application/json"
            body = json.dumps({"error": {"code": "unauthorized", "message": "demo code"}})
        elif self.path == "/bad-form":
            code, ctype = 400, "application/json"
            body = json.dumps({"error": {"code": "bad_request", "message": "exercise"}})
        elif self.path == "/accepted":
            code, ctype, body = 202, "application/json", json.dumps({"job_id": "j1"})
        elif self.path == "/tunnel-down":
            code, ctype = 530, "text/html"
            body = "<html><body>Error 1033 Cloudflare Tunnel error</body></html>"
        else:
            code, ctype, body = 500, "text/plain", "oops"
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def upload_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


@pytest.mark.parametrize(
    "path, status, blocked_by",
    [
        ("/backend", "413", "backend"),
        ("/edge", "413", "cloudflare"),
        ("/passes", "401", "none"),
        ("/bad-form", "400", "none"),  # 過了大小上限，被別的規則擋：不算後端擋大小
        ("/accepted", "202", "none"),
        ("/tunnel-down", "530", "unknown"),  # Cloudflare 的錯，但不是大小上限
        ("/other", "500", "unknown"),
    ],
)
def test_probe_names_who_blocked(tmp_path: Path, upload_server, path, status, blocked_by):
    tmpdir = tmp_path / "t"
    tmpdir.mkdir()
    env = _env(tmp_path, TMPDIR=str(tmpdir))
    r = _run(PROBE, "--url", upload_server + path, "--size-mb", "1", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert f"status={status}" in lines
    assert "size_mb=1" in lines
    assert lines[-1] == f"blocked_by={blocked_by}"
    assert list(tmpdir.iterdir()) == []  # 暫存檔清掉了


def test_probe_without_answer_exits_3(tmp_path: Path):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    r = _run(
        PROBE, "--url", f"http://127.0.0.1:{port}/api/jobs", "--size-mb", "1", env=_env(tmp_path)
    )
    assert r.returncode == 3, r.stdout + r.stderr
    assert r.stdout.splitlines()[-1] == "blocked_by=unknown"


def test_probe_needs_a_target(tmp_path: Path):
    r = _run(PROBE, env=_env(tmp_path))
    assert r.returncode == 2
    assert "GC_PUBLIC_HOST" in r.stderr
    r = _run(PROBE, "--size-mb", "0", "--url", "http://127.0.0.1:1/x", env=_env(tmp_path))
    assert r.returncode == 2
