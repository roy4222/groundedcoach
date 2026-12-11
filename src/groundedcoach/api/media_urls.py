"""影片的時效簽名網址（D8b1，ROY-620；PM 12/11 定案）。

瀏覽器的 <video> 帶不了 `Authorization` 標頭，所以 `GET /api/sessions/{id}` 回的
`media.video_url` 帶 `exp`（Unix 秒）與 `sig`（HMAC-SHA256 十六進位）兩個查詢參數。
守門（guard.py，端點標 `gc_auth = "signed"`）看到簽名對、沒過期就放行，不要示範碼；
帶示範碼照樣可以取（api:check、腳本）。關鍵幀不在這裡：照 #76 的取圖端點、只認示範碼
（PM 12/11 19:20：合約不加關鍵幀網址欄位）。

- 簽的是「路徑＋到期時間」：一個網址只取得到那一個檔；改路徑或改 exp，簽名就不對。
- 金鑰每次啟動用 `secrets` 隨機產生、只放記憶體，不寫檔、不印。後端重開後舊網址失效，
  前端重讀 session 就拿到新的。不從示範碼推導：網址外流時不能拿來離線猜示範碼。
- 有效期 `GC_MEDIA_URL_TTL_SEC`（秒，預設 3600，上限 86400）。檔案本身什麼時候清掉
  照 D7a3 的 `GC_RETENTION_HOURS`，跟這裡無關；清掉後取檔回 404。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs

from groundedcoach.api.jobs import valid_id
from groundedcoach.errors import GCError

DEFAULT_TTL_SEC = 3600
MAX_TTL_SEC = 86400
TTL_ENV = "GC_MEDIA_URL_TTL_SEC"
STATE_KEY = "media_signer"  # app.state 上的名字

# verify() 的結果
OK, MISSING, EXPIRED, BAD = "ok", "missing", "expired", "bad"
# 只收 ASCII：isdigit() 會放過「²」這類 int() 吃不下的字，非 ASCII 的 sig 會讓 compare_digest 丟 TypeError
_EXP_RE = re.compile(r"[0-9]{1,12}")
_SIG_RE = re.compile(r"[0-9a-f]{64}")

# 影片：D7a2 轉好的檔優先（h264、手機都播得了），沒有才給原始上傳檔
NORMALIZED_NAME = "normalized.mp4"
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
}


def load_ttl_sec(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    raw = (env.get(TTL_ENV) or "").strip()
    if not raw:
        return DEFAULT_TTL_SEC
    try:
        ttl = int(raw)
    except ValueError:
        raise GCError(f"{TTL_ENV} must be a whole number of seconds, got {raw!r}") from None
    if not 0 < ttl <= MAX_TTL_SEC:
        raise GCError(f"{TTL_ENV} must be between 1 and {MAX_TTL_SEC}, got {ttl}")
    return ttl


class MediaSigner:
    """sign(path) → 帶 exp、sig 的網址；verify(path, query_string) → OK｜MISSING｜EXPIRED｜BAD。"""

    def __init__(
        self,
        key: bytes | None = None,
        ttl_sec: int = DEFAULT_TTL_SEC,
        clock: Callable[[], float] = time.time,
    ):
        self._key = key or secrets.token_bytes(32)
        self.ttl_sec, self.clock = ttl_sec, clock

    def __repr__(self) -> str:  # 金鑰不進 repr
        return f"MediaSigner(ttl_sec={self.ttl_sec})"

    def _sig(self, path: str, exp: int) -> str:
        msg = f"{path}\n{exp}".encode()
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()

    def expiry(self) -> int:
        """現在簽的網址幾點到期（Unix 秒）；同一個回應裡的網址共用這個值。"""
        return int(self.clock()) + self.ttl_sec

    def sign(self, path: str, exp: int | None = None) -> str:
        exp = self.expiry() if exp is None else exp
        return f"{path}?exp={exp}&sig={self._sig(path, exp)}"

    def verify(self, path: str, query_string: bytes | str) -> str:
        if isinstance(query_string, bytes):
            query_string = query_string.decode("latin-1")
        q = parse_qs(query_string, keep_blank_values=True)
        exps, sigs = q.get("exp", []), q.get("sig", [])
        if not exps and not sigs:
            return MISSING
        if len(exps) != 1 or len(sigs) != 1:
            return BAD
        if not _EXP_RE.fullmatch(exps[0]) or not _SIG_RE.fullmatch(sigs[0]):
            return BAD
        exp = int(exps[0])
        # 先比簽名再看時間：沒簽過的 exp 一律算 BAD，不透露「格式對但過期」
        if not hmac.compare_digest(self._sig(path, exp), sigs[0]):
            return BAD
        if exp <= self.clock():
            return EXPIRED
        return OK


def uploaded_job(store, session_id: str):
    """這一場是上傳分析出來的（session 檔在、job 在、對得上）→ 那個 job 的 JobRequest，否則 None。

    session_id 是 `s_<x>` 時 job 是 `job_<x>`（D1e 的 session_id_for）。
    """
    if not valid_id(session_id) or not session_id.startswith("s_"):
        return None
    job_id = "job_" + session_id.removeprefix("s_")
    if not valid_id(job_id) or not (store.sessions_dir / f"{session_id}.json").is_file():
        return None
    req = store.get_request(job_id)
    if req is None or req.session_id != session_id:
        return None
    return req


def video_path(store, session_id: str) -> Path | None:
    """一場上傳分析的影片檔；沒有（不是上傳的、還沒分析完、已清掉）回 None。

    只認 job 自己的上傳資料夾 `uploads/<job_id>/` 裡的一般檔：解析後不在那裡（symlink、
    ../）一律 None。上傳資料夾只有後端自己寫，取檔時不另外防「檢查後被換成 symlink」。
    """
    req = uploaded_job(store, session_id)
    if req is None:
        return None
    folder = store.upload_dir(req.job_id)
    try:
        root = folder.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if folder.is_symlink() or root.parent != (store.runs_dir / "uploads").resolve():
        return None
    for cand in (folder / NORMALIZED_NAME, store.runs_dir / req.video_ref):
        try:
            real = cand.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if real.parent == root and real.is_file() and not cand.is_symlink():
            return real
    return None


def purge_deadline(path: Path) -> int | None:
    """這個檔照 D7a3 的保存期限（GC_RETENTION_HOURS，看 mtime）幾點會被清（Unix 秒）；讀不到就 None。"""
    from groundedcoach.ingest.retention import load_retention_hours

    try:
        hours = load_retention_hours()
        return int(path.stat().st_mtime + hours * 3600)
    except (GCError, OSError):
        return None


def video_type(path: Path) -> str:
    return VIDEO_TYPES.get(path.suffix.lower(), "application/octet-stream")


def iso_utc(unix_sec: int) -> str:
    """合約的 DateTime：UTC、秒、Z 結尾。"""
    return datetime.fromtimestamp(unix_sec, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def signer_for(app) -> MediaSigner:
    """這個 app 的簽名器（第一次呼叫時建、存在 app.state）。守門與 session 端點用同一個。"""
    signer = getattr(app.state, STATE_KEY, None)
    if signer is None:
        signer = MediaSigner(ttl_sec=load_ttl_sec())
        setattr(app.state, STATE_KEY, signer)
    return signer
