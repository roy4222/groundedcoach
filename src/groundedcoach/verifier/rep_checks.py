"""D6b5 逐下檢查清單（ROY-690）：報告的 reps[]，每一下 × 每條規則一列（合約 report.ts 的 CheckRow）。

- rule：那一下的 rule_checks（D2d）；那一下沒有這條規則的 rule_checks 時，照 flags 與視角補。
- 只算計入的下（counted），照第幾下排；每下的列照規則檔的順序。
"""

from __future__ import annotations

import re
from typing import Any

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def build_rep_checks(
    session: dict,
    rules: Any,
    judge_results: Any,
    *,
    questions: Any = None,
) -> list[dict]:
    """回合約的 reps[]：每一下 {rep, status, n_issues, checks}。"""
    _, form_checks = normalize_rules(rules)
    keyframes = _keyframes_by_rep(session)
    units = _metric_units(session)
    out = []
    for row in _counted_reps(session):
        rep = row["rep"]
        checks = [_check_row(rep, row, fc, keyframes.get(rep, []), units) for fc in form_checks]
        out.append(
            {
                "rep": rep,
                "status": rep_status(checks),
                "n_issues": sum(c["outcome"] == "fix" for c in checks),
                "checks": checks,
            }
        )
    return out


def rep_status(checks: list[dict]) -> str:
    if any(c["outcome"] == "fix" for c in checks):
        return "fix"
    if any(c["outcome"] == "undecidable" for c in checks):
        return "undecidable"
    return "ok"


def _check_row(rep: int, row: dict, fc: dict, keyframes: list[str], units: dict) -> dict:
    rc = _rule_check(row, fc)
    rule = _rule_part(row, fc, rc, units)
    flagged = rule["flagged"]
    outcome = "undecidable" if flagged is None else "fix" if flagged else "ok"
    return {
        "check_id": f"r{rep}:{fc['id']}",
        "rep": rep,
        "rule_id": fc["id"],
        "label": _label(fc),
        "rule": rule,
        "model": None,
        "cross_check": {"status": "no_model_result", "reason_code": None, "can_say": True},
        "outcome": outcome,
        "source": _source(fc),
        "keyframes": list(keyframes),
    }


# ---- 規則一方 -----------------------------------------------------------------------------


def _rule_check(row: dict, fc: dict) -> dict | None:
    checks = row.get("rule_checks")
    if not isinstance(checks, list):
        return None
    return next(
        (c for c in checks if isinstance(c, dict) and c.get("rule_id") == fc["id"]),
        None,
    )


def _num(x: Any) -> float | None:
    return x if isinstance(x, int | float) and not isinstance(x, bool) else None


def _rule_part(row: dict, fc: dict, rc: dict | None, units: dict[str, str]) -> dict:
    if rc is not None:
        status = rc.get("status")
        flagged = {"flagged": True, "ok": False}.get(status)
        feature = rc.get("feature") or fc["feature"]
        value = _num(rc.get("value"))
        null_reason = rc.get("reason") if flagged is None else None
        op, threshold = rc.get("op") or fc["op"], rc.get("threshold", fc["value"])
    else:  # 沒有 rule_checks（D2d 之前的 session）：看 flags 與規則要的視角
        feature, op, threshold = fc["feature"], fc["op"], fc["value"]
        views = fc.get("required_view") or []
        visible = not views or row.get("view") in views
        flagged = (fc["id"] in (row.get("flags") or [])) if visible else None
        value = _num(row.get(feature)) if visible else None
        null_reason = None if visible else "view_not_supported"
    return {
        "feature": feature,
        "op": op,
        "threshold": threshold,
        "value": value,
        "unit": _unit(fc, feature, units),
        "value_status": fc.get("value_status"),
        "flagged": flagged,
        "null_reason": null_reason if flagged is None else None,
    }


def _label(fc: dict) -> str:
    label = fc.get("label")
    if isinstance(label, dict):
        label = label.get("en")
    if isinstance(label, str) and label.strip():
        return label
    return fc["id"].replace("_", " ").capitalize()


