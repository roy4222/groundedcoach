"""D14b 即時提示：只報重大錯誤；同一條連續 N 下才報，一組最多 M 則；每則帶規則編號與數值。

插槽（D14a，ROY-627；PM 12/11 定案）：每一下結束時 `on_rep(row, now=偵測時間) -> list[dict]`，
回傳的每一則是 `cue` 事件的內容（欄位名照 C1f；`seq`、`t`、`set`、`timing` 由引擎補）；
一組結束時 `on_set_end()` 回 `{"cues_suppressed": [...]}`，併進 `set_end` 事件（事後報告可以補講）。
每組建一個 `make_cue_policy(exercise, rules_doc=<gc://standards/rules/{exercise} 的內容>)`；
模組層級的 `on_rep`／`on_set_end` 給只呼叫 `cue_policy.on_rep(row)` 的引擎用（即時一次只有一場）。

觸發的規則依序過這些關，被擋就記原因：
  unknown_rule → not_major → view_mismatch → unobservable → below_min_hits → duplicate
  → set_limit → no_value → stale → 送出
- 重大：標準有 severity 欄就用（"major"），沒有就看 cue_defaults.json（只放規則編號）。
- 視角、可見度沿用每下資料的判定（row 的 view、rule_checks 的 unobservable；沒有 rule_checks
  時看 visible_joints），這裡不重算。
- 連續：上一下（算進次數的）也通過前四關觸發同一條；中間斷一下就從 1 算（Boss 12/10）。
- 沒有量到的數值、或數值沒越過門檻、或不知道單位，不說（no_value）；偵測太晚、
  now − t_end 超過 max_lag_sec 也不說（stale）。
  這兩種不佔名額，連續中的下一下再試。
- 提示文字是規則檔的中英訊息原文，不經 LLM。
- 第幾下（cue 的 rep、reps，cues_suppressed 的 reps）用這一組「算進次數的第幾下」，和 rep_counted
  的 count 同一套（C1f：提示只指已算到的下）；每下資料的 rep 含被退的那幾下，不能直接用。
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from groundedcoach.config import load_settings
from groundedcoach.counting.rep_table import OPS
from groundedcoach.errors import GCError
from groundedcoach.standards.loader import load_standards

DEFAULTS_PATH = Path(__file__).with_name("cue_defaults.json")
# C1f（contracts/src/live.ts）寫死的：reps 至少 2 個（CUE_MIN_STREAK）、一組最多 3 則（MAX_CUES_PER_SET）
CONTRACT_MIN_STREAK = 2
CONTRACT_MAX_CUES = 3
_ENV = {
    "max_cues_per_set": "GC_LIVE_MAX_CUES_PER_SET",
    "min_hits": "GC_LIVE_CUE_MIN_HITS",
    "max_lag_sec": "GC_LIVE_CUE_MAX_LAG_SEC",
}


@dataclass(frozen=True)
class CueSettings:
    max_cues_per_set: int = 3  # 一組最多幾則（Boss 12/10）
    min_hits: int = 2  # 同一條連續幾下才報（Boss 12/10）
    max_lag_sec: float = 1.5  # 一下結束後幾秒內還來得及說

    def __post_init__(self) -> None:
        bounds = {
            "max_cues_per_set": (1, CONTRACT_MAX_CUES),
            "min_hits": (CONTRACT_MIN_STREAK, None),
        }
        for name, (lo, hi) in bounds.items():
            v = getattr(self, name)
            ok = isinstance(v, int) and not isinstance(v, bool) and lo <= v <= (hi or v)
            if not ok:
                span = f"{lo}..{hi}" if hi else f">= {lo}"
                raise GCError(f"{_ENV[name]} must be an integer {span} (C1f contract), got {v!r}")
        if not (math.isfinite(self.max_lag_sec) and self.max_lag_sec > 0):
            raise GCError(f"{_ENV['max_lag_sec']} must be > 0 seconds, got {self.max_lag_sec!r}")


def load_cue_settings(env: Mapping[str, str] | None = None) -> CueSettings:
    """讀 env.d/D14b.env 的三個變數；沒設用預設，值不合法丟 GCError（不默默用預設）。"""
    env = os.environ if env is None else env
    d = CueSettings()

    def get(name: str, cast):
        raw = (env.get(_ENV[name]) or "").strip()
        if not raw:
            return getattr(d, name)
        try:
            return cast(raw)
        except ValueError:
            raise GCError(f"{_ENV[name]} must be a number, got {raw!r}") from None

    return CueSettings(
        get("max_cues_per_set", int), get("min_hits", int), get("max_lag_sec", float)
    )


def _defaults() -> dict:
    return json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def major_rules(exercise: str, rules_doc: dict) -> tuple[str, ...]:
    """重大規則的編號，照標準裡的順序（同一下有多條到門檻時，排前面的先報）。"""
    rules = rules_doc["rules"]
    sev = {r["rule_id"]: r.get("severity", r.get("extra", {}).get("severity")) for r in rules}
    if any(v is not None for v in sev.values()):
        return tuple(rid for rid, v in sev.items() if v == "major")
    listed = _defaults()["major"].get(exercise, [])
    return tuple(rid for rid in sev if rid in listed)


_SIDES = {"left": ("left",), "right": ("right",), "both": ("left", "right")}


def _as_dict(row: Any) -> dict:
    return row.to_dict() if hasattr(row, "to_dict") else dict(row)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _value(row: dict, feature: str):
    v = row.get(feature)
    return v if _num(v) else (row.get("metrics") or {}).get(feature)


class CuePolicy:
    """一組的提示狀態；`on_set_end()` 之後從頭算。"""

    def __init__(
        self,
        exercise: str,
        rules_doc: dict,
        *,
        settings: CueSettings | None = None,
        units: Mapping[str, str] | None = None,
    ):
        """units：特徵名 → C1f 的 Unit；沒給用 cue_defaults.json 的 units 表。"""
        if rules_doc.get("exercise", exercise) != exercise:
            raise GCError(f"rules_doc is for {rules_doc['exercise']!r}, not {exercise!r}")
        self.exercise = exercise
        self.settings = settings or load_cue_settings()
        self.rules = {r["rule_id"]: r for r in rules_doc["rules"]}
        self.major = major_rules(exercise, rules_doc)
        self.units = dict(_defaults()["units"] if units is None else units)
        self._reset()

    def _reset(self) -> None:
        self._count = 0  # 這一組算進次數的下數
        self._streak: dict[str, list[int]] = {}  # 上一下有效觸發的規則 → 連續的那幾下
        self._cued: set[str] = set()
        self._suppressed: dict[tuple[str, str], list[int]] = {}

    def _suppress(self, rule_id: str, reason: str, *reps: int) -> None:
        self._suppressed.setdefault((rule_id, reason), []).extend(reps)

    def _gate(self, rule_id: str, row: dict, check: dict | None) -> str | None:
        rule = self.rules.get(rule_id)
        if rule is None:
            return "unknown_rule"
        if rule_id not in self.major:
            return "not_major"
        if row.get("view") not in rule["applicable_views"]:
            return "view_mismatch"
        if check is not None and check["status"] == "unobservable":
            return (
                "view_mismatch" if check.get("reason") == "view_not_supported" else "unobservable"
            )
        sides = _SIDES.get(row.get("side"))
        if check is None and "visible_joints" in row and sides:
            seen = set(row["visible_joints"])
            if any(f"{s}_{j}" not in seen for s in sides for j in rule["required_joints"]):
                return "unobservable"
        return None

    def _evidence(self, rule: dict, row: dict, check: dict | None) -> dict | None:
        """觸發的那個條件（C1f 的 feature、op、threshold、value、unit）。

        缺數值、數值沒越過門檻（C1f 要求規則真的觸發）、或不知道單位，回 None。
        """
        alts = [(a["feature"], a["op"], a["value"]) for a in rule.get("extra", {}).get("or", [])]
        cond = None
        if check is not None and check["status"] == "flagged":
            by = check.get("triggered_by") or "primary"
            if by == "primary":
                cond = (check["feature"], check["op"], check["threshold"], check.get("value"))
            else:
                feat = by.removeprefix("or:")
                cond = next(((f, o, t, _value(row, f)) for f, o, t in alts if f == feat), None)
        else:
            for f, o, t in [(rule["feature"], rule["op"], rule["value"]), *alts]:
                v = _value(row, f)
                if _num(v) and OPS[o](v, t):
                    cond = (f, o, t, v)
                    break
        if cond is None or not _num(cond[3]) or not OPS[cond[1]](cond[3], cond[2]):
            return None
        f, o, t, v = cond
        unit = self.units.get(f)
        if unit is None:
            return None
        return {"feature": f, "op": o, "threshold": t, "value": v, "unit": unit}

    def on_rep(self, row: Any, *, now: float | None = None) -> list[dict]:
        """一下結束：回這一下要送的 cue 事件（多半是空的）。

        now＝引擎偵測到這一下完成的時間，和 row 的 t_end 同一個時鐘；沒給就不做 stale 檢查。
        """
        r = _as_dict(row)
        if r.get("exercise") != self.exercise:
            raise GCError(f"row exercise {r.get('exercise')!r} != policy {self.exercise!r}")
        if not r.get("counted", True):
            return []  # 沒算進次數的一下：不判斷，也不打斷連續
        self._count += 1
        rep = self._count
        checks = {c["rule_id"]: c for c in r.get("rule_checks") or []}
        flags = [f for f in r.get("flags") or [] if f != r.get("reject_reason")]
        flags += [rid for rid, c in checks.items() if c["status"] == "flagged"]
        streak: dict[str, list[int]] = {}
        for rid in dict.fromkeys(flags):
            if checks.get(rid, {}).get("status") == "ok":
                continue  # 每下資料說沒觸發
            reason = self._gate(rid, r, checks.get(rid))
            if reason:
                self._suppress(rid, reason, rep)
            else:
                streak[rid] = [*self._streak.get(rid, []), rep]
        self._flush_short(keep=streak)
        self._streak = streak
        cues: list[dict] = []
        s = self.settings
        for rid in sorted(streak, key=self.major.index):
            if len(streak[rid]) < s.min_hits:
                continue  # 還沒到門檻；斷掉時才記 below_min_hits
            rule = self.rules[rid]
            if rid in self._cued:
                reason = "duplicate"
            elif len(self._cued) >= s.max_cues_per_set:
                reason = "set_limit"
            elif (ev := self._evidence(rule, r, checks.get(rid))) is None:
                reason = "no_value"
            elif now is not None and now - r["t_end"] > s.max_lag_sec:
                reason = "stale"
            else:
                self._cued.add(rid)
                cues.append(self._cue(rule, rep, list(streak[rid]), ev))
                continue
            self._suppress(rid, reason, rep)
        return cues

    def _cue(self, rule: dict, rep: int, reps: list[int], ev: dict) -> dict:
        """C1f 的 cue 欄位（引擎補 seq、t、set、timing），加上 PM 12/11 同意的 rep、n_in_set。"""
        msg = rule["message"]
        return {
            "type": "cue",
            "reps": reps,
            "severity": "major",
            "rule_id": rule["rule_id"],
            **ev,
            "text": {"en": msg["en"], "zh": msg["zh"]},
            "rep": rep,
            "n_in_set": len(self._cued),
        }

    def _flush_short(self, keep: Mapping[str, list[int]]) -> None:
        """斷掉、而且沒到門檻的連續 → below_min_hits。"""
        for rid, reps in self._streak.items():
            if rid not in keep and len(reps) < self.settings.min_hits:
                self._suppress(rid, "below_min_hits", *reps)

    def on_set_end(self) -> dict:
        """這一組被擋下的提示（照第一次出現的那一下排）；之後狀態清空，下一組從頭算。"""
        self._flush_short(keep={})
        items = sorted(self._suppressed.items(), key=lambda kv: min(kv[1]))
        out = [{"rule_id": rid, "reason": why, "reps": sorted(reps)} for (rid, why), reps in items]
        self._reset()
        return {"cues_suppressed": out}


def make_cue_policy(
    exercise: str,
    *,
    rules_doc: dict | None = None,
    exercises_dir: Path | None = None,
    settings: CueSettings | None = None,
) -> CuePolicy:
    """rules_doc 是引擎在一組開始時經 MCP 讀的標準；沒給就從規則檔讀同一份內容。"""
    if rules_doc is None:
        root = exercises_dir if exercises_dir is not None else load_settings().exercises_dir
        rules_doc = load_standards(exercise, root).rules_doc()
    return CuePolicy(exercise, rules_doc, settings=settings)


_current: CuePolicy | None = None


def on_rep(row: Any, *, now: float | None = None) -> list[dict]:
    """模組層級的插槽：第一下時照 row 的動作建一個策略，`on_set_end()` 時清掉。"""
    global _current
    r = _as_dict(row)
    if _current is None or _current.exercise != r.get("exercise"):
        _current = make_cue_policy(r["exercise"])
    return _current.on_rep(r, now=now)


def on_set_end() -> dict:
    global _current
    out = _current.on_set_end() if _current is not None else {"cues_suppressed": []}
    _current = None
    return out
