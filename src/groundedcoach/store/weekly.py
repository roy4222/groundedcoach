"""每週彙總（ROY-667 D5b1）。MCP 的 session_weekly_stats 和 GET /api/users/{user_id}/weekly
都叫 session_weekly_stats()；只讀，不寫任何檔。

格式照合約 C1c 的 WeeklyStats（contracts/src/weekly_stats.ts），不多塞鍵：
  {"user_id", "weeks": [{"week_start", "sessions", "sets", "reps", "top_errors": [{"rule_id", "count"}],
                         "metrics": {"tempo_eccentric_sec", "lr_diff_deg"}}]}   週舊到新

名詞（12/10 決定 8）：一支影片＝一組＝一個 session 檔；同一天的多組＝一次訓練。
  sessions    這週練了幾次（有練的天數；同一天的多組算一次）
  sets        這週的組數（存過報告的組）
  reps        這週計入的總下數（每組 reps_counted 加總）
  top_errors  報告逐下檢查清單裡 outcome 是 fix 的列，照規則加總；多到少取前 3，同數照 rule_id
  metrics     D13 的每下指標（session 的 reps[].metrics），這週計入的每一下取平均、四捨五入到
              小數 2 位；D13 還沒產生這些鍵時是 null

資料（D5a 的儲存層）：使用者索引 → 哪幾組、哪天、幾下；報告 → 錯誤；session → 指標。
訓練日是 created_at 照它自己時區的日期（和 session_list 的 workout_date 同一個算法）。週一開始。
範圍：今天所在的那週往回共 weeks 週，沒練的週也列（全 0）；這位使用者完全沒有資料回 weeks: []。
「今天」是伺服器的日期，但最新一組的日期比它晚一天時（伺服器在 UTC、使用者在 +08:00 的週一早上）用後者。
"""

from __future__ import annotations

import math
from collections import Counter
from datetime import date, timedelta
from typing import Annotated, Any

from fastmcp.exceptions import ToolError
from pydantic import Field

from groundedcoach.errors import GCError
from groundedcoach.schema.profile import USER_ID_PATTERN
from groundedcoach.store.json_store import JsonStore
from groundedcoach.store.sessions import INDEX_KEY, NotFound, SessionStore, check_user_id
from groundedcoach.store.settings import StoreSettings, load_store_settings

DEFAULT_WEEKS = 4
MAX_WEEKS = 52  # 一年；再多前端也畫不下
TOP_ERRORS = 3
METRIC_KEYS = ("tempo_eccentric_sec", "lr_diff_deg")  # D13 的指標名（合約 Week.metrics）


def check_weeks(weeks: Any) -> int:
    if weeks is None:
        return DEFAULT_WEEKS
    if isinstance(weeks, bool) or not isinstance(weeks, int) or not 1 <= weeks <= MAX_WEEKS:
        raise GCError(f"weeks must be an integer from 1 to {MAX_WEEKS}, got {weeks!r}")
    return weeks


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def workout_date(created_at: Any) -> date | None:
    """created_at 照它自己時區的日期；壞掉的回 None（排不進任何一週）。"""
    if not isinstance(created_at, str):
        return None
    try:
        return date.fromisoformat(created_at[:10])
    except ValueError:
        return None


def _users_today(rows: list[dict]) -> date:
    """週的範圍要跟著使用者的日期。created_at 帶使用者的時區，伺服器（例 UTC）可能還在前一天：
    最新一組的日期比伺服器的今天晚，就用它，但最多晚一天（時區差不到一天；更晚的當成時鐘錯，不跟）。"""
    server_today = date.today()
    newest = max(
        (d for d in (workout_date(r.get("created_at")) for r in rows) if d), default=server_today
    )
    return min(max(server_today, newest), server_today + timedelta(days=1))


def _index_rows(settings: StoreSettings, user_id: str) -> list[dict]:
    rows = JsonStore(settings.users_dir / user_id, lock_timeout=settings.lock_timeout).read(
        INDEX_KEY, []
    )
    if not isinstance(rows, list):
        raise GCError(f"{user_id} 的索引壞掉（不是陣列）")
    return [r for r in rows if isinstance(r, dict)]


def _fix_counts(report: dict) -> Counter[str]:
    counts: Counter[str] = Counter()
    for rep in report.get("reps") or []:
        for check in (rep.get("checks") or []) if isinstance(rep, dict) else []:
            if isinstance(check, dict) and check.get("outcome") == "fix" and check.get("rule_id"):
                counts[str(check["rule_id"])] += 1
    return counts


