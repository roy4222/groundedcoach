"""每週彙總（ROY-667 D5b1）：6 組的小樣本，每個數字都和手算的對過，不只看格式。

樣本（使用者 weekly_user，今天 2026-12-11 週四，weeks=4 → 11/16、11/23、11/30、12/07 四週）：

  組  created_at（+08:00）   下數  報告裡 outcome=fix 的列
  A   11/17 20:00            8     upper_arm_swing×3、trunk_swing×1
  B   11/17 20:05            7     upper_arm_swing×2
  C   11/19 19:00            10    eccentric_fast×4、trunk_swing×1
  D   12/01 07:00            12    trunk_swing×2、upper_arm_swing×2、eccentric_fast×1、elbow_flare×1
                                   （session 另有 1 下沒計入，它的指標不能算進平均）
  E   12/07 00:10            6     （沒有）  ← 當地週一凌晨；換成 UTC 是週日，要算在 12/07 那週
  F   12/10 21:00            9     upper_arm_swing×1

手算：
  11/16 週：練 2 天（11/17、11/19）、3 組、8+7+10=25 下；錯誤 upper 3+2=5、eccentric 4、trunk 1+1=2
  11/23 週：沒練，全 0
  11/30 週：1 天、1 組、12 下；trunk 2、upper 2（同數照 rule_id：trunk 在前）、eccentric 1 和
            elbow_flare 1 同數，照 rule_id 取 eccentric（只取前 3）；
            下放秒數＝計入那幾下有值的平均 (1.0+1.25+1.6)/3=1.2833→1.28；左右差只有一下 4.0
  12/07 週：2 天（12/07、12/10）、2 組、6+9=15 下；upper 1
"""

from __future__ import annotations

import json
import types
from datetime import date, datetime

import anyio
import pytest
from fastmcp import Client

from groundedcoach import contracts
from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.mcp import build_main, list_components
from groundedcoach.store import weekly as weekly_mod
from groundedcoach.store.json_store import JsonStore
from groundedcoach.store.sessions import SessionStore
from groundedcoach.store.settings import StoreSettings
from groundedcoach.store.weekly import DEFAULT_WEEKS, MAX_WEEKS, session_weekly_stats
from tests.store._contract import all_files

# ---- 合約的跨欄位規則：Zod 的 superRefine 匯不進 JSON Schema，contracts.validate 驗不到 ----------
# 照 contracts/src/weekly_stats.ts、history.ts 抄一份；test_mockgen 另外在有 node 時跑真的 Zod。


def weekly_rule_problems(body: dict) -> list[str]:
    """週一開始、sets ≥ sessions、沒練的週全 0、週不重複且舊到新；top_errors 多到少。"""
    out = []
    starts = [w["week_start"] for w in body["weeks"]]
    if starts != sorted(set(starts)):
        out.append(f"weeks 要舊到新、不重複：{starts}")
    for w in body["weeks"]:
        if date.fromisoformat(w["week_start"]).weekday() != 0:
            out.append(f"{w['week_start']} 不是週一")
        if w["sets"] < w["sessions"]:
            out.append(f"{w['week_start']}: sets 少於 sessions")
        if w["sessions"] == 0 and (w["sets"] or w["reps"]):
            out.append(f"{w['week_start']}: 沒練的週 sets、reps 要是 0")
        counts = [e["count"] for e in w["top_errors"]]
        if counts != sorted(counts, reverse=True):
            out.append(f"{w['week_start']}: top_errors 要多到少")
    return out


def history_rule_problems(body: dict) -> list[str]:
    """session_id 不重複、同一天同動作的組號不重複、新到舊。"""
    out = []
    rows = body["sessions"]
    if len({r["session_id"] for r in rows}) != len(rows):
        out.append("session_id 重複")
    if len({(r["workout_date"], r["exercise"], r["set_index"]) for r in rows}) != len(rows):
        out.append("同一天同動作的組號重複")
    stamps = [datetime.fromisoformat(r["created_at"]) for r in rows]
    if stamps != sorted(stamps, reverse=True):
        out.append("sessions 要新到舊")
    return out


def test_rule_checkers_catch_the_contract_bad_examples():
    """先餵合約的壞範例，確認上面的檢查真的會擋（不是永遠回空）。"""
    bad = REPO_ROOT / "contracts" / "fixtures" / "weekly_stats" / "invalid" / "same_week_twice.json"
    assert weekly_rule_problems(json.loads(bad.read_text(encoding="utf-8")))
    good = REPO_ROOT / "contracts" / "fixtures" / "history" / "demo_novice.json"
    history = json.loads(good.read_text(encoding="utf-8"))
    assert history_rule_problems(history) == []
    history["sessions"].reverse()
    assert history_rule_problems(history) == ["sessions 要新到舊"]


