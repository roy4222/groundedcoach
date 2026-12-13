"""到期清理（D7a3，ROY-634）：刪掉 runs 目錄底下過期的上傳影片、正規化影片與關鍵幀。

只認 runs 目錄底下兩個資料夾（名稱照 D1e、D2a3 的約定）：
- `uploads/<job_id>/`：原始上傳檔與正規化後的檔（D1e、D7a2）
- `keyframes/<session_id>/`：關鍵幀小圖（D2a3）
`jobs/`、`reports/`、`sessions/` 與其他任何東西一律不碰。

用法：
  python -m groundedcoach.ingest.retention [--older-than 24h] [--dry-run] [--root <runs 目錄>]
  --older-than：數字加單位 s｜m｜h｜d（例：0s、90m、24h）；沒給就用 GC_RETENTION_HOURS（預設 24）。
  --root：沒給就用 GC_RUNS_DIR；給了也要和 GC_RUNS_DIR 是同一個資料夾，否則什麼都不刪。
stdout 每行一個要刪的項目（相對 runs 目錄；資料夾以 / 結尾），--dry-run 和實跑列同一份清單；
摘要寫 stderr。結束碼：0 成功；1 有檔刪不掉；2 用法錯或守門擋下（一個檔都不刪）。

安全規則：
- 根目錄先解析成絕對路徑；是 / 或家目錄、或和 GC_RUNS_DIR 不是同一個 → 拒絕。
- 只刪一般檔，不跟隨、不刪符號連結；uploads/、keyframes/ 本身是符號連結就整個跳過。
- 只看檔案的修改時間（mtime）；這份清單刪完後變空的子資料夾一起移除，uploads/、keyframes/ 本身留著。
- 實刪前再確認一次：檔還是一般檔、還是過期、上層資料夾還在根目錄底下，不是就跳過。
"""

from __future__ import annotations

import argparse
import math
import os
import re
import stat
import sys
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError

# 路徑名稱以 D1e（uploads/）、D2a3（keyframes/）合併後為準；改名時只改這裡。
TARGET_DIRS: tuple[str, ...] = ("uploads", "keyframes")
DEFAULT_RETENTION_HOURS = 24.0
EXIT_OK, EXIT_PARTIAL, EXIT_REFUSED = 0, 1, 2

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd])\s*$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class RetentionError(GCError, ValueError):
    """期限寫錯、或根目錄不准清理。CLI 印一行原因、結束碼 2，一個檔都不刪。"""


def _to_timedelta(seconds: float, too_big: str) -> timedelta:
    """秒數 → timedelta；超過 timedelta 放得下的範圍（約 270 萬年）→ RetentionError，不讓 traceback 出去。"""
    try:
        return timedelta(seconds=seconds)
    except (OverflowError, ValueError):
        raise RetentionError(too_big) from None


def parse_duration(text: str) -> timedelta:
    """`0s`、`90m`、`24h`、`1.5d` → timedelta。沒有單位、單位不認得或大到放不下 → RetentionError。"""
    m = _DURATION_RE.match(text)
    if not m:
        raise RetentionError(f"期限要是數字加單位 s｜m｜h｜d（例：24h），收到 {text!r}")
    return _to_timedelta(float(m.group(1)) * _UNIT_SECONDS[m.group(2)], f"期限太大，收到 {text!r}")


def load_retention_hours(env: Mapping[str, str] | None = None) -> float:
    """讀 GC_RETENTION_HOURS（小時，可帶小數，預設 24）；不是大於 0 的有限數字就丟 RetentionError。"""
    env = os.environ if env is None else env
    raw = env.get("GC_RETENTION_HOURS") or str(DEFAULT_RETENTION_HOURS)
    try:
        hours = float(raw)
    except ValueError:
        raise RetentionError(f"GC_RETENTION_HOURS 要是小時數，收到 {raw!r}") from None
    if not (math.isfinite(hours) and hours > 0):
        raise RetentionError(f"GC_RETENTION_HOURS 要是大於 0 的有限小時數，收到 {raw!r}")
    return hours


def default_older_than(env: Mapping[str, str] | None = None) -> timedelta:
    hours = load_retention_hours(env)
    return _to_timedelta(hours * 3600, f"GC_RETENTION_HOURS 太大，收到 {hours:g}")


