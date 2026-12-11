"""從 env.d/*.env 片段合成 .env.example。

用法：
  uv run python scripts/gen_env_example.py          重產 .env.example
  uv run python scripts/gen_env_example.py --check  只比對、不寫檔
片段格式（env.d/README.md）：每個變數一行 `NAME=`，不放值；正上方一行 `# 說明`。
順序：env.d/core.env 先，其他照檔名排序。同一個變數名不能出現在兩個片段。
結束碼：0 一致（或已重產）；1 --check 時 .env.example 跟片段不一致；2 片段格式錯或用法錯。
片段裡寫了值就擋下，錯誤只印「檔案:行號」，不印值（可能是金鑰）。只用標準函式庫。
"""

from __future__ import annotations

import argparse
import difflib
import re
import sys
from pathlib import Path

HEADER = (
    "# 由 scripts/gen_env_example.py 從 env.d/*.env 產生，不要手改；改片段再重產。\n"
    "# 用法：複製成 .env 再填值（.env 不進 git）。片段格式見 env.d/README.md。\n"
)
_VAR = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
_DESC = re.compile(r"^#\s*\S")


class FragmentError(Exception):
    """片段格式錯；訊息只含檔名、行號、變數名，不含值。"""


def fragments(env_dir: Path) -> list[Path]:
    files = sorted(env_dir.glob("*.env"), key=lambda p: (p.name != "core.env", p.name))
    if not files:
        raise FragmentError(f"{env_dir.name}/ 底下沒有 *.env 片段")
    return files


def parse(path: Path) -> tuple[list[str], list[str]]:
    """回 (去掉頭尾空行的內容行, 變數名)；格式不對丟 FragmentError。"""
    label = f"{path.parent.name}/{path.name}"
    lines = [ln.rstrip() for ln in path.read_text(encoding="utf-8").splitlines()]
    names: list[str] = []
    for i, line in enumerate(lines):
        where = f"{label}:{i + 1}"
        if not line or line.startswith("#"):
            continue
        m = _VAR.match(line)
        if not m:
            raise FragmentError(f"{where}: 只能是空行、# 註解或 NAME=（變數名大寫英數與底線）")
        if m.group(2) != "":
            raise FragmentError(f"{where}: {m.group(1)} 只放變數名，不放值（值寫在自己的 .env）")
        if i == 0 or not _DESC.match(lines[i - 1]):
            raise FragmentError(f"{where}: {m.group(1)} 正上方要有一行 # 說明")
        names.append(m.group(1))
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines, names


def collect(env_dir: Path) -> dict[str, str]:
    """全部片段的變數名 → 所在片段；重複就丟 FragmentError。"""
    seen: dict[str, str] = {}
    for path in fragments(env_dir):
        for name in parse(path)[1]:
            if name in seen:
                raise FragmentError(f"{name} 同時出現在 {seen[name]} 和 env.d/{path.name}")
            seen[name] = f"env.d/{path.name}"
    return seen


def render(env_dir: Path) -> str:
    collect(env_dir)  # 先擋格式錯與重複
    parts = [HEADER]
    for path in fragments(env_dir):
        body = parse(path)[0]
        parts.append(f"\n# ── env.d/{path.name} ──\n" + "".join(ln + "\n" for ln in body))
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gen_env_example.py", description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="只比對 .env.example，不寫檔")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                    help="repo 根目錄（測試用；預設是這支腳本所在的 repo）")  # fmt: skip
    args = ap.parse_args(argv)

    env_dir, out = args.root / "env.d", args.root / ".env.example"
    try:
        text = render(env_dir)
    except FragmentError as e:
        print(f"gen_env_example: {e}", file=sys.stderr)
        return 2

    if not args.check:
        out.write_text(text, encoding="utf-8")
        print(f"gen_env_example: 已重產 .env.example（{len(collect(env_dir))} 個變數）")
        return 0

    current = out.read_text(encoding="utf-8") if out.is_file() else ""
    if current == text:
        print("gen_env_example: .env.example 跟 env.d/ 一致")
        return 0
    diff = difflib.unified_diff(
        current.splitlines(keepends=True), text.splitlines(keepends=True),
        ".env.example（現在）", ".env.example（照 env.d/ 重產）",
    )  # fmt: skip
    sys.stdout.writelines(diff)
    print(
        "gen_env_example: .env.example 跟 env.d/ 不一致；跑 uv run python scripts/gen_env_example.py 重產"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