USER = "weekly_user"
TODAY = date(2026, 12, 11)
NO_METRICS = {"tempo_eccentric_sec": None, "lr_diff_deg": None}

# (session_id, created_at, 計入的下數, {rule_id: fix 的列數}, 每下的 metrics（只列有值的下）)
SAMPLE = [
    ("set-a", "2026-11-17T20:00:00+08:00", 8, {"upper_arm_swing": 3, "trunk_swing": 1}, {}),
    ("set-b", "2026-11-17T20:05:00+08:00", 7, {"upper_arm_swing": 2}, {}),
    ("set-c", "2026-11-19T19:00:00+08:00", 10, {"eccentric_fast": 4, "trunk_swing": 1}, {}),
    (
        "set-d",
        "2026-12-01T07:00:00+08:00",
        12,
        {"trunk_swing": 2, "upper_arm_swing": 2, "eccentric_fast": 1, "elbow_flare": 1},
        {
            1: {"tempo_eccentric_sec": 1.0, "lr_diff_deg": 4.0},
            2: {"tempo_eccentric_sec": 1.25, "lr_diff_deg": None},
            3: {"tempo_eccentric_sec": 1.6},
        },
    ),
    ("set-e", "2026-12-07T00:10:00+08:00", 6, {}, {}),
    ("set-f", "2026-12-10T21:00:00+08:00", 9, {"upper_arm_swing": 1}, {}),
]

EXPECTED = [
    {
        "week_start": "2026-11-16",
        "sessions": 2,
        "sets": 3,
        "reps": 25,
        "top_errors": [
            {"rule_id": "upper_arm_swing", "count": 5},
            {"rule_id": "eccentric_fast", "count": 4},
            {"rule_id": "trunk_swing", "count": 2},
        ],
        "metrics": NO_METRICS,
    },
    {
        "week_start": "2026-11-23",
        "sessions": 0,
        "sets": 0,
        "reps": 0,
        "top_errors": [],
        "metrics": NO_METRICS,
    },
    {
        "week_start": "2026-11-30",
        "sessions": 1,
        "sets": 1,
        "reps": 12,
        "top_errors": [
            {"rule_id": "trunk_swing", "count": 2},
            {"rule_id": "upper_arm_swing", "count": 2},
            {"rule_id": "eccentric_fast", "count": 1},
        ],
        "metrics": {"tempo_eccentric_sec": 1.28, "lr_diff_deg": 4.0},
    },
    {
        "week_start": "2026-12-07",
        "sessions": 2,
        "sets": 2,
        "reps": 15,
        "top_errors": [{"rule_id": "upper_arm_swing", "count": 1}],
        "metrics": NO_METRICS,
    },
]


def _session(sid: str, created_at: str, n: int, metrics: dict) -> dict:
    reps = [
        {"rep": i, "counted": True, "metrics": metrics.get(i, {}), "flags": []}
        for i in range(1, n + 1)
    ]
    if metrics:  # 沒計入的一下：指標再極端也不能算進平均
        reps.append(
            {
                "rep": n + 1,
                "counted": False,
                "metrics": {"tempo_eccentric_sec": 9.9, "lr_diff_deg": 99.0},
                "flags": [],
            }
        )
    return {
        "session_id": sid,
        "user_id": USER,
        "created_at": created_at,
        "exercise": "bicep_curl",
        "summary": {"reps_counted": n, "reps_rejected": len(reps) - n},
        "reps": reps,
    }


def _report(sid: str, n: int, fixes: dict[str, int]) -> dict:
    reps = []
    for i in range(1, n + 1):
        checks = [
            {"check_id": f"r{i}:{rule}", "rep": i, "rule_id": rule, "outcome": "fix"}
            for rule, k in fixes.items()
            if i <= k
        ]
        # ok、undecidable 的列不算錯誤
        checks.append(
            {"check_id": f"r{i}:ok_rule", "rep": i, "rule_id": "ok_rule", "outcome": "ok"}
        )
        checks.append(
            {"check_id": f"r{i}:unsure", "rep": i, "rule_id": "unsure", "outcome": "undecidable"}
        )
        reps.append({"rep": i, "status": "fix" if checks[:-2] else "ok", "checks": checks})
    return {"session_id": sid, "user_id": USER, "exercise": "bicep_curl", "reps": reps}


