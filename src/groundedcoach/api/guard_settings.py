"""守門的設定（D7a1）：全部從環境變數讀，變數清單與說明見 env.d/D7a1.env。

預設關門：沒設 GC_API_KEYS 又沒設 GC_API_OPEN=1 → GCError（程序拒絕啟動）。
示範碼本身絕不進錯誤訊息、紀錄或 repr；要辨認是哪一組碼只用 key_id（雜湊前 8 碼）。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError

MB = 1_000_000  # 十進位：Cloudflare 的 100 MB 與 C1c 的 Limits 都這樣算（比 MiB 嚴）
DEFAULT_UPLOAD_MAX_BYTES = 95 * MB  # Boss 12/10：單檔 95 MB；和 D7a2 的 GET /api/limits 預設同值
# C1c contracts/src/limits.ts：max_bytes ≤ Cloudflare 的 100,000,000 − 1,000,000（multipart 表頭）
MAX_UPLOAD_BYTES_CAP = 99 * MB
DEFAULT_UPLOADS_PER_MIN = 5  # Boss 12/10
DEFAULT_CALLS_PER_MIN = 600  # 輪詢一秒一次；現場多支手機可能共用同一個對外位址
ACCESS_LOG_NAME = "api_access.jsonl"


def key_id(code: str) -> str:
    """示範碼雜湊（sha256）的前 8 碼：紀錄裡用它分辨是哪一組碼。"""
    return hashlib.sha256(code.encode("utf-8")).hexdigest()[:8]


@dataclass(frozen=True)
class GuardSettings:
    """測試可直接建；正式用 load_guard_settings()。"""

    access_log: Path
    api_keys: tuple[str, ...] = field(default=(), repr=False)
    cors_origins: tuple[str, ...] = ()
    upload_max_bytes: int = DEFAULT_UPLOAD_MAX_BYTES
    uploads_per_min: int = DEFAULT_UPLOADS_PER_MIN
    calls_per_min: int = DEFAULT_CALLS_PER_MIN
    open: bool = False  # GC_API_OPEN=1：不查示範碼、不限流（大小、來源、紀錄照常）

    def __post_init__(self) -> None:
        if not self.api_keys and not self.open:
            raise GCError("refusing to start: GC_API_KEYS is not set and GC_API_OPEN is not 1")
        for i, code in enumerate(self.api_keys, 1):
            if not code or any(c.isspace() or not c.isprintable() for c in code):
                raise GCError(f"GC_API_KEYS: code #{i} is empty or contains spaces")
        for name, value in (
            ("GC_UPLOAD_MAX_BYTES", self.upload_max_bytes),
            ("GC_RATE_UPLOADS_PER_MIN", self.uploads_per_min),
            ("GC_RATE_CALLS_PER_MIN", self.calls_per_min),
        ):
            if value <= 0:
                raise GCError(f"{name} must be a positive integer, got {value}")
        if self.upload_max_bytes > MAX_UPLOAD_BYTES_CAP:
            raise GCError(
                f"GC_UPLOAD_MAX_BYTES must be at most {MAX_UPLOAD_BYTES_CAP} "
                f"(Cloudflare's 100 MB per request minus 1 MB for multipart headers), "
                f"got {self.upload_max_bytes}"
            )
        for origin in self.cors_origins:
            if not origin.startswith(("https://", "http://")) or origin.endswith("/"):
                raise GCError(
                    f"GC_CORS_ORIGINS: {origin!r} is not an origin like https://example.com "
                    "(no wildcard, no trailing slash)"
                )

    @property
    def key_ids(self) -> tuple[str, ...]:
        return tuple(key_id(k) for k in self.api_keys)


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise GCError(f"{name} must be a positive integer, got {raw!r}") from None


def _list(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in (env.get(name) or "").split(",") if part.strip())


def settings_for(app) -> GuardSettings:
    """這個 app 的守門設定（第一次讀環境變數，存在 app.state.guard）。

    runs_dir 與 GC_API_OPEN 跟 D1e 的 ApiSettings（app.state.settings）走，同一份來源。
    """
    s = getattr(app.state, "guard", None)
    if s is None:
        api = getattr(app.state, "settings", None)
        runs_dir = api.runs_dir if api is not None else load_settings().runs_dir
        s = load_guard_settings(runs_dir, open=getattr(api, "open", None))
        app.state.guard = s
    return s


def load_guard_settings(
    runs_dir: Path, *, open: bool | None = None, env: Mapping[str, str] | None = None
) -> GuardSettings:
    """open 沒給就讀 GC_API_OPEN；API 裡由 ApiSettings.open 傳進來（同一個變數，只解析一次）。"""
    env = os.environ if env is None else env
    return GuardSettings(
        access_log=Path(runs_dir) / ACCESS_LOG_NAME,
        api_keys=_list(env, "GC_API_KEYS"),
        cors_origins=_list(env, "GC_CORS_ORIGINS"),
        upload_max_bytes=_int(env, "GC_UPLOAD_MAX_BYTES", DEFAULT_UPLOAD_MAX_BYTES),
        uploads_per_min=_int(env, "GC_RATE_UPLOADS_PER_MIN", DEFAULT_UPLOADS_PER_MIN),
        calls_per_min=_int(env, "GC_RATE_CALLS_PER_MIN", DEFAULT_CALLS_PER_MIN),
        open=env.get("GC_API_OPEN") == "1" if open is None else open,
    )
