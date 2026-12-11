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
from tests.api import conftest as api_conftest
from tests.api.conftest import ApiProcess
from tests.store.test_weekly import history_rule_problems, weekly_rule_problems

# 這支要真的存檔層（D5a 的 groundedcoach.store）。tests/api/conftest.py 在 D5a 合併前會換上假模組
# （子程序的 LAUNCH、程序內的 report_store）；這裡兩個都蓋掉，conftest 改用真模組後這兩處沒有作用。
REAL_LAUNCH = "import sys; from groundedcoach.api.__main__ import main; sys.exit(main())"


@pytest.fixture(autouse=True)
def report_store():
    """蓋掉 conftest 同名的 autouse fixture：不把 groundedcoach.store 換成假的。"""
    return None


@pytest.fixture(scope="module")
def api(tmp_path_factory):
    root = tmp_path_factory.mktemp("history_weekly")
    data = root / "data"
    mockgen.generate(data, users=3, weeks=4, seed=7, end=date.today())
    patch = pytest.MonkeyPatch()
    patch.setattr(api_conftest, "LAUNCH", REAL_LAUNCH, raising=False)
    proc = ApiProcess(
        data, root / "api.log", GC_DATA_DIR=str(data), GC_API_RUNNER="orchestrator", GC_API_OPEN="1"
    )
    try:
        proc.start()
        proc.data = data
        yield proc
    finally:
        proc.stop()
        patch.undo()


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
