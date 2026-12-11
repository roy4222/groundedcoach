"""組間休息建議（ROY-647 D5a3 步驟 2）：做完一組，程式給「下一組前休息幾秒」與依據。

秒數由程式算、不給語言模型編（12/10 實測兩個模型各說 60 與 90 秒）：

    秒數 = 夾在 bounds_sec（30–300）之間（四捨五入到 5 秒（（基本秒數 ＋ 速度衰退加的秒數）× 休息倍率））

  基本秒數   rest_table.json 每個動作一個（沒有的用 generic，reason 註明 fallback），
             出處是 ACSM 2009 組間休息的建議範圍；選的點是提案值。
  速度衰退   這組的 set_metrics.velocity_loss_pct（D13）；越高加越多。不在 0–100% 的值當成
             沒有疲勞資料（reason 註明，不丟例外）；D13 還沒到時是 null，照樣算。
  休息倍率   使用者 policy 的 rest_multiplier（新手 1.2、中階 1.0、老手 0.9，見 policy_table.json）。
             程度只從這裡影響秒數，不在這裡另外加減，免得算兩次。

  compute_rest_advice(exercise, level, velocity_loss_pct=None, rest_multiplier=1.0)
      -> {"seconds", "basis", "reason"}       純計算（票面的參數）；不讀檔
  rest_advice_for_session(session_id, user_id=None) -> dict
      合約 C1c 的 RestAdvice（session_id、seconds、basis、reason）：讀 session 拿動作與速度衰退，
      讀 policy 拿程度與倍率。user_id 沒給就用 session 裡的 user_id；都沒有當沒填背景（新手）。
  register(server)
      ROY-675 的 session server 預先登記的加掛點：加唯讀工具 rest_advice
      （掛載後 session_rest_advice，參數照命名表 contracts/mcp/session.json：session_id、user_id）。

HTTP 的 GET /api/sessions/{session_id}/rest（api/routes/rest.py）也叫 rest_advice_for_session。
倒數計時在前端（D8b3），後端只給秒數。

session 從哪來：ROY-675 的 SessionStore（還沒合併時先讀同一個檔 $GC_RUNS_DIR/sessions/<id>.json；
ROY-675 合併後刪掉這段）。
"""

from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.store import policy

TABLE_PATH = Path(__file__).with_name("rest_table.json")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # 同 ROY-675：拿來當檔名

LEVELS = policy.LEVELS
LEVEL_ZH = {"beginner": "新手", "intermediate": "中階", "advanced": "老手"}
CONTRACT_MAX_SEC = 600  # 合約 RestAdvice.seconds 的上限

# 合約 C1c 的 RestAdvice，照這個順序輸出
REST_ADVICE_FIELDS = ("session_id", "seconds", "basis", "reason")
BASIS_FIELDS = ("level", "velocity_loss_pct", "value_status", "source")

_TOP_KEYS = {
    "$comment", "sources", "round_to_sec", "bounds_sec", "velocity_loss", "generic", "exercises",
}  # fmt: skip
_STATUS_KEYS = {"value_status", "source", "why"}
_BOUNDS_KEYS = {"min", "max"} | _STATUS_KEYS
_VL_KEYS = {"valid_pct", "steps"} | _STATUS_KEYS
_ENTRY_KEYS = {"base_sec", "range_sec"} | _STATUS_KEYS


class RestTableError(GCError):
    """rest_table.json 寫錯：缺依據、出處沒列、秒數不在出處範圍內…。訊息指出 JSON 路徑。"""


class SessionNotFound(GCError):
    """session 不存在。"""


class InvalidRequest(GCError):
    """呼叫端給的參數不對（session_id、user_id 的格式）。HTTP 回 400。"""


class StoredDataError(GCError):
    """存著的 session 讀不出來或內容不合法（後端的錯，不是請求的錯）。HTTP 回 500。"""


# ---- 表 -------------------------------------------------------------------------------


def _keys(obj: Any, allowed: set[str], required: set[str], where: str) -> dict:
    if not isinstance(obj, dict):
        raise RestTableError(f"{where}: 要是物件")
    extra = sorted(set(obj) - allowed)
    missing = sorted(required - set(obj))
    if extra:
        raise RestTableError(f"{where}: 不認得的鍵 {', '.join(extra)}")
    if missing:
        raise RestTableError(f"{where}: 缺 {', '.join(missing)}")
    return obj


