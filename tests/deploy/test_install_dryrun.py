"""deploy/pi（ROY-658 步驟 1）：install.sh 的 --dry-run 與拒絕條件、push.sh 的打包解開、探針的版本釘選。

全部在暫存的 HOME 底下跑，不連網、不真的裝套件：push.sh 用假的 ssh（在本機 bash -c 執行），
install.sh 用 --dry-run。真的安裝在 aarch64 容器與 Pi 上實跑，證據在票和 PR。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from groundedcoach.config import REPO_ROOT

DEPLOY = REPO_ROOT / "deploy" / "pi"
REFUSE = "refuse: deploy root must be under ~/fitness_coach"
BOT = "noreply" + "@" + "github.com"


def _env(home: Path, **extra: str) -> dict[str, str]:
    mine = ("GC_DEPLOY_", "GC_PI_SSH", "GC_PROBE_", "GC_PUSH_", "GC_SSH", "GC_UV")
    env = {k: v for k, v in os.environ.items() if not k.startswith(mine)}
    env.update({"HOME": str(home), "GC_DEPLOY_PYTHON": sys.executable, **extra})
    return env


def _run(cmd: list[str], env: dict[str, str], cwd: Path | None = None):
    return subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True, timeout=120)


def _files(home: Path) -> list[str]:
    return sorted(str(p.relative_to(home)) for p in home.rglob("*"))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    (h / "pinto_bench").mkdir(parents=True)
    return h


# ---- install.sh --------------------------------------------------------------------------


def test_dry_run_prints_commands_and_creates_nothing(home: Path):
    before = _files(home)
    r = _run(["bash", str(DEPLOY / "install.sh"), "--dry-run"], _env(home))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "install: root=~/fitness_coach/gc-final" in r.stdout
    assert "+ touch ~/fitness_coach/gc-final/.install_marker" in r.stdout
    assert "uv==0.10.3" in r.stdout
    sync = next(line for line in r.stdout.splitlines() if " sync " in line)
    for part in (
        "UV_PROJECT_ENVIRONMENT=~/fitness_coach/gc-final/.venv",
        "UV_PYTHON_DOWNLOADS=never",
        "--locked",
        "--no-dev",
        "--extra live",
    ):
        assert part in sync
    assert r.stdout.rstrip().endswith("install: dry-run only; nothing was created or changed")
    assert _files(home) == before


@pytest.mark.parametrize(
    "root",
    [
        "~/pinto_bench",
        "~/fitness_coach",
        "~/fitness_coach/",
        "~/fitness_coach/../pinto_bench",
        "~/fitness_coach/./x",
        "/tmp/gc-final",
        "fitness_coach/gc-final",
        "~/fitness_coach/a b",
        "~/fitness_coach/a'b",
    ],
)
def test_root_outside_fitness_coach_is_refused(home: Path, root: str):
    r = _run(["bash", str(DEPLOY / "install.sh"), "--dry-run"], _env(home, GC_DEPLOY_ROOT=root))
    assert r.returncode == 2
    assert r.stderr.strip() == REFUSE
    assert r.stdout == ""


def test_home_with_a_trailing_slash_is_fine(tmp_path: Path):
    home = str(tmp_path / "u")  # 目標主機的 $HOME 結尾多一個 /
    r = _run(
        ["bash", "-c", f'. "{DEPLOY}/lib.sh"; gc_resolve_root "" "$1"', "_", home + "/"],
        dict(os.environ),
    )
    assert (r.returncode, r.stdout.strip()) == (0, home + "/fitness_coach/gc-final")


def test_refused_then_default_root_passes(home: Path):
    """驗收 4 的先紅後綠：同一個 HOME，換回預設值就過。"""
    bad = _run(
        ["bash", str(DEPLOY / "install.sh"), "--dry-run"],
        _env(home, GC_DEPLOY_ROOT=str(home / "pinto_bench")),
    )
    good = _run(["bash", str(DEPLOY / "install.sh"), "--dry-run"], _env(home))
    assert (bad.returncode, good.returncode) == (2, 0)


def test_unknown_extra_is_skipped_with_a_warning(home: Path):
    r = _run(
        ["bash", str(DEPLOY / "install.sh"), "--dry-run"],
        _env(home, GC_DEPLOY_EXTRAS="live, no_such_extra"),
    )
    assert r.returncode == 0, r.stderr
    assert "extra 'no_such_extra' is not in pyproject.toml; skipped" in r.stderr
    assert "--extra live" in r.stdout and "no_such_extra" not in r.stdout


def test_empty_extras_installs_none(home: Path):
    r = _run(["bash", str(DEPLOY / "install.sh"), "--dry-run"], _env(home, GC_DEPLOY_EXTRAS=""))
    assert r.returncode == 0, r.stderr
    assert "--extra" not in r.stdout


def test_python_must_match_python_version_file(home: Path, tmp_path: Path):
    fake = tmp_path / "python3.12"
    fake.write_text("#!/bin/sh\necho 3.12.15\n")
    fake.chmod(0o755)
    r = _run(
        ["bash", str(DEPLOY / "install.sh"), "--dry-run"], _env(home, GC_DEPLOY_PYTHON=str(fake))
    )
    assert r.returncode == 1
    assert "need 3.13 (.python-version)" in r.stderr
    assert _files(home) == ["pinto_bench"]


def test_unknown_argument_is_usage_error(home: Path):
    r = _run(["bash", str(DEPLOY / "install.sh"), "--yes"], _env(home))
    assert r.returncode == 2 and "unknown argument --yes" in r.stderr


# ---- push.sh -----------------------------------------------------------------------------


def _git(repo: Path, *args: str, **extra: str) -> str:
    env = {
        **os.environ,
        **extra,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": BOT,
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": BOT,
    }
    out = subprocess.run(
        ["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


@pytest.fixture
def mini_repo(tmp_path: Path) -> Path:
    """只有 deploy/pi、pyproject.toml、.python-version、uv.lock 的小 repo（打包快）。"""
    repo = tmp_path / "repo"
    shutil.copytree(DEPLOY, repo / "deploy" / "pi")
    for name in ("pyproject.toml", ".python-version", "uv.lock"):
        shutil.copy(REPO_ROOT / name, repo / name)
    (repo / "old.txt").write_text("from the first commit\n")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "first")
    return repo


@pytest.fixture
def fake_ssh(tmp_path: Path) -> Path:
    """像 `ssh host cmd`：丟掉主機名，把其餘參數接成一行交給 bash -c。"""
    p = tmp_path / "fake_ssh"
    p.write_text('#!/bin/bash\nshift\nexec bash -c "$*"\n')
    p.chmod(0o755)
    return p


def _push(repo: Path, home: Path, ssh: Path, *args: str, **extra: str):
    settings = {
        "GC_PI_SSH": "secret-host-1234",
        "GC_SSH": str(ssh),
        "GC_PUSH_INSTALL_ARGS": "--dry-run",
        **extra,
    }
    env = _env(home, **settings)
    return _run(["bash", str(repo / "deploy" / "pi" / "push.sh"), *args], env)


def test_push_unpacks_head_then_runs_install(mini_repo: Path, home: Path, fake_ssh: Path):
    r = _push(mini_repo, home, fake_ssh)
    assert r.returncode == 0, r.stdout + r.stderr
    root = home / "fitness_coach" / "gc-final"
    head = _git(mini_repo, "rev-parse", "HEAD")
    assert (root / "app" / ".gc_commit").read_text().strip() == head
    assert (root / "app" / "deploy" / "pi" / "install.sh").is_file()
    assert (root / ".install_marker").is_file()
    assert (
        f"install: root=~/fitness_coach/gc-final app=~/fitness_coach/gc-final/app commit={head}"
        in r.stdout
    )
    assert "install: dry-run only" in r.stdout
    assert not (root / ".venv").exists()
    assert "secret-host-1234" not in r.stdout + r.stderr  # 連線字串不進輸出
    assert sorted(p.name for p in (home / "pinto_bench").iterdir()) == []


def _baks(home: Path) -> list[Path]:
    return sorted((home / "fitness_coach" / "gc-final").glob("app.bak-*"))


def test_every_push_renames_the_old_app_and_deletes_nothing(
    mini_repo: Path, home: Path, fake_ssh: Path
):
    """Pi 上不刪任何檔：每次 push 把舊的 app/ 改名成 app.bak-<時間>，舊副本一個都不少。"""
    first = _git(mini_repo, "rev-parse", "HEAD")
    assert _push(mini_repo, home, fake_ssh).returncode == 0
    _git(mini_repo, "rm", "-q", "old.txt")
    _git(mini_repo, "commit", "-q", "-m", "second")
    for _ in range(2):  # 同一秒內推兩次也不會撞名
        r = _push(mini_repo, home, fake_ssh)
        assert r.returncode == 0, r.stdout + r.stderr
    root = home / "fitness_coach" / "gc-final"
    assert not (root / "app" / "old.txt").exists()  # 新的 app/ 沒有舊 commit 的檔
    assert (root / "app" / ".gc_commit").read_text().strip() == _git(mini_repo, "rev-parse", "HEAD")
    baks = _baks(home)
    assert len(baks) == 2
    assert any((b / "old.txt").exists() for b in baks)
    assert any((b / ".gc_commit").read_text().strip() == first for b in baks)
    assert (
        f"push: kept the old app/ as ~/fitness_coach/gc-final/{baks[-1].name} (commit" in r.stdout
    )


def test_an_app_dir_push_did_not_make_is_renamed_not_deleted(
    mini_repo: Path, home: Path, fake_ssh: Path
):
    """別人手放的 app/（沒有 .gc_commit）：改名保留，內容一字不差。"""
    other = home / "fitness_coach" / "gc-final" / "app"
    other.mkdir(parents=True)
    (other / "results.csv").write_text("someone's data\n")
    r = _push(mini_repo, home, fake_ssh)
    assert r.returncode == 0, r.stdout + r.stderr
    (bak,) = _baks(home)
    assert (bak / "results.csv").read_text() == "someone's data\n"
    assert "(not made by push.sh)" in r.stdout


def test_output_written_into_app_is_kept_and_reported(mini_repo: Path, home: Path, fake_ssh: Path):
    """app/ 裡有 push 之後才寫的檔（例：量測輸出）：跟著舊 app/ 改名保留，並印出有幾個。"""
    assert _push(mini_repo, home, fake_ssh).returncode == 0
    app = home / "fitness_coach" / "gc-final" / "app"
    out = app / "deploy" / "raw.csv"
    out.write_text("measured\n")
    later = (app / ".gc_commit").stat().st_mtime + 5
    os.utime(out, (later, later))
    r = _push(mini_repo, home, fake_ssh)
    assert r.returncode == 0, r.stdout + r.stderr
    (bak,) = _baks(home)
    assert (bak / "deploy" / "raw.csv").read_text() == "measured\n"
    assert ", 1 file(s) written after that push" in r.stdout


def test_push_warns_that_uncommitted_changes_are_not_sent(
    mini_repo: Path, home: Path, fake_ssh: Path
):
    (mini_repo / "pyproject.toml").write_text("# changed, not committed\n")
    r = _push(mini_repo, home, fake_ssh)
    assert r.returncode == 0, r.stderr
    assert "uncommitted changes are not sent" in r.stderr
    app_pyproject = home / "fitness_coach" / "gc-final" / "app" / "pyproject.toml"
    assert app_pyproject.read_text() == (REPO_ROOT / "pyproject.toml").read_text()


def test_push_refuses_root_outside_before_sending_anything(
    mini_repo: Path, home: Path, fake_ssh: Path
):
    r = _push(mini_repo, home, fake_ssh, GC_DEPLOY_ROOT="~/pinto_bench")
    assert r.returncode == 2
    assert REFUSE in r.stderr
    assert _files(home) == ["pinto_bench"]


def test_push_needs_gc_pi_ssh(mini_repo: Path, home: Path):
    r = _run(["bash", str(mini_repo / "deploy" / "pi" / "push.sh")], _env(home))
    assert r.returncode == 2 and "set GC_PI_SSH" in r.stderr


def test_push_local_mode_runs_without_ssh(mini_repo: Path, home: Path):
    env = _env(home, GC_PI_SSH="local", GC_SSH="false", GC_PUSH_INSTALL_ARGS="--dry-run")
    r = _run(["bash", str(mini_repo / "deploy" / "pi" / "push.sh")], env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (home / "fitness_coach" / "gc-final" / "app" / ".gc_commit").is_file()


# ---- probe_deps.sh ------------------------------------------------------------------------


def test_probe_dry_run_prints_pins_and_creates_nothing(home: Path):
    r = _run(["bash", str(DEPLOY / "probe_deps.sh"), "--dry-run"], _env(home))
    assert r.returncode == 0, r.stdout + r.stderr
    pins = [line for line in r.stdout.splitlines() if line.startswith("probe: pin ")]
    for want in ("fastmcp==4.0.3", "mcp==2.2.0", "mediapipe=="):
        assert any(line.startswith(f"probe: pin {want}") for line in pins), want
    for key in ("probe: date ", "probe: commit ", "probe: uname -m ", "probe: python3 --version "):
        assert key in r.stdout
    assert _files(home) == ["pinto_bench"]


def test_probe_refuses_root_outside(home: Path):
    r = _run(
        ["bash", str(DEPLOY / "probe_deps.sh"), "--dry-run"],
        _env(home, GC_DEPLOY_ROOT="~/pinto_bench"),
    )
    assert r.returncode == 2 and REFUSE in r.stderr


def _pins(project: Path, **extra: str) -> subprocess.CompletedProcess:
    return _run(
        ["bash", "-c", f'. "{DEPLOY}/lib.sh"; gc_probe_pins "$1"', "_", str(project)],
        {**os.environ, **extra},
    )


def test_probe_pins_are_uv_export_lines_with_markers():
    """版本跟 uv.lock 走，而且保留環境標記，讓目標主機上的 pip 依自己的 Python 挑。"""
    r = _pins(REPO_ROOT)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert "fastmcp==4.0.3" in lines and "mcp==2.2.0" in lines
    assert any(line.startswith("numpy==") and "; python_full_version" in line for line in lines)
    names = {line.split("==")[0] for line in lines}
    assert names == {
        "fastmcp",
        "mcp",
        "onnxruntime",
        "opencv-python-headless",
        "numpy",
        "aiortc",
        "av",
        "mediapipe",
    }


def test_probe_pins_never_leave_a_locked_package_unpinned(tmp_path: Path):
    fake_uv = tmp_path / "uv"
    fake_uv.write_text(
        "#!/bin/sh\nprintf '%s\\n' fastmcp==4.0.3 mcp==2.2.0 onnxruntime==1.31.1 "
        "opencv-python-headless==5.0.0.93 numpy==2.5.4 aiortc==1.17.2\n"
    )
    fake_uv.chmod(0o755)
    r = _pins(REPO_ROOT, GC_UV=str(fake_uv))
    assert r.returncode == 1
    assert "probe: av is not in uv.lock" in r.stderr


def test_clock_behind_does_not_count_pushed_files_as_written(
    mini_repo: Path, home: Path, fake_ssh: Path
):
    """目標主機時鐘比 commit 時間慢（Pi 沒有 RTC 電池、NTP 還沒對時）：解開的檔不算「之後寫的」。"""
    (mini_repo / "new.txt").write_text("from the future\n")
    _git(mini_repo, "add", "-A")
    future = "2099-01-01T00:00:00+0000"
    _git(
        mini_repo, "commit", "-q", "-m", "future", GIT_COMMITTER_DATE=future, GIT_AUTHOR_DATE=future
    )
    assert _push(mini_repo, home, fake_ssh).returncode == 0
    r = _push(mini_repo, home, fake_ssh)
    assert r.returncode == 0, r.stderr
    assert ", 0 file(s) written after that push" in r.stdout  # 不是 10、20…


def test_failed_install_says_where_the_previous_app_is(mini_repo: Path, home: Path, fake_ssh: Path):
    assert _push(mini_repo, home, fake_ssh).returncode == 0
    r = _push(mini_repo, home, fake_ssh, GC_PUSH_INSTALL_ARGS="--no-such-flag")
    assert r.returncode == 2
    assert "push: FAIL: install on the target (rc=2)" in r.stderr
    (bak,) = _baks(home)
    assert f"the previous app/ is ~/fitness_coach/gc-final/{bak.name}" in r.stderr
    assert f"mv {bak.name} app" in r.stderr
