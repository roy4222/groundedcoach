"""POST /api/live/reps：即時頁每結算一下，就經 MCP 問決策模型、和瀏覽器的規則對照（ROY-781 prototype）。

設計：experiments/X18_live_judge/DESIGN.md §3.2。請求、回應格式：contracts/src/live_rep.ts。

請求：multipart/form-data，part 名只收這四個：
  meta     JSON（一般欄位或 application/json 檔都收），≤ 8 KB：
           {set_key, exercise, rep, view?, rules: [{rule_id, value, flagged}, …], phase?}
  bottom   這一下的關鍵幀（必填，phase final 除外），JPEG 或 PNG
  mid、top 選填
回應 200：{set_key, rep, status, n_issues, checks: CheckRow[], model, timing, rule_source: "browser"}。
模型失敗（逾時、出錯、看不到）也回 200：model.judgeable 是 false、reason 寫原因，checks 只靠規則。

分兩段送（ROY-796，meta.phase）：讓模型在使用者放下時就開始判斷，不用等結算（約 600 ms）之後才送圖。
| phase | 什麼時候送 | 帶什麼 | 後端做什麼 | 回什麼 |
|---|---|---|---|---|
| 不給 | 結算時 | bottom（必填）、mid、top＋rules（1–16） | 問模型、查核（和 ROY-781 一樣） | LiveRepResult |
| peak | 動作到位（最高點） | bottom（必填）、mid、top；rules 可不給、0–16 條（不用） | 只問模型，結果暫存 | LiveRepPeak |
| final | 結算時 | 只有 meta，rules 1–16（帶圖回 400） | 拿暫存的模型結果、查核 | LiveRepResult |
- 暫存：key＝(set_key, rep)，另記 exercise（對不上當沒有）；PEAK_TTL_S（60 秒，從 peak 開始問起算）過期，
  超過 PEAK_MAX（512）下丟最舊的；同一下再送 peak 換成新的；final 拿了不刪（final 重送拿得到一樣的）。
- peak 的模型呼叫另開 asyncio task：peak 的連線斷了照樣問完、暫存；同時名額在模型問完時才放。
- final：peak 還在跑就等，最多 GC_LIVE_JUDGE_TIMEOUT_S（不取消 peak）。等不到 → model.reason＝timeout；
  沒有 peak（沒送、過期、被擠掉）→ no_peak；peak 失敗 → 照它的原因。以上都是 judge_results 空的，只靠規則。
  timing.model_ms＝這次請求等 peak 的時間（peak 早就好了或沒有 peak 是 0）。
- 稽核照舊每一下兩列：peak 寫 judge_ask_live_rep、final 寫 verifier_check_rep，job_id 都是 web-<set_key>。

後端：圖寫到 `$GC_RUNS_DIR/keyframes/web-<set_key>/rep<k>_<role>.jpg`（先寫暫存檔再 os.replace），
用 meta.rules 組這一下的數據列（rule_checks：瀏覽器的值和旗標、規則檔的特徵、比較、門檻），再經
`Client(main_server())` 依序呼叫 judge_ask_live_rep、verifier_check_rep，meta 帶 job_id＝web-<set_key>，
所以 runs/mcp_audit.jsonl 每一下多兩列。模型設定讀 GC_LIVE_JUDGE_*（judge/live.py）。

守門與上限（錯誤一律 {error:{code,message}}）：
| 項目 | 怎麼擋 | 回什麼 |
|---|---|---|
| 示範碼 | gc_auth = "code"（守門既有；GC_API_OPEN=1 或 GC_API_NO_CODE=1 時不查） | 401 unauthorized |
| 開關 | GC_LIVE_JUDGE 不是 on | 404 not_found |
| 格式 | 不是 multipart | 415 unsupported_media_type |
| 本體大小 | Content-Length 或邊讀邊數超過 GC_LIVE_REP_MAX_BYTES（預設 1,000,000） | 413 too_large |
| part | 名字不對、重複、少 meta、壞的 multipart；不給 phase 或 peak 少 bottom；final 帶了圖 | 400 bad_request |
| meta | 不是 JSON 物件、多欄位、set_key 不是 UUID、rep 不在 1–999、exercise 不在動作目錄、
         rule_id 不在規則檔、view 不認得、phase 不是 peak／final（null 也擋）、
         不給 phase 或 final 時少 rules | 400 bad_request |
| 圖 | 不是 JPEG／PNG（看檔頭）、檔頭讀不出寬高（JPEG 標記只認白名單）、單張 > 300,000 bytes、
       任一邊不在 256–1568 px（先讀檔頭的寬高再解碼）、解不開（含超過 OpenCV 的 500 萬像素上限，
       groundedcoach/__init__.py） | 422 bad_image |
| 每分鐘 | 每個示範碼（沒帶碼時每個來源位址）GC_RATE_LIVE_REPS_PER_MIN 下（預設 40）；
           final 另一個窗、數字一樣 | 429 rate_limited＋Retry-After |
| 每組 | 同一個 set_key 最多 GC_LIVE_JUDGE_MAX_REPS 下（預設 30）；final 不算 | 429 set_cap |
| 同時 | 整個程序 GC_LIVE_JUDGE_CONCURRENCY 下在問（預設 4），滿了不排隊；final 不佔 | 503 busy＋Retry-After: 1 |
每分鐘、每組、同時三個上限是擋費用的，GC_API_OPEN=1、GC_API_NO_CODE=1 時照樣有效。計數存在記憶體，重啟歸零。
final 不呼叫模型（不花模型錢），所以不算每組（不然一下算兩次）、不佔同時名額（不然等 peak 的 final 會把下一個
peak 擠成 503）；但會跑 verifier、寫一列稽核，所以還是有每分鐘上限。和模型分開兩個窗：一下最多一次 peak＋一次 final，
合在同一個窗會把每分鐘能做的下數砍半（40 → 20，低於 DESIGN 估的一下至少約 1.5 秒）。
順序：格式、meta、phase 和 part 對得上 → 三個上限只查不記 → 驗圖（解碼）→ 再查一次並同步記數 → 寫圖 → 經 MCP 問。
final：格式、meta、沒帶圖 → final 的每分鐘上限（查完就記）→ 拿暫存（等 peak）→ 經 MCP 查核。
寫圖失敗回 500（訊息叫人看後端紀錄），每分鐘、每組的數退回去。

已知差異：這裡的規則結果是瀏覽器算的（rule_source: "browser"），報告用後端的規則，兩邊可能不一樣。
瀏覽器的旗標和規則檔的門檻對不上時（例：值剛好等於門檻），這一列的 value 填 null，不讓檢查列自相矛盾。
還沒做：上傳的關鍵幀到期清理（DESIGN 的 GC_LIVE_JUDGE_KEEP_HOURS）。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import struct
import sys
import tempfile
import time
import uuid
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.api.guard import ACCESS_SCOPE_KEY, client_key
from groundedcoach.config import load_settings
from groundedcoach.counting.rules import ExerciseRules, list_exercises, load_exercise
from groundedcoach.errors import GCError
from groundedcoach.judge.imageprep import LIMITS
from groundedcoach.judge.live import LiveJudgeSettings, load_live_judge_settings
from groundedcoach.vision.keyframes import KEYFRAME_DIR, check_session_id

ROLES = ("bottom", "mid", "top")
PARTS = frozenset({"meta", *ROLES})
META_KEYS = frozenset({"set_key", "exercise", "rep", "view", "rules", "phase"})
META_REQUIRED = ("set_key", "exercise", "rep", "rules")  # phase peak 時 rules 選填
PHASES = ("peak", "final")
PEAK_TTL_S = 60.0  # peak 的模型結果暫存多久（從 peak 開始問起算）
PEAK_MAX = 512  # 暫存最多幾下，滿了丟最舊的（同時最多 GC_LIVE_JUDGE_CONCURRENCY 下在問）
RULE_KEYS = frozenset({"rule_id", "value", "flagged"})
VIEWS = (None, "front", "side", "34", "unknown")
META_MAX_BYTES = 8192
MAX_RULES = 16
MAX_REP = 999
IMAGE_MAX_BYTES = LIMITS.max_bytes  # 300,000（Clef-flash 的上限）
MIN_SIDE, MAX_SIDE = LIMITS.min_side, LIMITS.max_side  # 256–1568 px（Jev 的上限）
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PNG_TO_JPEG_QUALITY = 80  # 同 vision/keyframes.py 的 JPEG_QUALITY
DEFAULT_MAX_BYTES = 1_000_000
MAX_BYTES_CAP = 5_000_000
DEFAULT_PER_MIN = 40
MAX_SET_KEYS = 10_000  # 記每組下數的表最多這麼多組，舊的先丟
VERIFIER_TIMEOUT_S = 0.5  # 整段時限＝模型（GC_LIVE_JUDGE_TIMEOUT_S＋0.5）＋這個
JUDGE_TOOL = "judge_ask_live_rep"
VERIFIER_TOOL = "verifier_check_rep"
RULE_SOURCE = "browser"
HEADERS = {"Cache-Control": "no-store"}
_OPS = {">": float.__gt__, "<": float.__lt__, ">=": float.__ge__, "<=": float.__le__}


class _Reject(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers

    def response(self) -> JSONResponse:
        return error_response(self.status, self.code, self.message, self.headers)


def _env_int(name: str, default: int, cap: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    if not (raw.isascii() and raw.isdigit()) or not 1 <= int(raw) <= cap:
        raise GCError(f"{name} must be a whole number from 1 to {cap}, got {raw!r}")
    return int(raw)


class _Window:
    """每個鍵 window 秒內最多 limit 次（和 guard.SlidingWindow 同一種算法），多一個 undo：
    這一下記了數、後來寫檔失敗時退回去，不吃掉額度。存在記憶體，重啟歸零。"""

    def __init__(self, limit: int, window: float = 60.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}

    def _live(self, key: str) -> deque[float] | None:
        q = self._hits.get(key)
        if q is None:
            return None
        cutoff = self.clock() - self.window
        while q and q[0] <= cutoff:
            q.popleft()
        if not q:
            del self._hits[key]
            return None
        return q

    def retry_after(self, key: str) -> int:
        """0＝還沒到上限；否則要等幾秒（至少 1）。"""
        q = self._live(key)
        if q is None or len(q) < self.limit:
            return 0
        return max(1, math.ceil(q[0] + self.window - self.clock()))

    def record(self, key: str) -> float:
        if len(self._hits) >= MAX_SET_KEYS:  # 來源太多時順手清掉過期的
            for k in list(self._hits):
                self._live(k)
        t = self.clock()
        self._hits.setdefault(key, deque()).append(t)
        return t

    def undo(self, key: str, t: float) -> None:
        q = self._hits.get(key)
        if q is not None and t in q:
            q.remove(t)


class _Peaks:
    """peak 那次的模型呼叫（asyncio.Task），給同一下的 final 拿：key＝(set_key, rep)，另記 exercise。

    放進來時記時間，PEAK_TTL_S 秒後過期；超過 PEAK_MAX 下丟最舊的。同一下再送 peak 換成新的。
    final 拿了不刪（final 重送照樣拿得到），到期才清。存在記憶體，重啟歸零。
    """

    def __init__(self, ttl: float, max_items: int, clock=time.monotonic):
        self.ttl, self.max_items, self.clock = ttl, max_items, clock
        self._items: OrderedDict[tuple[str, int], tuple[float, str, asyncio.Task]] = OrderedDict()

    def _prune(self) -> None:
        cutoff = self.clock() - self.ttl
        while self._items and next(iter(self._items.values()))[0] <= cutoff:
            self._items.popitem(last=False)

    def put(self, set_key: str, rep: int, exercise: str, task: asyncio.Task) -> None:
        self._prune()
        self._items.pop((set_key, rep), None)  # 重送：放到最後、重新計時
        self._items[(set_key, rep)] = (self.clock(), exercise, task)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)

    def get(self, set_key: str, rep: int, exercise: str) -> asyncio.Task | None:
        """沒有、過期、被擠掉或 exercise 對不上 → None。"""
        self._prune()
        item = self._items.get((set_key, rep))
        return item[2] if item is not None and item[1] == exercise else None


class _State:
    """一個 app 一份：設定（第一次用到時讀）、每分鐘的窗、每組下數、正在問的下數、peak 的暫存。

    不用 dataclass：端點檔可能從別的資料夾載入（app.discover_routes），模組不在 sys.modules。
    """

    def __init__(self, s: LiveJudgeSettings, max_bytes: int, per_min_limit: int):
        self.s, self.max_bytes, self.per_min_limit = s, max_bytes, per_min_limit
        self.per_min = _Window(per_min_limit)  # 會問模型的請求：不給 phase、peak
        self.per_min_final = _Window(per_min_limit)  # final 自己一個窗，數字一樣
        self.per_set: OrderedDict[str, int] = OrderedDict()
        self.inflight = 0
        self.peaks = _Peaks(PEAK_TTL_S, PEAK_MAX)
        self._running: set[asyncio.Task] = set()  # 進行中的 peak 留強參照，task 不會被回收

    def record_final(self, key: str) -> None:
        """final 的每分鐘上限：只查這個窗、過了就記（中間沒有 await）。不算每組、不佔同時名額。"""
        wait = self.per_min_final.retry_after(key)
        if wait:
            raise _Reject(
                429,
                "rate_limited",
                f"too many final requests: limit is {self.per_min_limit} per minute; "
                f"retry in {wait} s",
                {"Retry-After": str(wait)},
            )
        self.per_min_final.record(key)

    def start_peak(self, coro) -> asyncio.Task:
        """peak 的模型呼叫另開 task：請求斷了也問完、暫存。同時名額在 task 結束時才放（不是請求結束）。"""
        task = asyncio.create_task(coro)
        self._running.add(task)
        task.add_done_callback(self._peak_done)
        return task

    def _peak_done(self, task: asyncio.Task) -> None:
        self._running.discard(task)
        self.inflight -= 1

    def set_count(self, set_key: str) -> int:
        return self.per_set.get(set_key, 0)

    def check(self, key: str, set_key: str) -> None:
        """三個上限只查不記：滿了丟 _Reject（429 rate_limited、429 set_cap、503 busy）。"""
        wait = self.per_min.retry_after(key)
        if wait:
            raise _Reject(
                429,
                "rate_limited",
                f"too many reps: limit is {self.per_min_limit} per minute; retry in {wait} s",
                {"Retry-After": str(wait)},
            )
        if self.set_count(set_key) >= self.s.max_reps:
            raise _Reject(429, "set_cap", f"this set already asked {self.s.max_reps} reps")
        if self.inflight >= self.s.concurrency:
            raise _Reject(
                503,
                "busy",
                "the model is busy with other reps; skip this one",
                {"Retry-After": "1"},
            )

    def reserve(self, key: str, set_key: str) -> float:
        """再查一次三個上限，過了就同步記數、佔一個同時名額（中間沒有 await，不會兩個請求一起過）。"""
        self.check(key, set_key)
        self.inflight += 1
        self.per_set[set_key] = self.per_set.get(set_key, 0) + 1
        self.per_set.move_to_end(set_key)
        while len(self.per_set) > MAX_SET_KEYS:
            self.per_set.popitem(last=False)
        return self.per_min.record(key)

    def refund(self, key: str, set_key: str, t: float) -> None:
        """這一下沒問到模型（寫檔失敗）：每分鐘、每組的數退回去。同時名額由呼叫端在 finally 放掉。"""
        self.per_min.undo(key, t)
        if self.per_set.get(set_key, 0) > 0:
            self.per_set[set_key] -= 1


def _state(app) -> _State:
    st = getattr(app.state, "live_reps", None)
    if st is None:
        st = app.state.live_reps = _State(
            s=load_live_judge_settings(),
            max_bytes=_env_int("GC_LIVE_REP_MAX_BYTES", DEFAULT_MAX_BYTES, MAX_BYTES_CAP),
            per_min_limit=_env_int("GC_RATE_LIVE_REPS_PER_MIN", DEFAULT_PER_MIN, 10_000),
        )
    return st


def _exercises_dir(app) -> Path:
    api_settings = getattr(app.state, "settings", None)
    return getattr(api_settings, "exercises_dir", None) or load_settings().exercises_dir


def _runs_dir(app) -> Path:
    api_settings = getattr(app.state, "settings", None)
    return getattr(api_settings, "runs_dir", None) or load_settings().runs_dir


def _rate_key(scope) -> str:
    """每個示範碼（key_id，守門填的）一個窗；沒帶碼（GC_API_OPEN=1、GC_API_NO_CODE=1）時每個來源位址一個。"""
    rec = scope.get(ACCESS_SCOPE_KEY)
    kid = rec.get("key_id") if isinstance(rec, dict) else None
    return f"key:{kid}" if kid else f"addr:{client_key(scope)}"


# ---- 讀請求 -------------------------------------------------------------------------------


async def _read_body(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        if not (declared.isascii() and declared.isdigit()):
            raise _Reject(400, "bad_request", "invalid Content-Length")
        if int(declared) > limit:
            raise _Reject(413, "too_large", f"request body too large: the limit is {limit} bytes")
    chunks, seen = [], 0
    async for chunk in request.stream():
        seen += len(chunk)
        if seen > limit:
            raise _Reject(413, "too_large", f"request body too large: the limit is {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


async def _parts(request: Request) -> tuple[bytes, dict[str, bytes]]:
    """回（meta 原文, {role: 圖的位元組}）。part 名、張數、重複都在這裡擋；
    要不要 bottom 看 meta.phase（final 不帶圖），讀完 meta 才查（_check_phase_parts）。"""
    try:
        form = await request.form(max_files=len(PARTS), max_fields=len(PARTS))
    except HTTPException as e:  # starlette 把壞的 multipart 轉成 400
        raise _Reject(400, "bad_request", f"invalid multipart body: {e.detail}") from None
    try:
        items = form.multi_items()
        names = [k for k, _ in items]
        unknown = sorted(set(names) - PARTS)
        if unknown:
            raise _Reject(
                400, "bad_request", f"unknown part(s) {unknown}; only meta, bottom, mid, top"
            )
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise _Reject(400, "bad_request", f"duplicate part(s) {dup}")
        by_name = dict(items)
        if "meta" not in by_name:
            raise _Reject(400, "bad_request", "missing part meta")
        meta = by_name["meta"]
        meta_raw = (
            meta.encode("utf-8") if isinstance(meta, str) else await meta.read(META_MAX_BYTES + 1)
        )
        if len(meta_raw) > META_MAX_BYTES:
            raise _Reject(400, "bad_request", f"meta is larger than {META_MAX_BYTES} bytes")
        images: dict[str, bytes] = {}
        for role in ROLES:
            part = by_name.get(role)
            if part is None:
                continue
            if isinstance(part, str):
                raise _Reject(400, "bad_request", f"part {role} must be a file (image/jpeg)")
            images[role] = await part.read(IMAGE_MAX_BYTES + 1)
        return meta_raw, images
    finally:
        await form.close()


def _number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


def _check_meta(raw: bytes, exercises_dir: Path) -> dict:
    try:
        meta = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _Reject(400, "bad_request", "meta must be JSON") from None
    if not isinstance(meta, dict):
        raise _Reject(400, "bad_request", "meta must be a JSON object")
    extra = sorted(set(meta) - META_KEYS)
    if extra:
        raise _Reject(400, "bad_request", f"meta has unknown keys {extra}")
    phase = meta.get("phase")
    if "phase" in meta and phase not in PHASES:
        raise _Reject(400, "bad_request", "phase must be peak or final (or left out)")
    missing = [k for k in META_REQUIRED if k not in meta and not (k == "rules" and phase == "peak")]
    if missing:
        raise _Reject(400, "bad_request", f"meta is missing {missing}")
    set_key = meta["set_key"]
    try:
        canonical = str(uuid.UUID(set_key)) if isinstance(set_key, str) else None
    except ValueError:
        canonical = None
    if canonical is None or canonical != set_key.lower():
        raise _Reject(400, "bad_request", "set_key must be a UUID like 1b4e28ba-2fa1-…")
    exercise = meta["exercise"]
    allowed = list_exercises(exercises_dir)
    if exercise not in allowed:
        raise _Reject(400, "bad_request", f"exercise must be one of: {', '.join(allowed)}")
    rep = meta["rep"]
    if not isinstance(rep, int) or isinstance(rep, bool) or not 1 <= rep <= MAX_REP:
        raise _Reject(400, "bad_request", f"rep must be an integer from 1 to {MAX_REP}")
    view = meta.get("view")
    if view not in VIEWS:
        raise _Reject(400, "bad_request", "view must be front, side, 34, unknown or null")
    rules = load_exercise(exercise, exercises_dir)
    known = {fc["id"] for fc in rules.form_checks}
    items = meta.get("rules", [])
    least = 0 if phase == "peak" else 1  # peak 用不到 rules：可以不給、空陣列或目前知道的幾條
    if not isinstance(items, list) or not least <= len(items) <= MAX_RULES:
        raise _Reject(400, "bad_request", f"rules must be a list of {least} to {MAX_RULES} items")
    seen: set[str] = set()
    for i, r in enumerate(items):
        where = f"rules[{i}]"
        if not isinstance(r, dict) or set(r) != RULE_KEYS:
            raise _Reject(400, "bad_request", f"{where} must have exactly rule_id, value, flagged")
        if r["rule_id"] not in known:
            raise _Reject(
                400, "bad_request", f"{where}.rule_id must be one of: {', '.join(sorted(known))}"
            )
        if r["rule_id"] in seen:
            raise _Reject(400, "bad_request", f"{where}.rule_id {r['rule_id']} is repeated")
        seen.add(r["rule_id"])
        if r["value"] is not None and not _number(r["value"]):
            raise _Reject(400, "bad_request", f"{where}.value must be a finite number or null")
        if not isinstance(r["flagged"], bool):
            raise _Reject(400, "bad_request", f"{where}.flagged must be true or false")
    return {
        "set_key": canonical,
        "exercise": exercise,
        "rep": rep,
        "view": view,
        "rules": items,
        "phase": phase,
        "_rules": rules,
    }


def _check_phase_parts(phase: str | None, images: dict[str, bytes]) -> None:
    """final 不帶圖（圖跟 peak 送）；peak 和不給 phase 一定要有 bottom。"""
    if phase == "final":
        if images:
            raise _Reject(
                400,
                "bad_request",
                f"phase final takes no images (send them with phase peak); got {sorted(images)}",
            )
    elif "bottom" not in images:
        raise _Reject(400, "bad_request", "missing part bottom (the bottom keyframe)")


# JPEG 標記白名單：只放行 libjpeg 在 SOF 之前認得的（ROY-781 review 第 2 輪 P1）。
# SOF（Start Of Frame）：C0–CF，扣掉 C4（DHT）、C8（JPG，保留）、CC（DAC）
_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# 有長度、照長度整段讀完：DHT、DAC、DQT、DRI、APP0–APP15、COM
_SEGMENTS = frozenset({0xC4, 0xCC, 0xDB, 0xDD, *range(0xE0, 0xF0), 0xFE})
# 沒有長度：TEM、RST0–RST7
_NO_LENGTH = frozenset({0x01, *range(0xD0, 0xD8)})


def image_size(raw: bytes) -> tuple[int, int] | None:
    """只讀檔頭拿寬高（PNG 的 IHDR、JPEG 的第一個 SOF），不解碼；讀不出來回 None。

    為什麼：16000×16000 的全黑 PNG 只有約 249 KB，過得了單張上限，cv2.imdecode 卻會先配置約 732 MB。
    JPEG 只認白名單裡的標記，其他（FF 00、SOI、EOI、SOS、DNL、RESn、JPGn…）一律回 None：
    libjpeg 把 FF 00 當雜訊丟掉、往下找下一個標記，照長度跳的話會落到一個假的 SOF，讀到的寬高和解碼器
    不一樣。第二道防線是 groundedcoach/__init__.py 的 OPENCV_IO_MAX_IMAGE_PIXELS（500 萬像素）。
    """
    if raw.startswith(PNG_MAGIC):
        if len(raw) < 24 or raw[12:16] != b"IHDR":
            return None
        w, h = struct.unpack(">II", raw[16:24])
        return (w, h) if w and h else None
    if not raw.startswith(b"\xff\xd8"):
        return None
    i, n = 2, len(raw)
    while i + 4 <= n:
        if raw[i] != 0xFF:
            return None
        marker = raw[i + 1]
        if marker == 0xFF:  # 填充位元組
            i += 1
            continue
        if marker in _NO_LENGTH:
            i += 2
            continue
        if marker not in _SOF and marker not in _SEGMENTS:
            return None
        (length,) = struct.unpack(">H", raw[i + 2 : i + 4])
        if length < 2:
            return None
        if marker in _SOF:
            if length < 7 or i + 9 > n:
                return None
            h, w = struct.unpack(">HH", raw[i + 5 : i + 9])
            return (w, h) if w and h else None
        i += 2 + length
    return None


def _check_size(role: str, w: int, h: int) -> None:
    if min(w, h) < MIN_SIDE or max(w, h) > MAX_SIDE:
        raise _Reject(
            422, "bad_image", f"{role}: is {w}x{h}; each side must be {MIN_SIDE}-{MAX_SIDE} px"
        )


def _check_images(images: dict[str, bytes]) -> dict[str, bytes]:
    """每張：看檔頭只收 JPEG、PNG，≤ 300 KB，檔頭的每邊 256–1568 px（先擋，才解碼），解得開。

    PNG 轉成 JPEG 存（關鍵幀端點照 image/jpeg 回）。
    """
    out: dict[str, bytes] = {}
    for role, raw in images.items():
        if len(raw) > IMAGE_MAX_BYTES:
            raise _Reject(422, "bad_image", f"{role}: each image must be ≤ {IMAGE_MAX_BYTES} bytes")
        is_png = raw.startswith(PNG_MAGIC)
        if not (raw.startswith(JPEG_MAGIC) or is_png):
            raise _Reject(422, "bad_image", f"{role}: must be a JPEG or PNG image")
        size = image_size(raw)
        if size is None:
            raise _Reject(422, "bad_image", f"{role}: cannot read the image size from its header")
        _check_size(role, *size)
        try:
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        except cv2.error:
            img = None
        if img is None:
            raise _Reject(422, "bad_image", f"{role}: cannot be decoded")
        h, w = img.shape[:2]
        _check_size(role, w, h)  # 解出來的（EXIF 轉正後）也照樣查
        if is_png:
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, PNG_TO_JPEG_QUALITY])
            if not ok or len(buf) > IMAGE_MAX_BYTES:
                raise _Reject(422, "bad_image", f"{role}: cannot be stored as JPEG ≤ 300 KB")
            raw = buf.tobytes()
        out[role] = raw
    return out


# ---- 這一下的數據列 -----------------------------------------------------------------------


def _holds(value: float, op: str, threshold: Any) -> bool | None:
    fn = _OPS.get(op)
    return fn(float(value), float(threshold)) if fn and _number(threshold) else None


def rep_row(meta: dict, rules: ExerciseRules) -> dict:
    """瀏覽器這一下的規則結果 → C1 的一下數據列（rule_checks 照 counting/rule_checks 的格式）。

    值是 null、旗標是 false ⇒ unobservable（low_confidence：瀏覽器量不到）。旗標以瀏覽器為準；
    特徵、比較、門檻取規則檔。值和旗標照規則檔的門檻對不上（瀏覽器的門檻不同或剛好在門檻上）時
    value 填 null，免得檢查列寫「值 35 > 35 不成立卻有旗標」。
    """
    by_id = {fc["id"]: fc for fc in rules.form_checks}
    checks, flags = [], []
    for r in meta["rules"]:
        fc = by_id[r["rule_id"]]
        value, flagged = r["value"], r["flagged"]
        if value is not None and _holds(value, fc["op"], fc["value"]) is not flagged:
            value = None
        if r["value"] is None and not flagged:
            status, reason = "unobservable", "low_confidence"
        else:
            status, reason = ("flagged" if flagged else "ok"), None
        if flagged:
            flags.append(fc["id"])
        checks.append(
            {
                "rule_id": fc["id"],
                "status": status,
                "reason": reason,
                "feature": fc["feature"],
                "op": fc["op"],
                "threshold": fc["value"],
                "value": value,
                "triggered_by": "primary" if flagged else None,
            }
        )
    return {
        "rep": meta["rep"],
        "exercise": meta["exercise"],
        "view": meta["view"],
        "counted": True,
        "rule_checks": checks,
        "flags": flags,
    }


def _write_frames(runs_dir: Path, session_id: str, rep: int, images: dict[str, bytes]) -> None:
    """寫 keyframes/<session_id>/rep<k>_<role>.jpg：先寫同資料夾的暫存檔再 os.replace（不會讀到半張）。"""
    check_session_id(session_id)
    folder = Path(runs_dir) / KEYFRAME_DIR / session_id
    if folder.is_symlink():
        raise GCError(f"refusing to write keyframes: {session_id} is a symlink")
    folder.mkdir(parents=True, exist_ok=True)
    for role, data in images.items():
        path = folder / f"rep{rep}_{role}.jpg"
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


# ---- 經 MCP 問 ----------------------------------------------------------------------------


def model_summary(results: list[dict], failure: str | None) -> dict:
    """這一下模型的摘要：實際回答的模型、能不能判（不能時 reason）、模型呼叫幾毫秒。"""
    if failure is not None:
        return {"model": None, "judgeable": False, "reason": failure, "latency_ms": None}
    asked = [r for r in results if r.get("reason") != "view_not_supported"]
    if not asked:
        return {
            "model": None,
            "judgeable": False,
            "reason": "view_not_supported",
            "latency_ms": None,
        }
    reason = next((r.get("reason") for r in asked if r.get("judgeable") is not True), None)
    model = next((r["model"] for r in asked if isinstance(r.get("model"), str)), None)
    latency = asked[0].get("latency_ms")
    return {
        "model": model,
        "judgeable": reason is None,
        "reason": reason if reason is None else str(reason),
        "latency_ms": latency if _number(latency) else None,
    }


async def _client():
    """經 MCP 呼叫主 server 的 client（in-process）；呼叫端用 async with 開。"""
    from fastmcp import Client

    from groundedcoach.agents.runner import main_server

    server = await asyncio.to_thread(main_server)  # 第一次會建主 server，不卡事件迴圈
    return Client(server)


def _judged(results: list[dict], failure: str | None, model_ms: float) -> dict:
    return {"results": results, "failure": failure, "model_ms": round(model_ms, 1)}


async def _call_judge(client, st: _State, meta: dict, keyframe_ids: list[str]) -> dict:
    """問模型（judge_ask_live_rep）。不丟錯：失敗時 results 是空的、failure 寫原因（只靠規則）。"""
    from groundedcoach.agents.runner import tool_data

    session_id = f"web-{meta['set_key']}"
    t0 = time.perf_counter()
    results: list[dict] = []
    failure: str | None = None
    try:
        res = await client.call_tool(
            JUDGE_TOOL,
            {
                "session_id": session_id,
                "exercise": meta["exercise"],
                "rep": meta["rep"],
                "keyframe_ids": keyframe_ids,
                "view": meta["view"],
            },
            meta={"job_id": session_id},
            timeout=st.s.timeout_s + 0.5,
            raise_on_error=False,
        )
        if res.is_error:
            failure = "judge_error"
            print(f"[live_reps] {JUDGE_TOOL} failed: {_text(res)}", file=sys.stderr)
        else:
            data = tool_data(res)
            results = [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []
    except Exception as e:  # noqa: BLE001 — MCP 逾時或斷線：這一下只靠規則，不讓請求失敗
        failure = "timeout" if "timed out" in str(e).lower() else "judge_error"
        print(f"[live_reps] {JUDGE_TOOL}: {type(e).__name__}: {e}", file=sys.stderr)
    return _judged(results, failure, (time.perf_counter() - t0) * 1000)


async def _call_verifier(client, meta: dict, row: dict, results: list[dict]) -> tuple[dict, float]:
    """規則和模型對照（verifier_check_rep）→（報告 reps[] 的一項, 毫秒）。出錯回 500。"""
    from groundedcoach.agents.runner import tool_data

    t0 = time.perf_counter()
    res = await client.call_tool(
        VERIFIER_TOOL,
        {"exercise": meta["exercise"], "rep_row": row, "judge_results": results},
        meta={"job_id": f"web-{meta['set_key']}"},
        timeout=VERIFIER_TIMEOUT_S,
        raise_on_error=False,
    )
    verifier_ms = (time.perf_counter() - t0) * 1000
    if res.is_error:
        print(f"[live_reps] {VERIFIER_TOOL} failed: {_text(res)}", file=sys.stderr)
        raise _Reject(500, "internal", f"{VERIFIER_TOOL} failed; see server log")
    return tool_data(res), round(verifier_ms, 1)


async def _ask(st: _State, meta: dict, keyframe_ids: list[str], row: dict) -> dict:
    """不給 phase：同一個 client 依序問模型、查核（和 ROY-781 一樣）。"""
    async with await _client() as client:
        judged = await _call_judge(client, st, meta, keyframe_ids)
        rep_checks, verifier_ms = await _call_verifier(client, meta, row, judged["results"])
    return {
        "rep_checks": rep_checks,
        "model": model_summary(judged["results"], judged["failure"]),
        "model_ms": judged["model_ms"],
        "verifier_ms": verifier_ms,
    }


async def _judge_once(st: _State, meta: dict, keyframe_ids: list[str]) -> dict:
    """phase peak 的模型呼叫（在自己的 task 裡跑）：開一個 client 只問模型。不丟錯（連不上也算 judge_error）。"""
    t0 = time.perf_counter()
    try:
        async with await _client() as client:
            return await _call_judge(client, st, meta, keyframe_ids)
    except Exception as e:  # noqa: BLE001 — 建 server、開 client 失敗：這一下沒有模型結果
        print(f"[live_reps] peak {JUDGE_TOOL}: {type(e).__name__}: {e}", file=sys.stderr)
        return _judged([], "judge_error", (time.perf_counter() - t0) * 1000)


def _peak_outcome(task: asyncio.Task) -> dict:
    """做完的 peak task → _judged 的格式；被取消或丟錯（照理不會）當成 judge_error。"""
    if task.cancelled():
        return _judged([], "judge_error", 0.0)
    exc = task.exception()
    if exc is not None:
        print(f"[live_reps] peak task: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _judged([], "judge_error", 0.0)
    return task.result()


def _text(res: Any) -> str:
    for item in getattr(res, "content", None) or []:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            return " ".join(text.split())[:300]
    return "(no message)"


# ---- 端點 ---------------------------------------------------------------------------------


async def post_rep(request: Request) -> Response:
    t0 = time.perf_counter()
    try:
        st = _state(request.app)
    except GCError as e:
        print(f"[live_reps] {e}", file=sys.stderr)
        return error_response(500, "internal", "live judge is misconfigured; see server log")
    if not st.s.enabled:
        return error_response(404, "not_found", "live judge is off (GC_LIVE_JUDGE)")
    ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if ctype != "multipart/form-data":
        return error_response(
            415, "unsupported_media_type", "send multipart/form-data with meta and images"
        )
    try:
        request._body = await _read_body(request, st.max_bytes)  # form() 讀這份，不再讀串流
        meta_raw, images = await _parts(request)
        meta = _check_meta(meta_raw, _exercises_dir(request.app))
        _check_phase_parts(meta["phase"], images)
        key = _rate_key(request.scope)
        if meta["phase"] == "final":
            st.record_final(key)
            body = await _final(st, meta, t0)
        else:
            body = await _with_model(request, st, meta, images, key, t0)
    except _Reject as r:
        return r.response()
    return JSONResponse(body, headers=HEADERS)


def _result_body(meta: dict, rc: dict, model: dict, timing: dict) -> dict:
    """LiveRepResult：不給 phase 和 phase final 的回應。"""
    return {
        "set_key": meta["set_key"],
        "rep": meta["rep"],
        "status": rc["status"],
        "n_issues": rc["n_issues"],
        "checks": rc["checks"],
        "model": model,
        "timing": timing,
        "rule_source": RULE_SOURCE,
    }


def _ms_since(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


async def _with_model(
    request: Request, st: _State, meta: dict, images: dict[str, bytes], key: str, t0: float
) -> dict:
    """不給 phase 或 phase peak：會問模型，三個上限都算、存圖。peak 只問模型、暫存結果，不查核。"""
    set_key = meta["set_key"]
    st.check(key, set_key)  # 三個上限在解碼之前（只查不記），滿了就不花 CPU 解圖
    images = await asyncio.to_thread(_check_images, images)
    t_count = st.reserve(key, set_key)  # 解碼時可能有別的請求進來：再查一次，同步記數
    handed_off = False  # peak：同時名額交給模型那個 task，問完才放
    try:
        session_id = f"web-{set_key}"
        runs_dir = _runs_dir(request.app)
        try:
            await asyncio.to_thread(_write_frames, runs_dir, session_id, meta["rep"], images)
        except (GCError, OSError) as e:  # 沒問到模型：額度退回去
            st.refund(key, set_key, t_count)
            print(f"[live_reps] keyframes not stored: {type(e).__name__}: {e}", file=sys.stderr)
            raise _Reject(
                500, "internal", "could not store the keyframes; see server log"
            ) from None
        roles = [r for r in ROLES if r in images][: st.s.frames]
        keyframe_ids = [f"rep{meta['rep']}_{r}" for r in roles]
        if meta["phase"] == "peak":
            task = st.start_peak(_judge_once(st, meta, keyframe_ids))
            handed_off = True
            st.peaks.put(set_key, meta["rep"], meta["exercise"], task)
            await asyncio.wait({task})  # 這個請求被取消也不會取消 task
            judged = _peak_outcome(task)
            return {
                "set_key": set_key,
                "rep": meta["rep"],
                "phase": "peak",
                "model": model_summary(judged["results"], judged["failure"]),
                "timing": {"model_ms": judged["model_ms"], "total_ms": _ms_since(t0)},
            }
        out = await _ask(st, meta, keyframe_ids, rep_row(meta, meta["_rules"]))
    finally:
        if not handed_off:
            st.inflight -= 1
    timing = {"model_ms": out["model_ms"], "verifier_ms": out["verifier_ms"]}
    return _result_body(
        meta, out["rep_checks"], out["model"], {**timing, "total_ms": _ms_since(t0)}
    )


async def _final(st: _State, meta: dict, t0: float) -> dict:
    """phase final：拿同一下 peak 的模型結果（還在跑就等，最多 GC_LIVE_JUDGE_TIMEOUT_S），再查核。

    沒有 peak（沒送、過期、被擠掉、exercise 對不上）→ reason no_peak；等不到 → timeout；peak 失敗 → 照它的原因。
    以上都當成沒有模型結果（judge_results 空的，只靠規則）。timing.model_ms＝這次請求等 peak 的時間。
    """
    task = st.peaks.get(meta["set_key"], meta["rep"], meta["exercise"])
    t_wait = time.perf_counter()
    if task is None:
        results, failure, wait_ms = [], "no_peak", 0.0
    else:
        done, _ = await asyncio.wait({task}, timeout=st.s.timeout_s)  # 逾時不取消 peak
        if done:
            judged = _peak_outcome(task)
            results, failure = judged["results"], judged["failure"]
        else:
            results, failure = [], "timeout"
        wait_ms = _ms_since(t_wait)
    async with await _client() as client:
        rc, verifier_ms = await _call_verifier(client, meta, rep_row(meta, meta["_rules"]), results)
    timing = {"model_ms": wait_ms, "verifier_ms": verifier_ms, "total_ms": _ms_since(t0)}
    return _result_body(meta, rc, model_summary(results, failure), timing)


post_rep.gc_auth = "code"  # type: ignore[attr-defined]

routes = [Route("/api/live/reps", post_rep, methods=["POST"])]
