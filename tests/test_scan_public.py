"""scripts/scan_public.sh：乾淨回 0；有命中回 1 並列 檔案:行號，不印命中的字串。

假資料都用字串拼起來，這支測試檔本身才不會被掃描命中。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from groundedcoach.config import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "scan_public.sh"

PRIVATE_IP = ".".join(["192", "168", "0", "9"])
TAILNET_IP = ".".join(["100", "101", "2", "3"])
ACCOUNT_AT_HOST = "alice" + "@" + "pi5"
FAKE_KEY = "sk-" + "or-v1-" + "a" * 24
NOREPLY = "123+bot" + "@" + "users.noreply.github.com"


def _scan(*args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "GC_SCAN_DENYLIST"}
    env.update(env_extra or {})
    return subprocess.run(
        ["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60
    )


def test_clean_folder_passes(tmp_path: Path):
    (tmp_path / "ok.py").write_text("x = 1\nversion = '1.20.3'\n# 作者：" + NOREPLY + "\n")
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 hit(s)" in r.stdout


def test_hits_list_file_and_line_without_the_secret(tmp_path: Path):
    bad = tmp_path / "bad.txt"
    bad.write_text(
        "nothing here\n"
        f"ssh {ACCOUNT_AT_HOST}\n"
        f"host = {PRIVATE_IP}\n"
        f"relay = {TAILNET_IP}\n"
        f"key = {FAKE_KEY}\n"
        "cd /" + "Users/someone/project\n"
    )
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 1
    for line_no, kind in [
        (2, "account-or-email"),
        (3, "private-ipv4"),
        (4, "tailnet-ipv4"),
        (5, "key-openai-style"),
        (6, "host-abs-path"),
    ]:
        assert f"{bad}:{line_no}: [{kind}]" in r.stdout, r.stdout
    assert f"{bad}:1:" not in r.stdout
    for secret in (ACCOUNT_AT_HOST, PRIVATE_IP, TAILNET_IP, FAKE_KEY):
        assert secret not in r.stdout


def test_github_actions_uses_is_not_an_account(tmp_path: Path):
    """`uses: owner/repo@ref` 是 GitHub Actions 的固定寫法，不是帳號@主機；同檔其他行照掃。"""
    wf = tmp_path / "ci.yml"
    wf.write_text(
        "steps:\n"
        "  - uses: actions/checkout" + "@" + "3d3c42e5aac5ba805825da76410c181273ba90b1 # v7\n"
        "  - uses: 'astral-sh/setup-uv" + "@" + "v10.4.2'\n"
        "  - uses: owner/repo/sub/path" + "@" + "main\n"
        f"  - run: ssh {ACCOUNT_AT_HOST}\n"
        f"  - uses: actions/cache" + "@" + f"v4 # {ACCOUNT_AT_HOST}\n"
    )
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    hits = [ln for ln in r.stdout.splitlines() if "[account-or-email]" in ln]
    assert hits == [f"{wf}:5: [account-or-email]", f"{wf}:6: [account-or-email]"], r.stdout


AT = "@"


def test_name_at_version_is_not_an_account(tmp_path: Path):
    """`名稱@版本號`（npm 套件版本）和 `uses: owner/repo@ref` 都不是帳號@主機。"""
    sha40 = "0123456789abcdef" * 2 + "01234567"
    (tmp_path / "versions.txt").write_text(
        "  - uses: actions/checkout" + AT + "v4\n"
        "  - uses: owner/repo" + AT + sha40 + "\n"
        '"workerd' + AT + '1.20251210.0"\n'
        "pkg" + AT + "^1.2.3\n"  # ^ 本來就進不了帳號規則；留著防退步
        "pkg" + AT + "1.2.3\n"
        "// Runtime types generated with workerd" + AT + "1.20261208.1 2026-12-08\n"
        "npm i @scope/pkg" + AT + "5.0.1 vite" + AT + "7.1.3\n"
        # 提示詞版本：整數 < 2^24 換成 IPv4 是 0.x.x.x，不是位址；下一行是時間寫法
        '"prompt_ref": "coach_' + "report" + AT + '2"\n'
        "mean" + AT + "1.0s, peak" + AT + "0.4s, p95" + AT + "250ms\n"
    )
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 hit(s)" in r.stdout


def test_real_accounts_and_hosts_still_hit(tmp_path: Path):
    """放行版本號之後，帳號@主機、信箱、帳號@位址照樣命中（含跟版本號同一行）。"""
    lines = [
        "ssh alice" + AT + "devbox",
        "scp user" + AT + "host.local:/tmp/x .",
        "mail someone" + AT + "example.com",
        "ssh bob" + AT + ".".join(["10", "0", "0", "5"]),  # 四段且都 ≤255：當位址，不當版本號
        "ssh ops" + AT + "10-0-0-5",  # 數字開頭的主機名，不是版本號
        "ssh u" + AT + "10.5",  # 兩段的 IPv4 簡寫：版本號要三段以上
        "ssh u" + AT + str(10 << 24 | 5),  # 整數寫法的 IPv4
        "ssh u" + AT + "1.2.3-box.lan",  # 版本號不收預發布字尾
        "workerd" + AT + "1.2.3 then ssh alice" + AT + "devbox",
    ]
    f = tmp_path / "accounts.txt"
    f.write_text("\n".join(lines) + "\n")
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 1, r.stdout + r.stderr
    hits = [ln for ln in r.stdout.splitlines() if "[account-or-email]" in ln]
    assert hits == [f"{f}:{i}: [account-or-email]" for i in range(1, len(lines) + 1)], r.stdout
    assert "devbox" not in r.stdout and "example" not in r.stdout


def test_media_files_are_hits(tmp_path: Path):
    (tmp_path / "clip.mov").write_bytes(b"\x00\x01")
    (tmp_path / "pose.task").write_bytes(b"\x00\x01")
    r = _scan("--path", str(tmp_path))
    assert r.returncode == 1
    assert "clip.mov:0: [media-file]" in r.stdout and "pose.task:0: [media-file]" in r.stdout


def test_denylist_only_when_set(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "notes.md").write_text("拍攝代號 codename" + "-x7\n")
    deny = tmp_path / "deny.txt"
    deny.write_text("# 註解\n\ncodename" + "-x7\n")
    assert _scan("--path", str(data)).returncode == 0
    r = _scan("--path", str(data), env_extra={"GC_SCAN_DENYLIST": str(deny)})
    assert r.returncode == 1 and "notes.md:1: [denylist]" in r.stdout


def test_denylisted_account_with_three_part_host_still_hits(tmp_path: Path):
    """三段數字（版本號，也可能是 IPv4 簡寫）會被帳號規則放行；真的帳號名靠 denylist 擋。"""
    name = "acct" + "-x9"
    data = tmp_path / "data"
    data.mkdir()
    f = data / "notes.md"
    f.write_text("ssh " + name + AT + "10.0.5\n" + name + AT + "1.2.3\n")
    deny = tmp_path / "deny.txt"
    deny.write_text(name + "\n")

    assert _scan("--path", str(data)).returncode == 0  # 只靠帳號規則：兩行都放行
    r = _scan("--path", str(data), env_extra={"GC_SCAN_DENYLIST": str(deny)})
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"{f}:1: [denylist]" in r.stdout and f"{f}:2: [denylist]" in r.stdout, r.stdout
    assert name not in r.stdout


def _git_repo(tmp_path: Path):
    """暫存 git repo；回傳 (repo, git)。不讀使用者的 git 設定，作者用 noreply。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_COMMITTER_NAME": "t"}
    env |= {"GIT_AUTHOR_EMAIL": NOREPLY, "GIT_COMMITTER_EMAIL": NOREPLY}

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], env={**os.environ, **env}, check=True,
                       capture_output=True)  # fmt: skip

    git("init", "-q")
    return repo, git


