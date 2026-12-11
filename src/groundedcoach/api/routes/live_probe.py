"""連線診斷頁（ROY-630 X6a）。只供量測，不進產品合約。沒設 GC_LIVE_PROBE=1 時一律回 404。

GET  /api/live/probe          診斷頁（stream/probe/static/probe.html）。頁面本身不用示範碼（瀏覽器開網址
                              帶不了標頭），頁面呼叫的端點各自要示範碼或 live_id。
POST /api/live/probe/results  存一次量測結果到 <runs_dir>/probe/<UTC 時間>_<傳輸>_<亂碼>.json，回 201 與檔名。
                              要示範碼；body 上限 GC_PROBE_RESULT_MAX_KB（預設 512）。

開關每次請求都讀環境變數，不在 import 時決定：關著時這兩條和不存在的路徑一樣回 404，
守門（D7a1）照樣先擋沒帶示範碼的上傳。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError

PAGE = Path(__file__).resolve().parents[2] / "stream" / "probe" / "static" / "probe.html"
DEFAULT_MAX_KB = 512
TRANSPORTS = ("webrtc", "ws")


def probe_enabled() -> bool:
    return os.environ.get("GC_LIVE_PROBE", "").strip() == "1"


def max_bytes() -> int:
    raw = os.environ.get("GC_PROBE_RESULT_MAX_KB", "").strip()
    try:
        kb = int(raw) if raw else DEFAULT_MAX_KB
    except ValueError:
        raise GCError(f"GC_PROBE_RESULT_MAX_KB must be an integer, got {raw!r}") from None
    if kb <= 0:
        raise GCError(f"GC_PROBE_RESULT_MAX_KB must be > 0, got {kb}")
    return kb * 1024


def _error(status: int, code: str, message: str) -> JSONResponse:
    """合約 C1c 的錯誤格式 {error:{code,message}}（D1e 的 error_response 合併後可以換成它）。"""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def _require_enabled() -> None:
    if not probe_enabled():
        raise HTTPException(404)  # 交給 app 的 404 處理，和不存在的路徑同一個回應


def _runs_dir(request: Request) -> Path:
    api_settings = getattr(request.app.state, "settings", None)  # D1e 的 ApiSettings
    return getattr(api_settings, "runs_dir", None) or load_settings().runs_dir


async def page(request: Request) -> Response:
    _require_enabled()
    return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers={"cache-control": "no-store"})


async def _read_limited(request: Request, limit: int) -> bytes | None:
    """body 超過 limit 位元組 → None（Content-Length 先看一次，邊收邊數再看一次）。"""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _check(result: object) -> str | None:
    """最少要有的欄位；其他欄位照存。回錯誤訊息或 None。"""
    if not isinstance(result, dict):
        return "body must be a JSON object"
    device = result.get("device")
    if not isinstance(device, str) or not device.strip() or len(device) > 500:
        return "device must be a non-empty string (the browser's user agent), at most 500 chars"
    if result.get("transport") not in TRANSPORTS:
        return f"transport must be one of: {', '.join(TRANSPORTS)}"
    for k in ("width", "height"):
        v = result.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or not 16 <= v <= 4096:
            return f"{k} must be an integer between 16 and 4096"
    if not isinstance(result.get("latency_ms"), dict):
        return "latency_ms must be an object (n, p50, p95, ...)"
    return None


async def save_result(request: Request) -> Response:
    _require_enabled()
    try:
        limit = max_bytes()
    except GCError as e:
        return _error(500, "internal", f"probe is misconfigured: {e}")
    raw = await _read_limited(request, limit)
    if raw is None:
        return _error(413, "too_large", f"result is larger than {limit} bytes")
    try:
        result = json.loads(raw)
    except ValueError:
        return _error(400, "bad_request", "body must be JSON")
    problem = _check(result)
    if problem:
        return _error(400, "bad_request", problem)
    now = dt.datetime.now(dt.timezone.utc)
    result["received_at"] = now.isoformat(timespec="seconds")
    out_dir = _runs_dir(request) / "probe"
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{now:%Y%m%dT%H%M%SZ}_{result['transport']}_{secrets.token_hex(3)}.json"
    tmp = out_dir / f".{name}.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out_dir / name)
    return JSONResponse({"file": f"probe/{name}"}, status_code=201)


page.gc_auth = "none"  # type: ignore[attr-defined]
save_result.gc_auth = "code"  # type: ignore[attr-defined]

routes = [
    Route("/api/live/probe", page, methods=["GET"]),
    Route("/api/live/probe/results", save_result, methods=["POST"]),
]
