"""GET /api/users/{user_id}/sessions 與 /weekly（ROY-667 D5b1）：真的開埠，資料是 mockgen 產生的。

API 子程序的 GC_DATA_DIR、GC_RUNS_DIR 都指到 mockgen 的輸出資料夾；週的範圍跟著今天，
所以 mock 的最後一天也用今天。
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from groundedcoach import contracts
from groundedcoach.store import mockgen
from groundedcoach.store.settings import StoreSettings
from groundedcoach.store.weekly import session_weekly_stats
from tests.api.conftest import ApiProcess, poll_job, post_job
from tests.store.test_weekly import history_rule_problems, weekly_rule_problems


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    root = tmp_path_factory.mktemp("history_weekly")
    data = root / "data"
    mockgen.generate(data, users=3, weeks=4, seed=7, end=date.today())
    proc = ApiProcess(
        data, root / "api.log", GC_DATA_DIR=str(data), GC_API_RUNNER="orchestrator", GC_API_OPEN="1"
    ).start()
    proc.data = data
    try:
        yield proc
    finally:
        proc.stop()


def _get(api, path: str) -> httpx.Response:
    return httpx.get(api.url + path, timeout=10)


def test_sessions_returns_history_newest_first(api):
    """驗收 4：GET /api/users/demo_novice/sessions 回清單，合合約 History。"""
    r = _get(api, "/api/users/demo_novice/sessions")
    assert r.status_code == 200, r.text
    body = r.json()
    assert contracts.validate("history", body) == []
    assert history_rule_problems(body) == []
    assert body["user_id"] == "demo_novice" and body["sessions"]
    assert all(s["session_id"].startswith("mock-demo_novice-") for s in body["sessions"])
    stamps = [s["created_at"] for s in body["sessions"]]
    assert stamps == sorted(stamps, reverse=True)
    limited = _get(api, "/api/users/demo_advanced/sessions?limit=3").json()["sessions"]
    assert len(limited) == 3


def test_weekly_returns_four_weeks_matching_the_store(api):
    """驗收 4：weekly?weeks=4 回四週；和 MCP 用的同一個函式算出來的一樣。"""
    r = _get(api, "/api/users/demo_novice/weekly?weeks=4")
    assert r.status_code == 200, r.text
    body = r.json()
    assert contracts.validate("weekly_stats", body) == []
    assert weekly_rule_problems(body) == []
    assert len(body["weeks"]) == 4 and all(w["sets"] > 0 for w in body["weeks"])
    settings = StoreSettings(data_dir=api.data, runs_dir=api.data)
    assert body == session_weekly_stats("demo_novice", 4, settings=settings)
    assert _get(api, "/api/users/demo_novice/weekly").json() == body  # 不給 weeks 是 4


@pytest.mark.parametrize(
    "weeks", ["0", "999", "-1", "53", "abc", "4.5", "", "1_0", "%2B4", "%204", "%EF%BC%94"]
)
def test_bad_weeks_is_400(api, weeks):
    """驗收 5：weeks 是 0 或 999（或不是整數）→ 400 bad_request。"""
    r = _get(api, f"/api/users/demo_novice/weekly?weeks={weeks}")
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "bad_request"


@pytest.mark.parametrize("limit", ["0", "201", "x", "1_0", "%2B3", "%EF%BC%93"])
def test_bad_limit_is_400(api, limit):
    r = _get(api, f"/api/users/demo_novice/sessions?limit={limit}")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_unknown_user_is_empty_200_not_500(api):
    """驗收 5：不存在的使用者 → 空清單、200。"""
    sessions = _get(api, "/api/users/nobody_yet/sessions")
    weekly = _get(api, "/api/users/nobody_yet/weekly?weeks=4")
    assert (sessions.status_code, weekly.status_code) == (200, 200)
    assert sessions.json() == {"user_id": "nobody_yet", "sessions": []}
    assert weekly.json() == {"user_id": "nobody_yet", "weeks": []}
    assert not (api.data / "users" / "nobody_yet").exists()  # 查詢不建資料夾


@pytest.mark.parametrize("user_id", ["Upper_Case", "ab", "a.b", "x" * 65])
def test_bad_user_id_is_400(api, user_id):
    for path in (f"/api/users/{user_id}/sessions", f"/api/users/{user_id}/weekly"):
        r = _get(api, path)
        assert r.status_code == 400, (path, r.text)
        assert r.json()["error"]["code"] == "bad_request"


def test_set_uploaded_through_d1e_shows_up_for_that_user_only(tmp_path, tiny_mp4):
    """D1e 存報告時用送出工作的使用者：那組出現在他的紀錄與這週的彙總，別人看不到。"""
    proc = ApiProcess(tmp_path / "runs", tmp_path / "api.log", GC_DATA_DIR=str(tmp_path / "data"))
    try:
        proc.start()
        job_id = post_job(proc.url, tiny_mp4, user_id="lifter_a").json()["job_id"]
        final = poll_job(proc.url, job_id)[-1]
        assert final["state"] == "done", final
        mine = _get(proc, "/api/users/lifter_a/sessions").json()
        assert contracts.validate("history", mine) == []
        assert [s["session_id"] for s in mine["sessions"]] == [final["session_id"]]
        week = _get(proc, "/api/users/lifter_a/weekly?weeks=1").json()
        assert contracts.validate("weekly_stats", week) == []
        assert (week["weeks"][0]["sessions"], week["weeks"][0]["sets"]) == (1, 1)
        assert _get(proc, "/api/users/demo/sessions").json()["sessions"] == []
    finally:
        proc.stop()