def _source(fc: dict) -> dict | None:
    """出處：規則檔的網址與讀取日期（D4 的 source_read_at）。缺日期時是 null，不編日期。"""
    src = fc.get("source")
    if isinstance(src, dict):
        url, accessed = src.get("url"), src.get("read_at")
    else:
        url, accessed = src, fc.get("source_read_at")
    if not (isinstance(url, str) and url and isinstance(accessed, str) and _DATE.match(accessed)):
        return None
    title = fc.get("source_title")
    return {"title": title if isinstance(title, str) and title else url, "url": url, "accessed": accessed}


_UNITS = ("deg", "sec", "deg_per_sec", "pct", "pct_of_first_rep", "torso_len", "count", "ratio")


def _unit(fc: dict, feature: str, metric_units: dict[str, str]) -> str:
    """規則檔有 unit 就用；其次 session 的 metrics_meta；都沒有就照特徵名推（規則檔還沒寫單位）。"""
    for unit in (fc.get("unit"), metric_units.get(feature)):
        if unit in _UNITS:
            return unit
    parts = set(feature.split("_"))
    if "sec" in parts:
        return "deg_per_sec" if "deg" in parts else "sec"
    if "velocity" in parts:
        return "deg_per_sec"
    for key, unit in (("norm", "torso_len"), ("ratio", "ratio"), ("pct", "pct"), ("count", "count")):
        if key in parts:
            return unit
    if parts & {"deg", "angle", "knee", "elbow", "tilt"}:
        return "deg"
    return "ratio"


# ---- session 與規則檔 ---------------------------------------------------------------------


def _counted_reps(session: dict) -> list[dict]:
    reps = session.get("reps") if isinstance(session, dict) else None
    if not isinstance(reps, list):
        raise GCError("session has no reps list")
    rows = [r for r in reps if isinstance(r, dict) and r.get("counted") is True]
    return sorted(rows, key=lambda r: r["rep"])


def _keyframes_by_rep(session: dict) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for k in session.get("keyframes") or []:
        if isinstance(k, dict) and isinstance(k.get("id"), str):
            out.setdefault(k.get("rep"), []).append(k["id"])
    return out


def _metric_units(session: dict) -> dict[str, str]:
    return {
        m["key"]: m["unit"]
        for m in session.get("metrics_meta") or []
        if isinstance(m, dict) and isinstance(m.get("key"), str)
    }


def _from_standards(r: dict) -> dict:
    """standards 的 rules 文件（gc://standards/rules/{exercise}）一條 → rules.json 的 form_check。"""
    extra = r.get("extra") if isinstance(r.get("extra"), dict) else {}
    return {
        **extra,
        "id": r["rule_id"],
        "feature": r["feature"],
        "op": r["op"],
        "value": r["value"],
        "value_status": r.get("value_status"),
        "required_view": list(r.get("applicable_views") or r.get("required_view") or []),
        "required_joints": list(r.get("required_joints") or []),
        "message": r.get("message"),
        "source": r.get("source"),
    }


def normalize_rules(rules: Any) -> tuple[ExerciseRules, list[dict]]:
    """認三種規則：ExerciseRules、rules.json 的內容、standards 的 rules 文件。"""
    if isinstance(rules, ExerciseRules):
        return rules, list(rules.form_checks)
    if isinstance(rules, dict) and isinstance(rules.get("form_checks"), list):
        fcs = [fc for fc in rules["form_checks"] if isinstance(fc, dict)]
    elif isinstance(rules, dict) and isinstance(rules.get("rules"), list):
        fcs = [_from_standards(r) for r in rules["rules"] if isinstance(r, dict)]
    else:
        raise GCError("rules must be ExerciseRules, a rules.json object or a standards rules doc")
    obj = ExerciseRules(
        exercise=str(rules.get("exercise") or ""),
        rules_version=str(rules.get("rules_version") or ""),
        counter=dict(rules.get("counter") or {}),
        form_checks=fcs,
        unobservable=list(rules.get("unobservable") or []),
    )
    return obj, fcs
