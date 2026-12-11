"""上傳檢查與轉檔（D7a2）的設定：從環境變數（或 .env）讀，每次呼叫都重讀，測試用 monkeypatch 換值。

變數與預設值的說明在 env.d/D7a2.env。影片最長幾秒不在這裡定：照 groundedcoach.api.limits 的
load_limits()（GET /api/limits 回的同一份，變數 GC_UPLOAD_MAX_DURATION_SEC），前端擋的和這一站
擋的才會是同一個數字。
值不合法就丟 IngestSettingsError，不默默用預設。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

import groundedcoach.config  # noqa: F401 — 載入 .env（config.py 載入時做）
from groundedcoach.api.limits import DEFAULT_MAX_DURATION_SEC, load_limits
from groundedcoach.errors import GCError

DEFAULT_MAX_SEC = float(DEFAULT_MAX_DURATION_SEC)  # Boss 12/10：一支影片 60 秒以內
DEFAULT_MAX_SIDE = 720
DEFAULT_TIMEOUT_SEC = 300.0  # 比流程總管每站的預設上限（600 秒）短，逾時由這一站自己回 timeout

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


class IngestSettingsError(GCError, ValueError):
    """GC_INGEST_*（或上傳限制 GC_UPLOAD_*）的值不合法。"""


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


def _max_sec() -> float:
    """上傳限制的秒數（和 GET /api/limits 同一個來源）；限制設錯就整份拒收，不只看秒數那個變數。"""
    try:
        return float(load_limits().max_duration_sec)
    except GCError as e:
        raise IngestSettingsError(str(e)) from None


def load_ingest_settings(env: Mapping[str, str] | None = None) -> IngestSettings:
    """05_ingest 站用：GC_INGEST_MAX_SIDE、GC_INGEST_TIMEOUT_SEC、GC_INGEST_KEEP_ORIGINAL（從 env，
    預設 os.environ），加上上傳限制的秒數（一律從 os.environ，見 groundedcoach.api.limits）。"""
    env = os.environ if env is None else env
    return IngestSettings(
        max_duration_sec=_max_sec(),
        max_side=_int(env, "GC_INGEST_MAX_SIDE", DEFAULT_MAX_SIDE, 64, 4096),
        timeout_sec=_number(env, "GC_INGEST_TIMEOUT_SEC", DEFAULT_TIMEOUT_SEC, 1, 86_400),
        keep_original=_bool(env, "GC_INGEST_KEEP_ORIGINAL"),
    )
