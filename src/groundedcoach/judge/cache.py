"""決策模型的原始回應快取：<GC_JUDGE_CACHE_DIR>/<請求指紋>/<UTC 時間>_<序號>.json，一次呼叫一個檔。

- 指紋＝請求內容（模型、供應商設定、文字、題目）加每張圖的 sha256；圖片本身和金鑰都不進檔。
- 模式：on＝先找快取（有 200 的舊回應就不打 API），每次呼叫都存；refresh＝一定打，照樣存；off＝不讀不存。
- 同一個指紋打很多次（例：鎖供應商後連問 3 次）每次各存一個檔，X1b 可以回頭看供應商和數字有沒有跳。
- 只重用「HTTP 200 而且有 answers」的紀錄；錯誤回應照樣存（查原因用），但不會被當答案重播。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError

MODES = ("on", "refresh", "off")


def fingerprint_key(fingerprint: dict[str, Any]) -> str:
    canonical = json.dumps(fingerprint, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class ResponseCache:
    root: Path
    mode: str = "on"

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise GCError(f"快取模式只能是 {'｜'.join(MODES)}，收到 {self.mode!r}")

    def lookup(self, key: str) -> tuple[dict[str, Any], Path] | None:
        """最新一筆 HTTP 200 而且有 answers 的紀錄；mode 不是 on 時一律 None。"""
        if self.mode != "on":
            return None
        folder = self.root / key
        if not folder.is_dir():
            return None
        for f in sorted(folder.glob("*.json"), reverse=True):
            try:
                entry = json.loads(f.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(entry, dict) or entry.get("status") != 200:
                continue
            response = entry.get("response")
            if isinstance(response, dict) and isinstance(response.get("answers"), dict):
                return entry, f
        return None

    def save(self, key: str, entry: dict[str, Any], *, secret: str | None = None) -> Path | None:
        """存一筆；off 時不存。內容有影像資料或金鑰就拒寫（GCError），不默默存進去。"""
        if self.mode == "off":
            return None
        text = json.dumps(entry, ensure_ascii=False, indent=1)
        if "data:image" in text:
            raise GCError("judge cache: 拒寫含影像資料（data:image）的紀錄")
        if secret and secret in text:
            raise GCError("judge cache: 拒寫含金鑰的紀錄")
        folder = self.root / key
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        for n in range(100):
            path = folder / f"{stamp}_{n:02d}.json"  # 檔名排序＝時間順序（lookup 靠它找最新）
            try:
                with open(path, "x", encoding="utf-8") as f:
                    f.write(text + "\n")
                return path
            except FileExistsError:
                continue
        raise GCError(f"judge cache: {folder.name} 同一時間的檔太多")
