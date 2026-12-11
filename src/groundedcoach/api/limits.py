"""上傳限制的唯一來源（合約 C1c 的 Limits：contracts/src/limits.ts、contracts/api.md §2）。

    from groundedcoach.api.limits import load_limits

    limits = load_limits()        # 每次呼叫都重讀環境變數；值不合合約丟 GCError（訊息帶變數名）
    limits.max_bytes              # 超過回 413 too_large
    limits.max_duration_sec       # 超過回 422 video_too_long
    limits.accepted_types         # 收哪些 MIME 類型（video/*）
    limits.to_json()              # GET /api/limits 的回應本體

GET /api/limits（api/routes/limits.py）回這裡的值。後端擋上傳的地方一律讀 load_limits()，
不要另外寫死一份，前端拿到的數字才會和後端真的擋的一樣。

現況：後端還沒有任何地方擋上傳（POST /api/jobs 不查大小、秒數、類型）。要擋的是 C 區塊 D7a1 的守門
模組 groundedcoach.api.security（deploy/tunnel/probe_limits.sh 也認 GC_UPLOAD_MAX_BYTES）；它做好之前，
改這些值只改 /api/limits 告訴前端的數字。

變數見 env.d/ROY-667.env；沒設就用預設值，預設值和合約的 mock（contracts/fixtures/limits/default.json）
同一組，所以前端讀不到 /api/limits 時用的備用值（DEFAULT_LIMITS）也一樣。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from groundedcoach.errors import GCError

# contracts/src/limits.ts：Cloudflare 單一請求上限 100 MB，再留 1 MB 給 multipart 表頭
CLOUDFLARE_MAX_BYTES = 100_000_000
MULTIPART_MARGIN_BYTES = 1_000_000
MAX_BYTES_CAP = CLOUDFLARE_MAX_BYTES - MULTIPART_MARGIN_BYTES
MAX_DURATION_CAP_SEC = 600

DEFAULT_MAX_BYTES = 95_000_000
DEFAULT_MAX_DURATION_SEC = 60
DEFAULT_ACCEPTED_TYPES = ("video/mp4", "video/quicktime", "video/webm")

ENV_MAX_BYTES = "GC_UPLOAD_MAX_BYTES"
ENV_MAX_DURATION_SEC = "GC_UPLOAD_MAX_DURATION_SEC"
ENV_ACCEPTED_TYPES = "GC_UPLOAD_ACCEPTED_TYPES"

MIME_RE = re.compile(r"video/[a-z0-9.+-]+")  # 合約的 ^video\/[a-z0-9.+-]+$，用 fullmatch
_MAX_DIGITS = 12  # 比上限多幾位就夠擋；太長的字串 int() 會丟 ValueError


def _check_int(name: str, value: object, cap: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= cap:
        raise GCError(f"{name} must be an integer from 1 to {cap}, got {value!r}")
    return value


def _check_types(name: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, tuple) or not value:
        raise GCError(f"{name} must list at least one video/* MIME type")
    for t in value:
        if not isinstance(t, str) or not MIME_RE.fullmatch(t):
            raise GCError(f"{name}: {t!r} is not a video/* MIME type")
    return value


@dataclass(frozen=True)
class Limits:
    max_bytes: int = DEFAULT_MAX_BYTES
    max_duration_sec: int = DEFAULT_MAX_DURATION_SEC
    accepted_types: tuple[str, ...] = DEFAULT_ACCEPTED_TYPES

    def __post_init__(self) -> None:
        _check_int("max_bytes", self.max_bytes, MAX_BYTES_CAP)
        _check_int("max_duration_sec", self.max_duration_sec, MAX_DURATION_CAP_SEC)
        _check_types("accepted_types", self.accepted_types)

    def to_json(self) -> dict:
        return {
            "max_bytes": self.max_bytes,
            "max_duration_sec": self.max_duration_sec,
            "accepted_types": list(self.accepted_types),
        }


def _env_int(name: str, default: int, cap: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    # 只收 ASCII 數字：int() 還會吃 +、底線（1_0）和全形數字
    if not (raw.isascii() and raw.isdigit()) or len(raw) > _MAX_DIGITS:
        raise GCError(f"{name} must be a whole number from 1 to {cap}, got {raw!r}")
    return _check_int(name, int(raw), cap)


def _env_types(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    return _check_types(name, tuple(t.strip() for t in raw.split(",") if t.strip()))


def load_limits() -> Limits:
    """讀 GC_UPLOAD_MAX_BYTES、GC_UPLOAD_MAX_DURATION_SEC、GC_UPLOAD_ACCEPTED_TYPES；沒設用預設。"""
    return Limits(
        max_bytes=_env_int(ENV_MAX_BYTES, DEFAULT_MAX_BYTES, MAX_BYTES_CAP),
        max_duration_sec=_env_int(
            ENV_MAX_DURATION_SEC, DEFAULT_MAX_DURATION_SEC, MAX_DURATION_CAP_SEC
        ),
        accepted_types=_env_types(ENV_ACCEPTED_TYPES, DEFAULT_ACCEPTED_TYPES),
    )
