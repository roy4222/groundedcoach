"""公開前掃描：內網位址、帳號@主機、電子信箱、主機絕對路徑、金鑰開頭、影片與模型檔。

用法見 scripts/scan_public.sh。只用標準函式庫，沒裝 venv 也能跑。
命中只印「位置: [類別]」，不印命中的字串本身（輸出可能被貼到 PR 或 CI log）。
這支檔案不能含任何真實帳號、位址、網域；真實字串清單放 repo 外，用 GC_SCAN_DENYLIST 指過去。
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NoReturn

_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
_NB = r"(?<![0-9.])"  # 前面不是數字或點：避免把版本號的一段當成位址
_NA = r"(?![0-9]|\.[0-9])"  # 後面不接數字或「.數字」

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "private-ipv4",
        re.compile(
            _NB
            + r"(?:10\.(?:"
            + _OCTET
            + r"\.){2}"
            + _OCTET
            + r"|172\.(?:1[6-9]|2[0-9]|3[01])\."
            + _OCTET
            + r"\."
            + _OCTET
            + r"|192\.168\."
            + _OCTET
            + r"\."
            + _OCTET
            + r")"
            + _NA
        ),
    ),
    (
        "tailnet-ipv4",  # CGNAT 100.64/10（tailnet 用這段）
        re.compile(
            _NB + r"100\.(?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\." + _OCTET + r"\." + _OCTET + _NA
        ),
    ),
    ("tailnet-ipv6", re.compile(r"(?i)fd7a:115c:a1e0[:]")),  # [:] 讓這行本身不命中
    ("tailnet-domain", re.compile(r"(?i)[a-z0-9-]+\.ts\.net\b")),
    # 帳號@主機 與 電子信箱 一起抓；noreply 位址另外放行（_ALLOWED_ADDR）
    (
        "account-or-email",
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
        ),
    ),
    ("host-abs-path", re.compile(r"(?<![A-Za-z0-9_.])/(?:Users|home|Volumes)/[A-Za-z0-9._-]+")),
    ("key-private-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("key-openai-style", re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{16,}")),
    (
        "key-github",
        re.compile(r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
    ),
    ("key-aws", re.compile(r"(?<![A-Za-z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])")),
    ("key-google", re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_-]{35}")),
    ("key-slack", re.compile(r"(?<![A-Za-z0-9])xox[abposr]-[A-Za-z0-9-]{10,}")),
    ("key-linear", re.compile(r"(?<![A-Za-z0-9])lin_(?:api|oauth)_[A-Za-z0-9]{20,}")),
    ("key-huggingface", re.compile(r"(?<![A-Za-z0-9])hf_[A-Za-z0-9]{30,}")),
    ("key-tailscale", re.compile(r"(?<![A-Za-z0-9])tskey-[A-Za-z0-9-]{10,}")),
]

# 信箱白名單只放 noreply 位址
_ALLOWED_ADDR = re.compile(
    r"^(?:(?:[0-9]+\+)?[A-Za-z0-9-]+@users\.noreply\.github\.com|noreply@(?:github|anthropic)\.com)$",
    re.IGNORECASE,
)

MEDIA_EXT = re.compile(
    r"(?i)\.(?:mp4|mov|m4v|avi|mkv|webm|onnx|task|tflite|pt|pth|ckpt|safetensors)$"
)
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}


def _usage_error(msg: str) -> NoReturn:
    """設定或用法錯了：印到 stderr、回 2（1 只代表有命中）。"""
    print(f"scan_public: {msg}", file=sys.stderr)
    sys.exit(2)


HIST_MARK = "\x1eGCSCAN "  # git 端用 %x1e 產生；argv 不能帶 NUL
HIST_FMT = "%x1eGCSCAN "


def load_denylist() -> list[tuple[str, re.Pattern[str]]]:
    raw = os.environ.get("GC_SCAN_DENYLIST")
    if not raw:
        return []
    path = Path(raw).expanduser()
    if not path.is_file():
        _usage_error("GC_SCAN_DENYLIST 指到的檔不存在")  # 不印路徑：可能含帳號名
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            pat = re.compile(r"(?<![A-Za-z0-9])" + re.escape(s) + r"(?![A-Za-z0-9])", re.I)
            out.append(("denylist", pat))
    return out


# GitHub Actions 的 `uses: owner/repo[/path]@ref` 不是帳號@主機：只把那個 @ 換成空白，
# owner、repo、ref 和同一行其他部分照掃。
_GH_USES = re.compile(r"""(\buses:\s*["']?[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@""")

# `名稱@版本號`（npm 的 workerd@1.20251210.0）也不是帳號@主機。
# 版本號＝三段以上的數字用點連起來（X.Y.Z）；不收 -beta 這類字尾。
# 一、兩段的數字可能是 IPv4 簡寫或整數寫法，照擋。三段的 IPv4 簡寫（a.b.c）跟
# npm@10.9.2 這種版本號分不開，放行；真實帳號名靠 GC_SCAN_DENYLIST 擋。
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){2,}")