@pytest.fixture
def store(tmp_path, monkeypatch) -> types.SimpleNamespace:
    """樣本經 D5a 的 save_report 存進去（session 先放進 runs/sessions，跟真的流程一樣）。"""
    settings = StoreSettings(data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    monkeypatch.setenv("GC_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("GC_RUNS_DIR", str(settings.runs_dir))
    sessions = JsonStore(settings.sessions_dir)
    for sid, created_at, n, fixes, metrics in SAMPLE:
        sessions.write(sid, _session(sid, created_at, n, metrics))
        SessionStore(settings).save_report(USER, sid, _report(sid, n, fixes))
    return types.SimpleNamespace(settings=settings, data=settings.data_dir)


def test_six_sets_match_hand_computed_values(store):
    """驗收 3：每週訓練次數（同一天算一次）、組數、總下數、常見錯誤前三名、指標平均都等於手算。"""
    got = session_weekly_stats(USER, 4, today=TODAY, settings=store.settings)
    assert got == {"user_id": USER, "weeks": EXPECTED}
    assert contracts.validate("weekly_stats", got) == []
    assert weekly_rule_problems(got) == []


def test_window_follows_today_and_weeks(store):
    one = session_weekly_stats(USER, 1, today=TODAY, settings=store.settings)
    assert one["weeks"] == EXPECTED[-1:]
    # 今天換成週日（同一週）結果不變；換成下週一，最舊那週掉出去、多一個空的新週
    sunday = session_weekly_stats(USER, 4, today=date(2026, 12, 13), settings=store.settings)
    assert sunday["weeks"] == EXPECTED
    next_week = session_weekly_stats(USER, 4, today=date(2026, 12, 14), settings=store.settings)
    assert [w["week_start"] for w in next_week["weeks"]] == [
        "2026-11-23",
        "2026-11-30",
        "2026-12-07",
        "2026-12-14",
    ]
    assert next_week["weeks"][:3] == EXPECTED[1:]
    assert next_week["weeks"][3]["sets"] == 0


def test_weeks_line_up_with_history_workout_dates(store):
    """每週的組數加起來＝紀錄清單裡落在這幾週的組數（同一套 workout_date）。"""
    history = SessionStore(store.settings).list_sessions(USER, 200)["sessions"]
    assert {h["workout_date"] for h in history} == {
        "2026-11-17",
        "2026-11-19",
        "2026-12-01",
        "2026-12-07",
        "2026-12-10",
    }
    got = session_weekly_stats(USER, 4, today=TODAY, settings=store.settings)
    assert sum(w["sets"] for w in got["weeks"]) == len(history) == 6


def test_default_is_four_weeks(store):
    got = session_weekly_stats(USER, today=TODAY, settings=store.settings)
    assert DEFAULT_WEEKS == 4 and got["weeks"] == EXPECTED


def test_user_with_data_but_none_recent_gets_zero_weeks(store):
    """PM 12/11 定：有資料但這幾週都沒練 → N 個全 0 的週（前端顯示「這幾週沒練」）；
    完全沒資料才回 weeks: []（下一個測試）。"""
    got = session_weekly_stats(USER, 4, today=date(2027, 3, 3), settings=store.settings)
    assert [w["week_start"] for w in got["weeks"]] == [
        "2027-02-08",
        "2027-02-15",
        "2027-02-22",
        "2027-03-01",
    ]
    assert all(w["sessions"] == w["sets"] == w["reps"] == 0 for w in got["weeks"])
    assert weekly_rule_problems(got) == []


def _server_today(monkeypatch, day: date) -> None:
    class _Date(date):
        @classmethod
        def today(cls):
            return cls(day.year, day.month, day.day)

    monkeypatch.setattr(weekly_mod, "date", _Date)


def _add_set(store, sid: str, created_at: str, n: int) -> None:
    JsonStore(store.settings.sessions_dir).write(sid, _session(sid, created_at, n, {}))
    SessionStore(store.settings).save_report(USER, sid, _report(sid, n, {}))


def test_window_follows_the_users_date_when_the_server_is_a_day_behind(store, monkeypatch):
    """伺服器在 UTC 還是週日 12-13，使用者在 +08:00 的週一 12-14 早上練了一組：那週要算進來。"""
    _server_today(monkeypatch, date(2026, 12, 13))
    before = session_weekly_stats(USER, 4, settings=store.settings)
    assert before["weeks"] == EXPECTED  # 還沒有週一那組：照伺服器的今天

    _add_set(store, "set-mon", "2026-12-14T07:00:00+08:00", 5)
    got = session_weekly_stats(USER, 4, settings=store.settings)
    assert [w["week_start"] for w in got["weeks"]] == [
        "2026-11-23",
        "2026-11-30",
        "2026-12-07",
        "2026-12-14",
    ]
    assert (got["weeks"][-1]["sets"], got["weeks"][-1]["reps"]) == (1, 5)


def test_window_does_not_follow_a_clock_far_ahead(store, monkeypatch):
    """最新一組比伺服器晚超過一天（時鐘錯）：不跟，範圍最多到伺服器明天那週。"""
    _server_today(monkeypatch, date(2026, 12, 13))
    _add_set(store, "set-future", "2027-01-05T09:00:00+08:00", 5)
    got = session_weekly_stats(USER, 4, settings=store.settings)
    assert got["weeks"][-1]["week_start"] == "2026-12-14"
    assert [w["sets"] for w in got["weeks"]] == [0, 1, 2, 0]  # 2027 那組不在範圍裡


def test_unknown_user_gets_empty_weeks_and_nothing_is_written(tmp_path):
    settings = StoreSettings(data_dir=tmp_path / "data", runs_dir=tmp_path / "runs")
    got = session_weekly_stats("nobody_yet", 4, today=TODAY, settings=settings)
    assert got == {"user_id": "nobody_yet", "weeks": []}
    assert contracts.validate("weekly_stats", got) == []
    assert all_files(tmp_path) == []


@pytest.mark.parametrize("weeks", [0, -1, MAX_WEEKS + 1, 999, True, 4.0, "4"])
def test_bad_weeks_are_rejected(store, weeks):
    with pytest.raises(GCError, match="weeks"):
        session_weekly_stats(USER, weeks, today=TODAY, settings=store.settings)


@pytest.mark.parametrize("user_id", ["../x", "a/b", "AB_upper", "ab", "x" * 65, ""])
def test_bad_user_id_is_rejected(store, user_id):
    with pytest.raises(GCError, match="user_id"):
        session_weekly_stats(user_id, 4, today=TODAY, settings=store.settings)


def test_non_finite_metrics_are_ignored(store):
    """session 檔可能有 NaN（期中 write_session 允許）：不算進平均，回應仍是合法 JSON。"""
    path = store.settings.sessions_dir / "set-d.json"
    session = json.loads(path.read_text(encoding="utf-8"))
    session["reps"][3]["metrics"] = {
        "tempo_eccentric_sec": float("nan"),
        "lr_diff_deg": float("inf"),
    }
    path.write_text(json.dumps(session), encoding="utf-8")  # json 預設 allow_nan=True
    got = session_weekly_stats(USER, 4, today=TODAY, settings=store.settings)
    assert got["weeks"] == EXPECTED
    json.dumps(got, allow_nan=False)


def test_missing_report_or_session_only_drops_errors_or_metrics(store):
    """索引有、報告或 session 檔不在：組數與下數照算，不整個失敗。"""
    (store.data / "users" / USER / "reports" / "set-a.json").unlink()
    (store.settings.sessions_dir / "set-d.json").unlink()
    got = session_weekly_stats(USER, 4, today=TODAY, settings=store.settings)["weeks"]
    assert (got[0]["sets"], got[0]["reps"]) == (3, 25)
    assert got[0]["top_errors"][0] == {"rule_id": "eccentric_fast", "count": 4}
    assert got[2]["metrics"] == NO_METRICS and got[2]["top_errors"] == EXPECTED[2]["top_errors"]


# ---- MCP：經主 server 掛成 session_weekly_stats，唯讀 ------------------------------------


def _call(*calls: tuple[str, dict]) -> list:
    async def go():
        async with Client(build_main()) as c:
            return [await c.call_tool(name, args, raise_on_error=False) for name, args in calls]

    return anyio.run(go)


def test_mcp_tool_is_mounted_read_only(store, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")  # 假站關著：看到的一定是這張的真工具
    tools = {t["name"]: t for t in anyio.run(list_components, build_main())["tools"]}
    tool = tools["session_weekly_stats"]
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool.get("meta", {}).get("stub") in (None, False)


def test_mcp_tool_returns_the_same_as_the_function(store, monkeypatch):
    monkeypatch.setenv("GC_MCP_STUBS", "off")
    ok, default, unknown, bad_weeks, bad_user = _call(
        ("session_weekly_stats", {"user_id": USER, "weeks": 4}),
        ("session_weekly_stats", {"user_id": USER}),
        ("session_weekly_stats", {"user_id": "nobody_yet", "weeks": 4}),
        ("session_weekly_stats", {"user_id": USER, "weeks": 0}),
        ("session_weekly_stats", {"user_id": "../x", "weeks": 4}),
    )
    want = session_weekly_stats(USER, 4, settings=store.settings)  # 工具用的是真的今天
    assert not ok.is_error and ok.structured_content == want
    assert not default.is_error and default.structured_content == want
    assert unknown.structured_content == {"user_id": "nobody_yet", "weeks": []}
    assert bad_weeks.is_error and bad_user.is_error