def check_root(root: Path | str | None, runs_dir: Path | str | None = None) -> Path:
    """解析成絕對路徑，確認就是 runs 目錄（GC_RUNS_DIR）才回傳；否則丟 RetentionError。

    root 沒給＝runs 目錄。/ 與家目錄一律拒絕，就算 GC_RUNS_DIR 被設成它們也一樣。
    """
    runs = Path(runs_dir if runs_dir is not None else load_settings().runs_dir)
    runs = runs.expanduser().resolve()
    target = Path(root).expanduser().resolve() if root is not None else runs
    for path, label in ((target, "--root"), (runs, "GC_RUNS_DIR")):
        if path == Path(path.anchor) or path == Path.home().resolve():
            raise RetentionError(f"{label} 是 {path}：不准清理根目錄或家目錄，一個檔都不刪")
    if target != runs:
        raise RetentionError(f"--root {target} 不是 runs 目錄（GC_RUNS_DIR={runs}），一個檔都不刪")
    if not target.is_dir():
        raise RetentionError(f"runs 目錄 {target} 不存在或不是資料夾")
    return target


@dataclass
class Plan:
    """要刪的東西。files、dirs 都是絕對路徑；dirs 由深到淺，刪完 files 後再移除。"""

    root: Path
    cutoff: float  # mtime 小於等於這個時間（epoch 秒）就算過期
    files: list[Path] = field(default_factory=list)
    dirs: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # 碰到但不動的（符號連結等），一行一個原因

    def lines(self) -> list[str]:
        """印給人看的清單：相對 root，資料夾以 / 結尾。dry-run 和實跑印的都是這份。"""
        rel = [p.relative_to(self.root).as_posix() for p in self.files]
        rel += [p.relative_to(self.root).as_posix() + "/" for p in self.dirs]
        return rel


@dataclass
class Result:
    plan: Plan
    dry_run: bool
    deleted: list[Path] = field(default_factory=list)
    removed_dirs: list[Path] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)  # 實刪前再確認時改變主意的，一行一個原因
    failed: list[str] = field(default_factory=list)  # 刪不掉的，一行一個原因


def _is_old_regular(st: os.stat_result, cutoff: float) -> bool:
    return stat.S_ISREG(st.st_mode) and st.st_mtime <= cutoff


def _entries(directory: Path) -> list[os.DirEntry[str]]:
    with os.scandir(directory) as it:
        return sorted(it, key=lambda e: e.name)


def _plan_tree(
    top: Path, cutoff: float, plan: Plan, protected: Collection[str] = frozenset()
) -> bool:
    """把 top 底下過期的一般檔收進 plan；回傳 top 刪完後會不會變空。不跟隨符號連結。

    protected 是 top 這一層要整個略過的子項目名稱。
    """
    try:
        entries = _entries(top)
    except OSError as exc:  # 讀不到（權限）或剛被別的清理刪掉：不動它
        plan.skipped.append(
            f"{top.relative_to(plan.root).as_posix()}/：讀不到（{exc.strerror}），不動"
        )
        return False
    will_be_empty = True
    for entry in entries:
        path = Path(entry.path)
        if entry.name in protected:
            will_be_empty = False
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:  # 列目錄後被刪了
            continue
        if stat.S_ISLNK(st.st_mode):
            plan.skipped.append(f"{path.relative_to(plan.root).as_posix()}：符號連結，不動")
            will_be_empty = False
        elif stat.S_ISDIR(st.st_mode):
            if _plan_tree(path, cutoff, plan):
                plan.dirs.append(path)
            else:
                will_be_empty = False
        elif _is_old_regular(st, cutoff):
            plan.files.append(path)
        else:
            will_be_empty = False  # 還沒過期的檔，或不是一般檔（socket 之類）
    return will_be_empty


def plan_sweep(
    root: Path,
    older_than: timedelta,
    *,
    now: float | None = None,
    keep: Mapping[str, Collection[str]] | None = None,
) -> Plan:
    """列出 root（已過 check_root）底下要刪的檔，不刪任何東西。

    keep：{"uploads": {job_id}, "keyframes": {session_id}}，這些子資料夾整個不看（站用來保住
    這份工作自己的檔）。uploads/、keyframes/ 本身不會被列進 dirs。
    """
    if older_than < timedelta(0):
        raise RetentionError("期限不能是負的")
    now = time.time() if now is None else now
    plan = Plan(root=root, cutoff=now - older_than.total_seconds())
    keep = keep or {}
    for name in TARGET_DIRS:
        top = root / name
        if not os.path.lexists(top):
            continue
        if top.is_symlink() or not top.is_dir():
            plan.skipped.append(f"{name}/：不是一般資料夾（可能是符號連結），整個跳過")
            continue
        _plan_tree(top, plan.cutoff, plan, protected={k for k in keep.get(name, ()) if k})
    return plan


