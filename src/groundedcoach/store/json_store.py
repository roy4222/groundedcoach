"""JSON 檔儲存：一個 key 一個檔，寫檔不壞、兩個程序同時寫不互蓋（不設資料庫，Boss 已定）。

  JsonStore(root)
    read(key, default=None)          讀 <root>/<key>.json；不存在回 default。不加鎖（寫入是整檔換掉，
                                     讀到的不是舊的就是新的，不會讀到一半）
    write(key, obj)                  暫存檔＋改名的原子寫入（加鎖，和 update 不互蓋）
    update(key, fn, default=None)    加檔案鎖：讀 → fn(舊值) → 寫回；fn 丟錯就什麼都不寫
    append_index(key, row, unique_by=None)
                                     索引（JSON 陣列）加一列；給 unique_by 時同值的舊列換成新列

key 只收英數、底線、連字號（不能有斜線或點，拿它當檔名）。鎖用 flock，寫法沿用
lockedfile.append_locked：拿不到就等，逾時報錯不搶。只支援 Linux 與 macOS。
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.store.settings import DEFAULT_LOCK_TIMEOUT

KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def check_key(key: Any) -> str:
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise GCError(f"invalid key {key!r}（只收英數、底線、連字號）")
    return key


def dumps(obj: Any) -> str:
    """存檔用的 JSON 文字；NaN、Infinity 不是合法 JSON，直接擋。"""
    try:
        return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    except (TypeError, ValueError) as e:
        raise GCError(f"無法存成 JSON：{e}") from None


class JsonStore:
    def __init__(self, root: Path | str, *, lock_timeout: float = DEFAULT_LOCK_TIMEOUT):
        self.root = Path(root)
        self.lock_timeout = lock_timeout

    def path(self, key: str) -> Path:
        return self.root / f"{check_key(key)}.json"

    def read(self, key: str, default: Any = None) -> Any:
        path = self.path(key)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return default
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise GCError(f"{path}: JSON 壞掉：{e}") from e

    def write(self, key: str, obj: Any) -> None:
        text = dumps(obj)  # 先序列化：轉不了就不碰檔案
        with self._locked(key):
            self._replace(key, text)

    def update(self, key: str, fn: Callable[[Any], Any], default: Any = None) -> Any:
        """加鎖讀改寫，回寫入的新值。fn 拿到的是剛從檔案讀出的物件，可以直接改。"""
        with self._locked(key):
            new = fn(self.read(key, default))
            self._replace(key, dumps(new))
            return new

    def append_index(self, key: str, row: dict, *, unique_by: str | None = None) -> list[dict]:
        """索引加一列，回整份索引。unique_by：同值的舊列就地換掉（同一組重存不重複、不換位置）。"""

        def add(rows: Any) -> list[dict]:
            if not isinstance(rows, list):
                raise GCError(f"{self.path(key)}: 索引要是 JSON 陣列")
            if unique_by is not None:
                same = [
                    i
                    for i, r in enumerate(rows)
                    if isinstance(r, dict) and r.get(unique_by) == row.get(unique_by)
                ]
                if same:
                    rows[same[0]] = row
                    return [r for i, r in enumerate(rows) if i not in same[1:]]
            rows.append(row)
            return rows

        return self.update(key, add, default=[])

    # ---- 內部 -------------------------------------------------------------------------

    @contextlib.contextmanager
    def _locked(self, key: str) -> Iterator[None]:
        """<root>/.<key>.lock 的獨占鎖；鎖檔留著不刪（刪了會讓等鎖的人鎖到不同的檔）。"""
        lock_path = self.root / f".{check_key(key)}.lock"  # 先驗 key：不合法就不建資料夾
        self.root.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.lock_timeout
        with open(lock_path, "a", encoding="utf-8") as f:
            while True:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        raise GCError(
                            f"lock timeout on {lock_path}（另一個程序持有超過 {self.lock_timeout}s）"
                        ) from None
                    time.sleep(0.01)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def _replace(self, key: str, text: str) -> None:
        """寫到同資料夾的暫存檔、fsync，再用 os.replace 整檔換掉。"""
        path = self.path(key)
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=f".{key}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
            raise
        _fsync_dir(self.root)


def _fsync_dir(path: Path) -> None:
    """改名要落到磁碟才算數（Pi 會被拔電）；有些檔案系統不支援就算了。"""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
