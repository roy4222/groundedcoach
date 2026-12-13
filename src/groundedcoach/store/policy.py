"""個人化策略（ROY-647 D5a3 步驟 1）：由使用者背景推出 policy，給報告與休息建議用。

背景只改這幾件事：報幾個錯（max_to_fix：新手 2、其他 3）、口吻（tone）、報到哪個嚴重度、
注意事項（有傷病時相關的提醒先列）、要優先報的關節、休息倍率。**不改任何規則門檻**
（12/10 決定 13：每個門檻都有出處）：表裡出現門檻類的鍵，載入時就報錯；輸出也沒有門檻。

  get_policy(user_id, exercise, lang=None) -> dict  合約 C1c 的 Policy（不多塞鍵）
  build_policy(user_id, exercise, profile)  同上，背景由呼叫端給（測試、休息建議用）
  load_table(path=None) -> dict             讀並檢查 policy_table.json；不合格丟 PolicyTableError
  register(server)                          ROY-675 的 profile server 預先登記的加掛點：
                                            加唯讀工具 get_policy（掛載後 profile_get_policy）

表（policy_table.json）的每條調整（每個程度、每種傷病、每句注意事項）都要有 basis：
出處網址，或 proposed（提案值）。輸出的 cautions[].basis 照合約寫來源（level:beginner、
injury:shoulder），不是表裡的 basis。

沒填背景（is_default）或程度不認得 → 用新手（表的 fallback_level），輸出 fallback: true。
caution 的文字照背景的 lang（en、zh），不認得的用 en；呼叫端帶 lang（例：Coach 照報告的語言，
ROY-759）就照它挑，表裡每句本來就有 en、zh 兩種。

背景從哪來：ROY-675 的 ProfileStore（還沒合併時先讀同一個檔
$GC_DATA_DIR/users/<user_id>/profile.json，沒有就當沒填過；ROY-675 合併後刪掉這段）。
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastmcp.exceptions import ToolError
from pydantic import Field

from groundedcoach.config import PACKAGE_DIR, load_settings
from groundedcoach.errors import GCError

TABLE_PATH = Path(__file__).with_name("policy_table.json")

USER_ID_PATTERN = r"^[a-z0-9_-]{3,64}$"  # 合約 C1c 的 user_id
EXERCISE_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"  # 合約的 Slug（動作 id）
_USER_ID_RE = re.compile(USER_ID_PATTERN)
_EXERCISE_RE = re.compile(EXERCISE_PATTERN)
_HTTP_URL_RE = re.compile(r"^https?://[^\s/]+\.\S+$")  # 合約 common.ts 的 HttpUrl

LEVELS = ("beginner", "intermediate", "advanced")
TONES = ("plain", "standard", "technical")
SEVERITIES = ("low", "medium", "high")
VALUE_STATUSES = ("source", "proposed", "calibrated")
JOINTS = ("nose", "eye", "ear", "shoulder", "elbow", "wrist", "hip", "knee", "ankle")  # 合約 Joint
LANGS = ("en", "zh")
MAX_TO_FIX_RANGE = (1, 3)  # 合約 Report 的 policy.max_to_fix 是 1–3
REST_MULTIPLIER_RANGE = (0.5, 2.0)  # 合約 Policy.rest_multiplier
PROPOSED = "proposed"

# 合約 C1c 的 Policy，照這個順序輸出
POLICY_FIELDS = (
    "user_id", "exercise", "level", "max_to_fix", "tone", "report_min_severity",
    "escalate_joints", "cautions", "rest_multiplier", "fallback", "value_status",
)  # fmt: skip

_TOP_KEYS = {"$comment", "sources", "value_status", "fallback_level", "levels", "injuries"}
_SOURCE_KEYS = {"url", "pubmed", "title", "quote", "accessed", "read_from"}
_SOURCE_REQUIRED = {"url", "title", "quote", "accessed"}
_LEVEL_KEYS = {
    "max_to_fix", "tone", "report_min_severity", "rest_multiplier", "cautions", "basis", "why",
}  # fmt: skip
_INJURY_KEYS = {"escalate_joints", "cautions", "basis", "why"}
_CAUTION_KEYS = {"exercises", "text", "basis", "why"}

NO_THRESHOLD = "背景不改規則門檻（12/10 決定 13）：表裡只能調報幾個錯、口吻、注意事項、休息倍率"
_THRESHOLD_WORDS = ("threshold", "rule", "form_check", "counter")
_THRESHOLD_KEYS = {"value", "values", "op", "feature", "min", "max", "limit"}
_UNIT_SUFFIXES = ("_deg", "_sec", "_pct", "_ratio", "_torso_len", "_deg_per_sec")


class PolicyTableError(GCError):
    """policy_table.json 寫錯：缺依據、多了鍵、出現門檻。訊息指出 JSON 路徑。"""


# ---- 表 -------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _rule_names() -> frozenset[str]:
    """各動作 rules.json 的規則 id 與 feature 名：表裡出現這些鍵就是想改門檻。"""
    names: set[str] = set()
    for path in sorted((PACKAGE_DIR / "exercises").glob("*/rules.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for check in data.get("form_checks") or []:
            if isinstance(check, dict):
                names.update(str(check[k]) for k in ("id", "feature") if check.get(k))
    return frozenset(names)


def _looks_like_threshold(key: str) -> bool:
    k = key.lower()
    return (
        k in _THRESHOLD_KEYS
        or any(w in k for w in _THRESHOLD_WORDS)
        or k.endswith(_UNIT_SUFFIXES)
        or k in _rule_names()
    )


def _check_keys(obj: Any, allowed: set[str], where: str, required: set[str]) -> dict:
    if not isinstance(obj, dict):
        raise PolicyTableError(f"{where}: 要是物件，拿到 {type(obj).__name__}")
    for key in obj:
        if key in allowed:
            continue
        if _looks_like_threshold(str(key)):
            raise PolicyTableError(f"{where}.{key}: {NO_THRESHOLD}")
        raise PolicyTableError(f"{where}: 不認得的鍵 {key!r}（可用：{', '.join(sorted(allowed))}）")
    missing = sorted(required - obj.keys())
    if missing:
        raise PolicyTableError(f"{where}: 缺 {', '.join(missing)}")
    return obj


def check_sources(sources: Any, where: str, error: type[GCError]) -> set[str]:
    """出處清單：每筆要有 http(s) 網址、標題、原文（非空字串陣列）、讀取日期；回網址的集合。

    policy 表與休息表共用（error 是各自的例外類別）。表裡用到的出處網址都要列在這裡，
    才不會出現「依據是自己編的網址」。
    """
    if not isinstance(sources, list):
        raise error(f"{where}: 要是陣列")
    urls: set[str] = set()
    for i, src in enumerate(sources):
        at = f"{where}[{i}]"
        if not isinstance(src, dict):
            raise error(f"{at}: 要是物件")
        extra = sorted(set(src) - _SOURCE_KEYS)
        missing = sorted(_SOURCE_REQUIRED - set(src))
        if extra or missing:
            raise error(f"{at}: 多了 {extra}、少了 {missing}")
        if not isinstance(src["url"], str) or not _HTTP_URL_RE.match(src["url"]):
            raise error(f"{at}.url: 要是 http(s) 網址")
        quote = src["quote"]
        if not (isinstance(quote, list) and quote and all(isinstance(q, str) and q for q in quote)):
            raise error(f"{at}.quote: 要附原文（非空字串陣列）")
        for key in sorted(set(src) - {"url", "quote"}):
            if not isinstance(src[key], str) or not src[key].strip():
                raise error(f"{at}.{key}: 要是字串")
        urls.add(src["url"])
    return urls


def check_text(obj: dict, key: str, where: str, error: type[GCError]) -> None:
    """說明類的欄位（why、$comment）有寫就要是非空字串：不能拿它藏物件（例：門檻）。"""
    if key in obj and not (isinstance(obj[key], str) and obj[key].strip()):
        raise error(f"{where}.{key}: 要是字串，拿到 {type(obj[key]).__name__}")


def _check_basis(entry: dict, where: str, urls: set[str]) -> None:
    check_text(entry, "why", where, PolicyTableError)
    basis = entry.get("basis")
    if basis == PROPOSED:
        return
    if isinstance(basis, str) and _HTTP_URL_RE.match(basis):
        if basis in urls:
            return
        raise PolicyTableError(f"{where}.basis: {basis!r} 沒有列在 sources（要附原文）")
    raise PolicyTableError(
        f"{where}.basis: 每條調整都要有依據：出處網址或 proposed，拿到 {basis!r}"
    )


def _check_choice(value: Any, choices: tuple[str, ...], where: str) -> None:
    if value not in choices:
        raise PolicyTableError(f"{where}: 要是 {'、'.join(choices)} 之一，拿到 {value!r}")


def _check_cautions(cautions: Any, where: str, urls: set[str]) -> None:
    if not isinstance(cautions, list):
        raise PolicyTableError(f"{where}: 要是陣列")
    for i, c in enumerate(cautions):
        at = f"{where}[{i}]"
        _check_keys(c, _CAUTION_KEYS, at, {"exercises", "text"})
        _check_basis(c, at, urls)
        ex = c["exercises"]
        if ex != "*" and not (
            isinstance(ex, list)
            and ex
            and all(isinstance(e, str) and _EXERCISE_RE.match(e) for e in ex)
        ):
            raise PolicyTableError(f'{at}.exercises: 要是 "*" 或動作 id 的陣列')
        text = _check_keys(c["text"], set(LANGS), f"{at}.text", set(LANGS))
        if not all(isinstance(t, str) and t.strip() for t in text.values()):
            raise PolicyTableError(f"{at}.text: en、zh 都要是非空字串")


def _check_level(entry: Any, where: str, urls: set[str]) -> None:
    _check_keys(entry, _LEVEL_KEYS, where, _LEVEL_KEYS - {"why", "basis"})
    _check_basis(entry, where, urls)
    n = entry["max_to_fix"]
    lo, hi = MAX_TO_FIX_RANGE
    if isinstance(n, bool) or not isinstance(n, int) or not lo <= n <= hi:
        raise PolicyTableError(f"{where}.max_to_fix: 要是 {lo}–{hi} 的整數，拿到 {n!r}")
    _check_choice(entry["tone"], TONES, f"{where}.tone")
    _check_choice(entry["report_min_severity"], SEVERITIES, f"{where}.report_min_severity")
    m = entry["rest_multiplier"]
    lo_m, hi_m = REST_MULTIPLIER_RANGE
    if isinstance(m, bool) or not isinstance(m, int | float) or not lo_m <= m <= hi_m:
        raise PolicyTableError(f"{where}.rest_multiplier: 要是 {lo_m}–{hi_m} 的數字，拿到 {m!r}")
    _check_cautions(entry["cautions"], f"{where}.cautions", urls)


def _check_injury(entry: Any, where: str, urls: set[str]) -> None:
    _check_keys(entry, _INJURY_KEYS, where, _INJURY_KEYS - {"why", "basis"})
    _check_basis(entry, where, urls)
    joints = entry["escalate_joints"]
    if not isinstance(joints, list):
        raise PolicyTableError(f"{where}.escalate_joints: 要是陣列")
    for j in joints:
        _check_choice(j, JOINTS, f"{where}.escalate_joints")
    _check_cautions(entry["cautions"], f"{where}.cautions", urls)


def check_table(raw: Any) -> dict:
    """檢查整張表；合格就原樣回傳，不合格丟 PolicyTableError（訊息帶 JSON 路徑）。"""
    table = _check_keys(raw, _TOP_KEYS, "$", _TOP_KEYS - {"$comment"})
    check_text(table, "$comment", "$", PolicyTableError)
    urls = check_sources(table["sources"], "$.sources", PolicyTableError)
    _check_choice(table["value_status"], VALUE_STATUSES, "$.value_status")
    levels = _check_keys(table["levels"], set(LEVELS), "$.levels", set(LEVELS))
    for level, entry in levels.items():
        _check_level(entry, f"$.levels.{level}", urls)
    _check_choice(table["fallback_level"], LEVELS, "$.fallback_level")
    injuries = table["injuries"]
    if not isinstance(injuries, dict):
        raise PolicyTableError("$.injuries: 要是物件")
    for area, entry in injuries.items():
        if not _EXERCISE_RE.match(str(area)):  # 傷病部位和動作 id 一樣是小寫英數底線
            raise PolicyTableError(f"$.injuries: 部位名 {area!r} 要是小寫英數與底線")
        _check_injury(entry, f"$.injuries.{area}", urls)
    return table


@lru_cache(maxsize=8)
def _load(path: str) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise PolicyTableError(f"讀不到 policy 表 {path}：{e.strerror}") from None
    except ValueError as e:
        raise PolicyTableError(f"policy 表不是合法 JSON：{e}") from None
    return check_table(raw)


def load_table(path: Path | str | None = None) -> dict:
    """讀並檢查表（同一個路徑只讀一次）。回傳的 dict 不要改。"""
    return _load(str(Path(path) if path is not None else TABLE_PATH))


def level_values(level: str, *, table: dict | None = None) -> dict:
    """某個程度的設定（max_to_fix、tone、rest_multiplier…）；不認得的程度用 fallback_level。"""
    table = table or load_table()
    return table["levels"].get(level) or table["levels"][table["fallback_level"]]


# ---- policy ---------------------------------------------------------------------------


def is_user_id(value: Any) -> bool:
    return isinstance(value, str) and _USER_ID_RE.match(value) is not None


def check_user_id(user_id: Any) -> str:
    if not is_user_id(user_id):
        raise GCError(f"invalid user_id {user_id!r}（格式 {USER_ID_PATTERN}）")
    return user_id


def check_exercise(exercise: Any) -> str:
    if not isinstance(exercise, str) or not _EXERCISE_RE.match(exercise):
        raise GCError(f"invalid exercise {exercise!r}（小寫英數與底線、英文開頭）")
    return exercise


def _applies(caution: dict, exercise: str) -> bool:
    return caution["exercises"] == "*" or exercise in caution["exercises"]


def check_lang(lang: Any) -> str | None:
    """選填的 lang：None 或 en、zh；其他擋（GCError）。"""
    if lang is not None and lang not in LANGS:
        raise GCError(f"invalid lang {lang!r}（要是 {'、'.join(LANGS)}）")
    return lang


def build_policy(
    user_id: str,
    exercise: str,
    profile: dict,
    *,
    table: dict | None = None,
    lang: str | None = None,
) -> dict:
    """由背景（合約 UserProfile 的 level、injuries、lang、is_default）推出 Policy。

    lang：提醒句的語言；沒給照背景的 lang（不認得的用 en）。其他欄位和 lang 無關。
    """
    table = table or load_table()
    raw_level = profile.get("level")
    known = isinstance(raw_level, str) and raw_level in table["levels"]
    level = raw_level if known else table["fallback_level"]
    values = table["levels"][level]
    lang = check_lang(lang) or (profile.get("lang") if profile.get("lang") in LANGS else "en")

    cautions: list[dict] = []
    joints: list[str] = []

    def add(entries: list[dict], basis: str) -> None:
        for c in entries:
            text = c["text"][lang]
            if _applies(c, exercise) and all(x["text"] != text for x in cautions):
                cautions.append({"text": text, "basis": basis})

    # 傷病的提醒先列（相關的錯優先報），程度的提醒接在後面
    for injury in profile.get("injuries") or []:
        area = injury.get("area") if isinstance(injury, dict) else None
        entry = table["injuries"].get(area) if isinstance(area, str) else None
        if entry is None:
            continue
        joints.extend(j for j in entry["escalate_joints"] if j not in joints)
        add(entry["cautions"], f"injury:{area}")
    add(values["cautions"], f"level:{level}")

    return {  # 鍵與順序照合約（POLICY_FIELDS）；改欄位要開合約變更
        "user_id": user_id,
        "exercise": exercise,
        "level": level,
        "max_to_fix": values["max_to_fix"],
        "tone": values["tone"],
        "report_min_severity": values["report_min_severity"],
        "escalate_joints": joints,
        "cautions": cautions,
        "rest_multiplier": float(values["rest_multiplier"]),
        "fallback": bool(profile.get("is_default")) or not known,
        "value_status": table["value_status"],
    }


def _provisional_profile(user_id: str) -> dict:
    """ROY-675 合併前的暫時讀法：同一個檔，沒有就當沒填過（新手、無傷病、is_default）。"""
    settings = load_settings()
    path = settings.data_dir / "users" / user_id / "profile.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"level": "beginner", "injuries": [], "lang": settings.lang, "is_default": True}
    except (OSError, ValueError) as e:
        raise GCError(f"{user_id} 的背景讀不出來：{type(e).__name__}") from None
    if not isinstance(saved, dict):
        raise GCError(f"{user_id} 的背景壞掉（不是物件）")
    return saved


def load_profile(user_id: str) -> dict:
    """使用者背景：ROY-675 的 ProfileStore；還沒合併時用 _provisional_profile。"""
    check_user_id(user_id)
    try:
        from groundedcoach.store.profiles import ProfileStore
    except ModuleNotFoundError as e:
        if e.name != "groundedcoach.store.profiles":
            raise
        return _provisional_profile(user_id)
    return ProfileStore().get(user_id)


def get_policy(
    user_id: str, exercise: str, *, table: dict | None = None, lang: str | None = None
) -> dict:
    """這位使用者做這個動作的 Policy（合約 C1c）。擋：user_id、exercise、lang 格式不對（GCError）。

    lang 沒給：提醒句照背景的語言（和以前一樣）；給了照它。
    """
    check_user_id(user_id)
    check_exercise(exercise)
    check_lang(lang)
    return build_policy(user_id, exercise, load_profile(user_id), table=table, lang=lang)


# ---- MCP 加掛點 -----------------------------------------------------------------------

READ_ONLY = {"readOnlyHint": True}
UserId = Annotated[str, Field(description="使用者代號", pattern=USER_ID_PATTERN)]
Exercise = Annotated[str, Field(description="動作 id", pattern=EXERCISE_PATTERN)]
Lang = Annotated[
    str | None,
    Field(description="提醒句的語言：en 或 zh；不給照背景的 lang", pattern=r"^(en|zh)$"),
]


@contextlib.contextmanager
def tool_errors() -> Iterator[None]:
    """GCError → ToolError：client 拿到 is_error 與一行原因，server 照常服務下一個呼叫。"""
    try:
        yield
    except GCError as e:
        raise ToolError(str(e)) from None


def register(server: Any) -> None:
    """profile server 的加掛點（ROY-675 預先登記）：加 get_policy（掛載後 profile_get_policy）。

    先讀一次表：表壞掉（缺依據、出現門檻）時 server 啟動就失敗，不等到第一次呼叫。
    """
    load_table()

    @server.tool(name="get_policy", annotations=READ_ONLY)
    def get_policy_tool(user_id: UserId, exercise: Exercise, lang: Lang = None) -> dict:
        """Return the personal policy for this user and exercise: how many fixes to report,
        tone, cautions, joints to escalate and rest multiplier. Never changes rule thresholds.
        lang (en or zh, optional) picks the language of the cautions; without it they follow
        the user's profile language."""
        with tool_errors():
            return get_policy(user_id, exercise, lang=lang)