def _still_inside(path: Path, root: Path) -> bool:
    """path 的上層資料夾解析後還在 root/uploads 或 root/keyframes 底下（沒被換成符號連結）。"""
    parent = path.parent.resolve()
    return any(parent.is_relative_to(root / n) for n in TARGET_DIRS)


def execute(plan: Plan, *, dry_run: bool = False) -> Result:
    """照 plan 刪；dry_run 時什麼都不動。實刪前每個檔再確認一次，不對就跳過並記在 kept。"""
    result = Result(plan=plan, dry_run=dry_run)
    if dry_run:
        return result
    for path in plan.files:
        rel = path.relative_to(plan.root).as_posix()
        try:
            if not _still_inside(path, plan.root):
                result.kept.append(f"{rel}：上層資料夾已不在 runs 目錄底下，不動")
                continue
            if not _is_old_regular(path.lstat(), plan.cutoff):
                result.kept.append(f"{rel}：列清單後被改過或換成別的東西，不動")
                continue
            path.unlink()
            result.deleted.append(path)
        except FileNotFoundError:
            result.kept.append(f"{rel}：已經不在了")
        except OSError as exc:
            result.failed.append(f"{rel}：{type(exc).__name__}: {exc.strerror or exc}")
    for path in plan.dirs:
        try:
            path.rmdir()  # 不是空的（列清單後有人放了新檔）就失敗，留著
            result.removed_dirs.append(path)
        except FileNotFoundError:
            pass
        except OSError:
            result.kept.append(f"{path.relative_to(plan.root).as_posix()}/：不是空的，留著")
    return result


def sweep(
    root: Path | str | None,
    older_than: timedelta,
    *,
    dry_run: bool = False,
    runs_dir: Path | str | None = None,
    now: float | None = None,
    keep: Mapping[str, Collection[str]] | None = None,
) -> Result:
    """check_root → plan_sweep → execute。根目錄不准清理就丟 RetentionError，什麼都不動。"""
    checked = check_root(root, runs_dir)
    return execute(plan_sweep(checked, older_than, now=now, keep=keep), dry_run=dry_run)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m groundedcoach.ingest.retention",
        description="刪掉 runs 目錄底下過期的上傳影片、正規化影片與關鍵幀；報告、session、工作狀態不刪。",
    )
    p.add_argument(
        "--older-than",
        metavar="時間",
        help="多久以前的檔算過期，例：0s、90m、24h、1d；沒給就用 GC_RETENTION_HOURS（預設 24h）",
    )
    p.add_argument("--dry-run", action="store_true", help="只列要刪的檔，不刪")
    p.add_argument("--root", metavar="runs 目錄", help="要清的 runs 目錄；必須就是 GC_RUNS_DIR")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)  # 用法錯：argparse 自己結束，碼 2
    try:
        older_than = (
            parse_duration(args.older_than) if args.older_than is not None else default_older_than()
        )
        result = sweep(args.root, older_than, dry_run=args.dry_run)
    except RetentionError as exc:
        print(f"retention: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    plan = result.plan
    for line in plan.lines():
        print(line)
    for line in plan.skipped + result.kept + result.failed:
        print(f"retention: {line}", file=sys.stderr)
    age = f"{older_than.total_seconds():g}s"
    if result.dry_run:
        summary = f"dry-run：{len(plan.files)} 個檔、{len(plan.dirs)} 個資料夾會被刪（早於 {age}）"
    else:
        summary = (
            f"刪了 {len(result.deleted)} 個檔、{len(result.removed_dirs)} 個資料夾（早於 {age}）"
            + (f"；{len(result.failed)} 個刪不掉" if result.failed else "")
        )
    print(f"retention: {summary}", file=sys.stderr)
    return EXIT_PARTIAL if result.failed else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