_DURATION = re.compile(r"[0-9]+(?:\.[0-9]+)?m?s")


def _is_version(host: str) -> bool:
    """@ 後面不是主機：版本號、時間（1.0s、250ms），或小於 2^24 的整數。

    - 版本號：四段且每段都 ≤255 的長得跟 IPv4 一樣，當位址照擋（寧可多擋）。
    - 整數：小於 2^24 的整數換成 IPv4 是 0.x.x.x，不是可用的位址；
      `coach_report@2` 這種提示詞版本放行。更大的整數照擋。
    """
    if _DURATION.fullmatch(host) or (host.isdigit() and int(host) < 1 << 24):
        return True
    if not _VERSION.fullmatch(host):
        return False
    parts = host.split(".")
    return not (len(parts) == 4 and all(int(p) <= 255 for p in parts))


def scan_line(text: str, patterns: list[tuple[str, re.Pattern[str]]]) -> list[str]:
    text = _GH_USES.sub(r"\1 ", text)
    hits = []
    for name, pat in patterns:
        for m in pat.finditer(text):
            if name == "account-or-email" and (
                _ALLOWED_ADDR.match(m.group(0)) or _is_version(m.group(0).split("@", 1)[1])
            ):
                continue
            hits.append(name)
            break
    return hits


def scan_lines(
    label: str, lines: Iterable[str], patterns: list[tuple[str, re.Pattern[str]]]
) -> Iterator[str]:
    for no, line in enumerate(lines, 1):
        for name in scan_line(line, patterns):
            yield f"{label}:{no}: [{name}]"


def _is_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def scan_file(path: Path, label: str, patterns) -> Iterator[str]:
    if MEDIA_EXT.search(path.name):
        yield f"{label}:0: [media-file]"
        return
    try:
        data = path.read_bytes()
    except OSError as e:
        yield f"{label}:0: [unreadable: {e.strerror}]"
        return
    if _is_binary(data):
        return
    yield from scan_lines(label, data.decode("utf-8", errors="replace").split("\n"), patterns)


def files_in_dir(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for f in sorted(filenames):
            yield Path(dirpath) / f


def _git(root: Path, *args: str) -> str:
    # core.quotepath=off：非 ASCII 檔名照原樣輸出，不包引號、不轉八進位
    r = subprocess.run(["git", "-C", str(root), "-c", "core.quotepath=off", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")  # fmt: skip
    if r.returncode != 0:
        _usage_error(f"git {args[0]} 失敗：{r.stderr.strip()}")
    return r.stdout


def scan_worktree(root: Path, patterns) -> Iterator[str]:
    listed = _git(root, "ls-files", "-z", "-co", "--exclude-standard").split("\0")
    for rel in sorted(p for p in listed if p):
        path = root / rel
        if path.is_file() and not path.is_symlink():
            yield from scan_file(path, rel, patterns)


def scan_history(root: Path, patterns) -> Iterator[str]:
    """`git log -p --all --format=%B` 的每一行；另查歷史上出現過的影片與模型檔名。"""
    log = _git(root, "log", "-p", "--all", f"--format={HIST_FMT}%h%n%B")
    commit, no = "?", 0
    for line in log.split("\n"):  # 不用 splitlines：它也會在 \x1e 斷行
        if line.startswith(HIST_MARK):
            commit, no = line[len(HIST_MARK) :], 0
            continue
        no += 1
        for name in scan_line(line, patterns):
            yield f"git-log:{commit}:{no}: [{name}]"
    names = _git(root, "log", "--all", "--name-only", f"--format={HIST_FMT}%h")
    commit = "?"
    for line in names.split("\n"):
        if line.startswith(HIST_MARK):
            commit = line[len(HIST_MARK) :]
        elif line and MEDIA_EXT.search(line):
            yield f"git-log:{commit}:{line}: [media-file]"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="scan_public.sh", description=__doc__.splitlines()[0])
    ap.add_argument("--path", help="掃這個資料夾裡的所有檔（不看 git）；不給就掃 repo 工作樹")
    ap.add_argument("--history", action="store_true", help="另掃整段 git 歷史（git log -p --all）")
    args = ap.parse_args(argv)

    patterns = PATTERNS + load_denylist()
    hits: list[str] = []
    if args.path:
        root = Path(args.path)
        if not root.is_dir():
            ap.error(f"--path 不是資料夾：{root}")  # argparse 回 2
        for p in files_in_dir(root):
            hits += scan_file(p, str(p), patterns)
        scope = f"path {root}"
    else:
        root = Path(__file__).resolve().parent.parent  # 這個 repo，不看目前所在資料夾
        hits += scan_worktree(root, patterns)
        scope = "worktree"
    if args.history:
        hits += scan_history(root, patterns)
        scope += " + git history"

    for h in hits:
        print(h)
    deny = " + denylist" if os.environ.get("GC_SCAN_DENYLIST") else ""
    print(f"scan_public: {len(hits)} hit(s) in {scope}{deny}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