def test_history_finds_what_was_deleted_from_worktree(tmp_path: Path):
    repo, git = _git_repo(tmp_path)
    (repo / "hosts.txt").write_text(f"pi = {PRIVATE_IP}\n")
    git("add", "hosts.txt")
    git("commit", "-q", "-m", "add hosts")
    git("rm", "-q", "hosts.txt")
    git("commit", "-q", "-m", "remove hosts")

    assert _scan("--path", str(repo)).returncode == 0  # 工作樹已經乾淨
    r = _scan("--path", str(repo), "--history")
    assert r.returncode == 1
    assert "git-log:" in r.stdout and "[private-ipv4]" in r.stdout
    assert PRIVATE_IP not in r.stdout


def test_history_finds_non_ascii_media_name(tmp_path: Path):
    """git 預設會把非 ASCII 檔名包引號、轉八進位，副檔名就對不到。"""
    repo, git = _git_repo(tmp_path)
    (repo / "影片.mp4").write_bytes(b"\x00\x01")
    git("add", "影片.mp4")
    git("commit", "-q", "-m", "add clip")
    git("rm", "-q", "影片.mp4")
    git("commit", "-q", "-m", "remove clip")

    assert _scan("--path", str(repo)).returncode == 0
    r = _scan("--path", str(repo), "--history")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "影片.mp4: [media-file]" in r.stdout


def test_usage_errors_exit_2_not_1(tmp_path: Path):
    """1 只代表「有命中」；設定錯了要回 2，CI 才分得出來。"""
    r = _scan("--path", str(tmp_path / "missing"))
    assert r.returncode == 2, r.stdout + r.stderr

    deny = tmp_path / "private-name" / "deny.txt"
    r = _scan("--path", str(tmp_path), env_extra={"GC_SCAN_DENYLIST": str(deny)})
    assert r.returncode == 2, r.stdout + r.stderr
    assert "private-name" not in r.stdout + r.stderr  # 不印 denylist 的路徑
