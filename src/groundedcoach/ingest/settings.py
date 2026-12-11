"""上傳檢查與轉檔（D7a2）的設定：從環境變數（或 .env）讀，每次呼叫都重讀，測試用 monkeypatch 換值。

變數與預設值的說明在 env.d/D7a2.env。`GC_UPLOAD_MAX_BYTES` 定義在 D7a1（大小上限由它擋 413），
這裡只在 GET /api/limits 讀（load_limits），兩邊同一個變數、同一個預設值；05_ingest 站不讀它，
所以它的值不合法只會讓 /api/limits 回 500，不會讓每份工作都失敗。
值不合法就丟 IngestSettingsError，不默默用預設。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

import groundedcoach.config  # noqa: F401 — 載入 .env（config.py 載入時做）
from groundedcoach.errors import GCError

DEFAULT_MAX_SEC = 60.0  # Boss 12/10：一支影片 60 秒以內
DEFAULT_MAX_SIDE = 720
DEFAULT_TIMEOUT_SEC = 300.0  # 比流程總管每站的預設上限（600 秒）短，逾時由這一站自己回 timeout
DEFAULT_MAX_BYTES = 95_000_000  # Boss 12/10：單檔 95 MB（十進位，C1c 的 Limits 上限是 99,000,000）
# C1c contracts/src/limits.ts：max_bytes ≤ 100,000,000 − 1,000,000（multipart 表頭）、max_duration_sec 1–600
MAX_BYTES_CAP = 99_000_000
MAX_SEC_CAP = 600.0
# 前端選檔與 GET /api/limits 用；後端不看 MIME，一律用 ffprobe 判斷是不是影片
ACCEPTED_TYPES: tuple[str, ...] = ("video/mp4", "video/quicktime", "video/webm")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


class IngestSettingsError(GCError, ValueError):
    """GC_UPLOAD_*／GC_INGEST_* 的值不合法。"""


@dataclass(frozen=True)
class IngestSettings:
    max_duration_sec: float = DEFAULT_MAX_SEC
    max_side: int = DEFAULT_MAX_SIDE
    timeout_sec: float = DEFAULT_TIMEOUT_SEC
    keep_original: bool = False


def _number(env: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise IngestSettingsError(f"{name} 要是秒數，收到 {raw!r}") from None
    if not (math.isfinite(value) and lo <= value <= hi):
        raise IngestSettingsError(f"{name} 要在 {lo:g} 到 {hi:g} 之間，收到 {raw!r}")
    return value


def _int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise IngestSettingsError(f"{name} 要是整數，收到 {raw!r}") from None
    if not lo <= value <= hi:
        raise IngestSettingsError(f"{name} 要在 {lo} 到 {hi} 之間，收到 {raw!r}")
    return value


def _bool(env: Mapping[str, str], name: str) -> bool:
    raw = (env.get(name) or "").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    raise IngestSettingsError(f"{name} 只能是 1 或 0，收到 {raw!r}")


def _max_sec(env: Mapping[str, str]) -> float:
    return _number(env, "GC_UPLOAD_MAX_SEC", DEFAULT_MAX_SEC, 1, MAX_SEC_CAP)


def load_ingest_settings(env: Mapping[str, str] | None = None) -> IngestSettings:
    """05_ingest 站用：GC_UPLOAD_MAX_SEC、GC_INGEST_MAX_SIDE、GC_INGEST_TIMEOUT_SEC、
    GC_INGEST_KEEP_ORIGINAL。"""
    env = os.environ if env is None else env
    return IngestSettings(
        max_duration_sec=_max_sec(env),
        max_side=_int(env, "GC_INGEST_MAX_SIDE", DEFAULT_MAX_SIDE, 64, 4096),
        timeout_sec=_number(env, "GC_INGEST_TIMEOUT_SEC", DEFAULT_TIMEOUT_SEC, 1, 86_400),
        keep_original=_bool(env, "GC_INGEST_KEEP_ORIGINAL"),
    )


def load_limits(env: Mapping[str, str] | None = None) -> dict:
    """GET /api/limits 的回應（C1c 的 Limits）：max_bytes（D7a1 的 GC_UPLOAD_MAX_BYTES）、
    max_duration_sec（GC_UPLOAD_MAX_SEC）、accepted_types。"""
    env = os.environ if env is None else env
    sec = _max_sec(env)
    return {
        "max_bytes": _int(env, "GC_UPLOAD_MAX_BYTES", DEFAULT_MAX_BYTES, 1, MAX_BYTES_CAP),
        "max_duration_sec": int(sec) if sec.is_integer() else sec,
        "accepted_types": list(ACCEPTED_TYPES),
    }
