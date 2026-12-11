"""D4 格式檢查：rules.json、questions.json 每一條缺什麼、錯什麼。

只檢查、不讀檔：回傳問題清單（空＝合法）。每則訊息都以「<動作>/<檔名>: <位置>(<id>)」開頭，
指得出是哪一條。格式說明見 docs/standards/README.md。

期中的 counting.rules.validate_exercise 照舊管計次設定（counter）；這裡只管規則、題目、出處。
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, get_args
from urllib.parse import urlsplit

from groundedcoach.counting.rep_table import OPS
from groundedcoach.schema import KEYPOINT_NAMES, VALUE_STATUS, View

ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

VIEWS = tuple(v for v in get_args(View) if v != "unknown")  # front、side、34
JOINTS = tuple(
    dict.fromkeys(n.removeprefix("left_").removeprefix("right_") for n in KEYPOINT_NAMES)
)
QUESTION_TYPES = ("noul", "choice", "score")  # OpenRouter Decisions API 的三種題型

RULE_FIELDS = (
    "id",
    "feature",
    "op",
    "value",
    "value_status",
    "source",  # 沒出處就擋下
    "source_read_at",
    "applicable_views",
    "required_view",  # 期中欄位：計次與 Verifier 讀它，必須和 applicable_views 一致
    "required_joints",
    "message",
)
QUESTION_FIELDS = (
    "id",
    "type",
    "instructions",
    "criteria",
    "maps_to_rule",
    "source",  # 沒出處就擋下
    "source_read_at",
    "applicable_views",
)


def validate_rules(data: Any, where: str, exercise: str) -> list[str]:
    """檢查一份 rules.json。`where` 是訊息開頭（例：bicep_curl/rules.json）。"""
    problems = _check_top(data, where, exercise, "rules_version", "form_checks")
    if problems or not isinstance(data, dict):
        return problems
    unobservable = data.get("unobservable", [])
    if not (isinstance(unobservable, list) and all(isinstance(u, str) for u in unobservable)):
        problems.append(f"{where}: unobservable must be a list of strings")
    seen: set[str] = set()
    for i, fc in enumerate(data["form_checks"]):
        tag = _tag(where, "form_checks", i, fc)
        if not isinstance(fc, dict):
            problems.append(f"{tag} must be an object")
            continue
        missing = [k for k in RULE_FIELDS if k not in fc]
        problems += [f"{tag}: missing {k}" for k in missing]
        out: list[str] = []
        _check_id(fc, seen, out)
        if "feature" in fc and not _nonempty_str(fc["feature"]):
            out.append("feature must be a non-empty string")
        if "op" in fc and fc["op"] not in OPS:
            out.append(f"op {fc['op']!r} not in {tuple(OPS)}")
        if "value" in fc and not _number(fc["value"]):
            out.append("value must be a number")
        if "value_status" in fc and fc["value_status"] not in VALUE_STATUS:
            out.append(f"value_status {fc['value_status']!r} not in {VALUE_STATUS}")
        _check_source(fc, out)
        views_ok = _check_list(fc, "applicable_views", VIEWS, "view", out)
        if views_ok and "required_view" in fc:
            rv = fc["required_view"]
            if not (
                isinstance(rv, list) and sorted(map(str, rv)) == sorted(fc["applicable_views"])
            ):
                out.append("required_view must equal applicable_views")
        _check_list(fc, "required_joints", JOINTS, "joint", out)
        if "message" in fc and not _message_ok(fc["message"]):
            out.append("message must have non-empty zh and en")
        problems += [f"{tag}: {p}" for p in out]
    return problems


def validate_questions(data: Any, where: str, exercise: str, rule_ids: set[str]) -> list[str]:
    """檢查一份 questions.json；`rule_ids` 是同一個動作 rules.json 裡的規則 id。"""
    problems = _check_top(data, where, exercise, "questions_version", "questions")
    if problems or not isinstance(data, dict):
        return problems
    seen: set[str] = set()
    for i, q in enumerate(data["questions"]):
        tag = _tag(where, "questions", i, q)
        if not isinstance(q, dict):
            problems.append(f"{tag} must be an object")
            continue
        problems += [f"{tag}: missing {k}" for k in QUESTION_FIELDS if k not in q]
        out: list[str] = []
        _check_id(q, seen, out)
        qtype = q.get("type")
        if "type" in q and qtype not in QUESTION_TYPES:
            out.append(f"type {qtype!r} not in {QUESTION_TYPES}")
        if "instructions" in q and not _nonempty_str(q["instructions"]):
            out.append("instructions must be a non-empty string")
        if "criteria" in q and qtype in QUESTION_TYPES:
            out += _criteria_problems(qtype, q["criteria"])
        if "maps_to_rule" in q:
            m = q["maps_to_rule"]
            if m is not None and not isinstance(m, str):
                out.append("maps_to_rule must be a rule id string or null")
            elif isinstance(m, str) and m not in rule_ids:
                out.append(f"maps_to_rule {m!r} is not a rule id in rules.json")
        _check_source(q, out)
        _check_list(q, "applicable_views", VIEWS, "view", out)
        problems += [f"{tag}: {p}" for p in out]
    return problems


# ---- 共用 ----


def _check_top(data: Any, where: str, exercise: str, version_key: str, list_key: str) -> list[str]:
    if not isinstance(data, dict):
        return [f"{where}: top level must be an object"]
    problems = [
        f"{where}: missing {k}" for k in ("exercise", version_key, list_key) if k not in data
    ]
    if "exercise" in data and data["exercise"] != exercise:
        problems.append(
            f"{where}: exercise {data['exercise']!r} does not match folder {exercise!r}"
        )
    if version_key in data and not isinstance(data[version_key], str):
        problems.append(f"{where}: {version_key} must be a string")
    if list_key in data and not isinstance(data[list_key], list):
        problems.append(f"{where}: {list_key} must be a list")
    return problems


def _tag(where: str, list_key: str, i: int, item: Any) -> str:
    ident = item.get("id", "?") if isinstance(item, dict) else "?"
    return f"{where}: {list_key}[{i}]({ident})"


def _check_id(item: dict[str, Any], seen: set[str], out: list[str]) -> None:
    if "id" not in item:
        return
    ident = item["id"]
    if not (isinstance(ident, str) and ID_RE.match(ident)):
        out.append(f"id must match {ID_RE.pattern}")
    elif ident in seen:
        out.append(f"duplicate id {ident!r}")
    else:
        seen.add(ident)


def _check_source(item: dict[str, Any], out: list[str]) -> None:
    """出處＝source（http(s) 網址）＋source_read_at（讀取日期）。"""
    if "source" in item and not _http_url(item["source"]):
        out.append("source must be an http(s) URL")
    if "source_read_at" in item and not _iso_date(item["source_read_at"]):
        out.append("source_read_at must be a date YYYY-MM-DD")


def _check_list(
    item: dict[str, Any], key: str, allowed: tuple[str, ...], what: str, out: list[str]
) -> bool:
    """非空、元素都在 allowed 裡、不重複。回傳是否合法。"""
    if key not in item:
        return False
    value = item[key]
    if not (isinstance(value, list) and value):
        out.append(f"{key} must be a non-empty list of {allowed}")
        return False
    bad = [v for v in value if v not in allowed]
    if bad:
        out.append(f"{key} has unknown {what} {bad[0]!r} (allowed {allowed})")
        return False
    if len(set(value)) != len(value):
        out.append(f"{key} has duplicates")
        return False
    return True


def _criteria_problems(qtype: str, criteria: Any) -> list[str]:
    """criteria 的形狀跟 OpenRouter Decisions API 的題型走。"""
    if qtype == "noul":
        ok = criteria is None or (
            isinstance(criteria, dict)
            and set(criteria) <= {"true", "false"}
            and all(v is None or _nonempty_str(v) for v in criteria.values())
        )
        return (
            [] if ok else ["criteria for noul must be null or an object with only true/false text"]
        )
    if qtype == "choice":
        if not (isinstance(criteria, dict) and len(criteria) >= 2):
            return ["criteria for choice must be an object with at least 2 options"]
        out = []
        for k, v in criteria.items():
            if not ID_RE.match(k):
                out.append(f"choice option {k!r} must match {ID_RE.pattern}")
            if not (v is None or _nonempty_str(v)):
                out.append(f"choice option {k!r} must be a string or null")
        return out
    # score：由低到高的等級
    ok = isinstance(criteria, list) and len(criteria) >= 2 and all(map(_nonempty_str, criteria))
    return [] if ok else ["criteria for score must be a list of at least 2 non-empty levels"]


def _nonempty_str(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _message_ok(msg: Any) -> bool:
    return isinstance(msg, dict) and _nonempty_str(msg.get("zh")) and _nonempty_str(msg.get("en"))


def _http_url(v: Any) -> bool:
    if not isinstance(v, str):
        return False
    parts = urlsplit(v)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _iso_date(v: Any) -> bool:
    if not (isinstance(v, str) and DATE_RE.match(v)):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True