def _number(value: Any) -> bool:
    """有限的數字（不含 bool）。大到轉不成 float 的整數（例 10**400）也算不是。"""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _int(value: Any, where: str, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise RestTableError(f"{where}: 要是 {lo}–{hi} 的整數，拿到 {value!r}")
    return value


def _status(entry: dict, where: str, urls: set[str]) -> None:
    """每條都要有依據：value_status；是 source 時一定要有網址；網址都要列在 sources。"""
    policy.check_text(entry, "why", where, RestTableError)
    status = entry.get("value_status")
    if status not in policy.VALUE_STATUSES:
        raise RestTableError(
            f"{where}.value_status: 每條都要有依據（source／proposed），拿到 {status!r}"
        )
    source = entry.get("source")
    if source is None:
        if status == "source":
            raise RestTableError(f"{where}.source: value_status 是 source 時要有出處網址")
    elif source not in urls:
        raise RestTableError(f"{where}.source: {source!r} 沒有列在 sources（要附原文）")


def _entry(entry: Any, where: str, urls: set[str]) -> None:
    _keys(entry, _ENTRY_KEYS, _ENTRY_KEYS, where)
    _status(entry, where, urls)
    base = _int(entry["base_sec"], f"{where}.base_sec", 1, CONTRACT_MAX_SEC)
    rng = entry["range_sec"]
    if not (isinstance(rng, list) and len(rng) == 2 and all(_number(x) for x in rng)):
        raise RestTableError(f"{where}.range_sec: 要是 [下限, 上限]")
    if not rng[0] <= base <= rng[1]:
        raise RestTableError(f"{where}.base_sec: {base} 不在出處的範圍 {rng[0]}–{rng[1]} 秒裡")


def check_table(raw: Any) -> dict:
    """檢查整張表；合格就原樣回傳，不合格丟 RestTableError。"""
    table = _keys(raw, _TOP_KEYS, _TOP_KEYS - {"$comment"}, "$")
    policy.check_text(table, "$comment", "$", RestTableError)
    urls = policy.check_sources(table["sources"], "$.sources", RestTableError)
    if not urls:
        raise RestTableError("$.sources: 秒數表一定要有出處（非空陣列）")

    _int(table["round_to_sec"], "$.round_to_sec", 1, 60)
    bounds = _keys(table["bounds_sec"], _BOUNDS_KEYS, _BOUNDS_KEYS - {"why"}, "$.bounds_sec")
    _status(bounds, "$.bounds_sec", urls)
    lo = _int(bounds["min"], "$.bounds_sec.min", 1, CONTRACT_MAX_SEC)
    hi = _int(bounds["max"], "$.bounds_sec.max", lo, CONTRACT_MAX_SEC)

    vl = _keys(table["velocity_loss"], _VL_KEYS, _VL_KEYS - {"why"}, "$.velocity_loss")
    _status(vl, "$.velocity_loss", urls)
    valid = vl["valid_pct"]
    if not (isinstance(valid, list) and len(valid) == 2 and all(_number(x) for x in valid)):
        raise RestTableError("$.velocity_loss.valid_pct: 要是 [下限, 上限]")
    if not isinstance(vl["steps"], list):
        raise RestTableError("$.velocity_loss.steps: 要是陣列")
    prev_pct, prev_add = -math.inf, 0
    for i, step in enumerate(vl["steps"]):
        at = f"$.velocity_loss.steps[{i}]"
        _keys(step, {"min_pct", "add_sec"}, {"min_pct", "add_sec"}, at)
        pct, add = step["min_pct"], _int(step["add_sec"], f"{at}.add_sec", 0, hi)
        # 衰退越多加越多：段落要照 min_pct 由小到大、add_sec 不減（單調性靠這條）
        if not _number(pct) or pct <= prev_pct or add < prev_add:
            raise RestTableError(f"{at}: min_pct 要遞增、add_sec 不能變少")
        prev_pct, prev_add = pct, add

    _entry(table["generic"], "$.generic", urls)
    if not isinstance(table["exercises"], dict):
        raise RestTableError("$.exercises: 要是物件")
    for exercise, entry in table["exercises"].items():
        policy.check_exercise(exercise)
        _entry(entry, f"$.exercises.{exercise}", urls)
    if lo > min(e["base_sec"] for e in [table["generic"], *table["exercises"].values()]):
        raise RestTableError("$.bounds_sec.min: 比某個動作的基本秒數還大")
    return table


@lru_cache(maxsize=8)
def _load(path: str) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise RestTableError(f"讀不到休息表 {path}：{e.strerror}") from None
    except ValueError as e:
        raise RestTableError(f"休息表不是合法 JSON：{e}") from None
    return check_table(raw)


def load_table(path: Path | str | None = None) -> dict:
    """讀並檢查表（同一個路徑只讀一次）。回傳的 dict 不要改。"""
    return _load(str(Path(path) if path is not None else TABLE_PATH))


# ---- 計算 -----------------------------------------------------------------------------


def round_to(seconds: float, step: int) -> int:
    """四捨五入到 step 的倍數（.5 一律進位，不用 round() 的銀行家捨入）。"""
    return int(math.floor(seconds / step + 0.5)) * step


def _pct(value: float) -> str:
    return f"{round(value, 1):g}"


def compute_rest_advice(
    exercise: Any,
    level: Any,
    velocity_loss_pct: Any = None,
    rest_multiplier: Any = 1.0,
    *,
    table: dict | None = None,
) -> dict:
    """純計算：回 {seconds, basis, reason}（合約 RestAdvice 去掉 session_id）。不丟例外。

    不認得的動作用通用表、不認得的程度用新手、壞掉的速度衰退當成沒有、壞掉的倍率用 1.0，
    都在 reason 註明。秒數一定在 bounds_sec 之間。
    """
    table = table or load_table()
    en: list[str] = []
    zh: list[str] = []

    if level not in LEVELS:
        en.append("Unknown training level; using beginner.")
        zh.append("程度不認得，先當新手。")
        level = "beginner"

    entry = table["exercises"].get(exercise) if isinstance(exercise, str) else None
    base_en = "for this exercise"
    base_zh = "這個動作的基本休息"
    if entry is None:
        entry = table["generic"]
        base_en = "from the generic table (fallback: this exercise has no rest table)"
        base_zh = "這個動作沒有專用設定，用通用表（fallback）的"
    base = entry["base_sec"]
    r0, r1 = entry["range_sec"]

    vl_table = table["velocity_loss"]
    v_lo, v_hi = vl_table["valid_pct"]
    vl: float | None = None
    if velocity_loss_pct is None:
        en.append("No speed-loss data for this set.")
        zh.append("這組量不到速度衰退。")
    elif _number(velocity_loss_pct) and v_lo <= velocity_loss_pct <= v_hi:
        vl = float(velocity_loss_pct)
    else:
        numeric = _number(velocity_loss_pct)
        shown_en = f" ({_pct(velocity_loss_pct)}%)" if numeric else ""
        shown_zh = f"（{_pct(velocity_loss_pct)}%）" if numeric else ""
        en.append(
            f"Speed loss{shown_en} is outside {v_lo:g}–{v_hi:g}%; treated as no fatigue data."
        )
        zh.append(f"速度衰退{shown_zh}不在 {v_lo:g}–{v_hi:g}% 之間，當成沒有疲勞資料。")
    add = max(
        (s["add_sec"] for s in vl_table["steps"] if vl is not None and vl >= s["min_pct"]),
        default=0,
    )
    if vl is not None:
        if add:
            en.append(f"Speed dropped {_pct(vl)}% within the set: +{add} s.")
            zh.append(f"這組速度掉了 {_pct(vl)}%，多休息 {add} 秒。")
        else:
            en.append(f"Speed dropped {_pct(vl)}% within the set: no extra rest.")
            zh.append(f"這組速度掉了 {_pct(vl)}%，不用多休息。")

    mult = 1.0
    if _number(rest_multiplier) and rest_multiplier > 0:
        mult = float(rest_multiplier)
    else:
        en.append("Invalid rest multiplier; using 1.0.")
        zh.append("休息倍率不合法，用 1.0。")
    if mult != 1.0:
        en.append(f"× {mult:g} for your level ({level}).")
        zh.append(f"依你的程度（{LEVEL_ZH[level]}）乘 {mult:g}。")

    lo, hi = table["bounds_sec"]["min"], table["bounds_sec"]["max"]
    # 倍率極大時乘積會是 inf：先截在上限再多一格，四捨五入後再夾，不會溢位
    rounded = round_to(min((base + add) * mult, hi + table["round_to_sec"]), table["round_to_sec"])
    seconds = min(max(rounded, lo), hi)
    if seconds != rounded:
        en.append(f"Kept within {lo}–{hi} s.")
        zh.append(f"夾在 {lo}–{hi} 秒之間。")

    statuses = {entry["value_status"]}
    if add:
        statuses.add(vl_table["value_status"])
    if mult != 1.0:
        statuses.add(policy.PROPOSED)  # 倍率來自 policy 表，目前都是提案值
    if seconds != rounded:
        statuses.add(table["bounds_sec"]["value_status"])
    value_status = next(s for s in ("proposed", "calibrated", "source") if s in statuses)

    head_en = f"Rest {seconds} s. Base {base} s {base_en}; guideline range {r0:g}–{r1:g} s."
    head_zh = f"建議休息 {seconds} 秒。{base_zh} {base} 秒（指引範圍 {r0:g}–{r1:g} 秒）。"
    return {
        "seconds": seconds,
        "basis": {
            "level": level,
            "velocity_loss_pct": vl,
            "value_status": value_status,
            "source": entry["source"],
        },
        "reason": {"en": " ".join([head_en, *en]), "zh": "".join([head_zh, *zh])},
    }


# ---- 接 session 與 policy --------------------------------------------------------------


def check_session_id(session_id: Any) -> str:
    if not isinstance(session_id, str) or not SESSION_ID_RE.match(session_id):
        raise InvalidRequest(
            f"invalid session_id {session_id!r}（只收英數、底線、連字號，1–64 字）"
        )
    return session_id


def _provisional_session(session_id: str) -> dict:
    """ROY-675 合併前的暫時讀法：同一個檔（Vision 寫在 $GC_RUNS_DIR/sessions/）。"""
    path = load_settings().runs_dir / "sessions" / f"{session_id}.json"
    try:
        session = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SessionNotFound(f"session not found: {session_id}") from None
    except (OSError, ValueError) as e:
        raise StoredDataError(f"session {session_id} 讀不出來：{type(e).__name__}") from None
    if not isinstance(session, dict):
        raise StoredDataError(f"session {session_id} 壞掉（不是物件）")
    return session


def load_session(session_id: str) -> dict:
    """分析輸出：ROY-675 的 SessionStore；還沒合併時用 _provisional_session。"""
    check_session_id(session_id)
    try:
        from groundedcoach.store.sessions import NotFound, SessionStore
    except ModuleNotFoundError as e:
        if e.name != "groundedcoach.store.sessions":
            raise
        return _provisional_session(session_id)
    try:
        return SessionStore().get_session(session_id)
    except NotFound as e:
        raise SessionNotFound(str(e)) from None
    except GCError as e:  # 讀檔、影像檢查之類：存的資料有問題
        raise StoredDataError(str(e)) from None


def velocity_loss_of(session: dict) -> Any:
    """這組的速度衰退（D13 的 set_metrics.velocity_loss_pct）；沒有就是 None。"""
    metrics = session.get("set_metrics")
    return metrics.get("velocity_loss_pct") if isinstance(metrics, dict) else None


def rest_advice_for_session(
    session_id: str, user_id: str | None = None, *, table: dict | None = None
) -> dict:
    """合約 C1c 的 RestAdvice。擋：session_id、user_id 格式不對（InvalidRequest）；session
    不存在（SessionNotFound）；存的 session 讀不出來或沒有合法的動作 id（StoredDataError）。"""
    check_session_id(session_id)
    if user_id is not None and not policy.is_user_id(user_id):
        raise InvalidRequest(f"invalid user_id {user_id!r}（格式 {policy.USER_ID_PATTERN}）")
    session = load_session(session_id)
    try:
        exercise = policy.check_exercise(session.get("exercise"))
    except GCError:
        raise StoredDataError(f"session {session_id} 沒有合法的動作 id") from None
    if user_id is None:  # HTTP 端點只有 session_id：用 session 記的使用者
        owner = session.get("user_id")
        user_id = owner if policy.is_user_id(owner) else None
    if user_id is not None:
        pol = policy.get_policy(user_id, exercise)
        level, mult = pol["level"], pol["rest_multiplier"]
    else:  # 不知道是誰：當沒填背景（新手）
        pol_table = policy.load_table()
        level = pol_table["fallback_level"]
        mult = policy.level_values(level, table=pol_table)["rest_multiplier"]
    advice = compute_rest_advice(exercise, level, velocity_loss_of(session), mult, table=table)
    return {"session_id": session_id, **advice}


# ---- MCP 加掛點 -----------------------------------------------------------------------

SessionId = Annotated[str, Field(description="分析結果的代號")]


def register(server: Any) -> None:
    """session server 的加掛點（ROY-675 預先登記）：加 rest_advice（掛載後 session_rest_advice）。

    先讀一次兩張表：表壞掉時 server 啟動就失敗，不等到第一次呼叫。
    """
    load_table()
    policy.load_table()

    @server.tool(name="rest_advice", annotations=policy.READ_ONLY)
    def rest_advice_tool(session_id: SessionId, user_id: policy.UserId) -> dict:
        """Return how many seconds to rest after this set, with the basis (level, speed loss,
        source). Computed by the program from a cited table; never made up by a language model."""
        with policy.tool_errors():
            return rest_advice_for_session(session_id, user_id)