def _metric_values(session: dict) -> dict[str, list[float]]:
    values: dict[str, list[float]] = {k: [] for k in METRIC_KEYS}
    for rep in session.get("reps") or []:
        if not isinstance(rep, dict) or rep.get("counted") is False:
            continue
        raw = rep.get("metrics")
        metrics = raw if isinstance(raw, dict) else {}
        for k in METRIC_KEYS:
            v = metrics.get(k)
            # NaN、Infinity 不算（JSON 回應放不下，平均也沒意義）
            if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v):
                values[k].append(float(v))
    return values


def _empty_week(start: date) -> dict:
    return {
        "week_start": start.isoformat(),
        "sessions": 0,
        "sets": 0,
        "reps": 0,
        "top_errors": [],
        "metrics": dict.fromkeys(METRIC_KEYS),
    }


def session_weekly_stats(
    user_id: str,
    weeks: int | None = None,
    *,
    today: date | None = None,
    settings: StoreSettings | None = None,
) -> dict:
    """這位使用者最近 weeks 週（含今天這週）的每週彙總，週舊到新。

    擋（GCError）：user_id 不合 ^[a-z0-9_-]{3,64}$、weeks 不是 1–52 的整數。
    不存在的使用者不是錯誤：回 weeks: []。
    """
    check_user_id(user_id)
    n = check_weeks(weeks)
    settings = settings or load_store_settings()
    rows = _index_rows(settings, user_id)
    if not rows:
        return {"user_id": user_id, "weeks": []}

    last = monday(today or _users_today(rows))
    starts = [last - timedelta(weeks=n - 1 - i) for i in range(n)]
    out = {s: _empty_week(s) for s in starts}
    days: dict[date, set[date]] = {s: set() for s in starts}
    errors: dict[date, Counter[str]] = {s: Counter() for s in starts}
    metrics: dict[date, dict[str, list[float]]] = {s: {k: [] for k in METRIC_KEYS} for s in starts}

    store = SessionStore(settings)
    for row in rows:
        day = workout_date(row.get("created_at"))
        if day is None or monday(day) not in out:
            continue
        start = monday(day)
        week = out[start]
        days[start].add(day)
        week["sets"] += 1
        reps = row.get("reps_counted")
        week["reps"] += reps if isinstance(reps, int) and not isinstance(reps, bool) else 0
        session_id = str(row.get("session_id") or "")  # 沒有或格式不對 → 儲存層回 NotFound
        try:
            errors[start].update(_fix_counts(store.get_report(session_id)))
        except NotFound:
            pass  # 索引有、報告不在：這組只算組數與下數
        try:
            for k, vs in _metric_values(store.get_session(session_id)).items():
                metrics[start][k].extend(vs)
        except NotFound:
            pass  # 分析輸出不在（例：只有報告的示範資料）：沒有指標

    for start, week in out.items():
        week["sessions"] = len(days[start])
        ranked = sorted(errors[start].items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_ERRORS]
        week["top_errors"] = [{"rule_id": r, "count": c} for r, c in ranked]
        week["metrics"] = {
            k: round(sum(vs) / len(vs), 2) if vs else None for k, vs in metrics[start].items()
        }
    return {"user_id": user_id, "weeks": list(out.values())}


# ---- MCP：session namespace 預先登記的加掛點（mcp/servers/session.py 的 PLUGINS） -------------


def register(server: Any) -> None:
    """在 session 子 server 加 weekly_stats（掛載後是 session_weekly_stats），唯讀。

    Field 等型別要在模組層 import：這個檔有 from __future__ import annotations，
    fastmcp 用模組的 globals 解析參數的型別。
    """

    @server.tool(name="weekly_stats", annotations={"readOnlyHint": True})
    def weekly_stats(
        user_id: Annotated[str, Field(description="使用者代號", pattern=USER_ID_PATTERN)],
        weeks: Annotated[
            int | None,
            Field(description=f"往回幾週（含這週）；不給是 {DEFAULT_WEEKS}", ge=1, le=MAX_WEEKS),
        ] = None,
    ) -> dict:
        """Weekly summary of a user's training (read-only): days trained, sets, reps,
        top 3 flagged rules, and average D13 metrics per week, oldest week first."""
        try:
            return session_weekly_stats(user_id, weeks)
        except GCError as e:
            raise ToolError(str(e)) from None
