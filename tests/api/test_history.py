"""GET /api/users/{user_id}/sessions（ROY-667，合約 C1c 的 History；訓練紀錄頁打的端點）。

真的開埠（conftest 的 LiveServer），先 POST /api/jobs 上傳跑完（fixture runner），報告經真的
D5a 存檔層落檔，再用 httpx 查紀錄。
"""

from __future__ import annotations

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.store.sessions import MAX_LIST_LIMIT, SessionStore
from tests.api.conftest import (
    LiveServer,
    contract_errors,
    needs_zod,
    poll_job,
    post_job,
    zod_errors,
)

USER = "demo_user"


def _url(base: str, user_id: str) -> str:
    return f"{base}/api/users/{user_id}/sessions"


@pytest.fixture
def server(api_settings, monkeypatch):
    # 存檔層從 GC_RUNS_DIR 讀分析輸出（取 created_at）；和 API 寫 session 檔的地方對齊
    monkeypatch.setenv("GC_RUNS_DIR", str(api_settings.runs_dir))
    with LiveServer(create_app(api_settings)) as srv:
        yield srv


def _upload(base: str, video, user_id: str = USER) -> str:
    r = post_job(base, video, user_id=user_id)
    assert r.status_code == 202, r.text
    final = poll_job(base, r.json()["job_id"])[-1]
    assert final["state"] == "done", final
    return final["session_id"]


@pytest.fixture
def two_sets(server, tiny_mp4) -> tuple[str, str]:
    return _upload(server.url, tiny_mp4), _upload(server.url, tiny_mp4)


def test_uploaded_sets_are_listed_newest_first(server, two_sets):
    first, second = two_sets
    r = httpx.get(_url(server.url, USER), timeout=5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert contract_errors("history", body) == []
    assert body["user_id"] == USER
    rows = body["sessions"]
    assert [s["session_id"] for s in rows] == [second, first]
    # fixture runner 的分析輸出 created_at 都一樣：同一天、同一個動作，後傳的是第 2 組
    assert [s["set_index"] for s in rows] == [2, 1]
    assert {s["exercise"] for s in rows} == {"bicep_curl"}
    assert all(s["report_available"] for s in rows)
    # 和 MCP session_list 同一個函式、同一份資料
    assert body == SessionStore().list_sessions(USER, MAX_LIST_LIMIT)
    # 列出來的每一組都點得進報告（訓練紀錄頁的連結）
    for s in rows:
        rep = httpx.get(f"{server.url}/api/sessions/{s['session_id']}/report", timeout=5)
        assert rep.status_code == 200, rep.text


@needs_zod
def test_listed_sets_pass_zod(server, two_sets, tmp_path):
    body = httpx.get(_url(server.url, USER), timeout=5).json()
    assert len(body["sessions"]) == 2
    assert zod_errors("History", body, tmp_path / "zod") == []


def test_limit_keeps_the_newest(server, two_sets):
    r = httpx.get(_url(server.url, USER), params={"limit": "1"}, timeout=5)
    assert r.status_code == 200, r.text
    assert [s["session_id"] for s in r.json()["sessions"]] == [two_sets[1]]
    assert contract_errors("history", r.json()) == []


def test_without_limit_every_set_is_listed_not_just_20(server, tiny_mp4):
    """紀錄頁不帶 limit，照日期加總組數：同一天 21 組要全回，少一組那天就算錯。"""
    ids = [_upload(server.url, tiny_mp4) for _ in range(21)]
    r = httpx.get(_url(server.url, USER), timeout=5)
    assert r.status_code == 200, r.text
    rows = r.json()["sessions"]
    assert [s["session_id"] for s in rows] == ids[::-1]
    assert [s["set_index"] for s in rows] == list(range(21, 0, -1))
    assert contract_errors("history", r.json()) == []
    # MCP session_list 的預設（給 LLM 用）照舊是 20 筆
    assert len(SessionStore().list_sessions(USER)["sessions"]) == 20


def test_other_users_sets_are_not_listed(server, two_sets):
    r = httpx.get(_url(server.url, "someone_else"), timeout=5)
    assert r.status_code == 200
    assert r.json() == {"user_id": "someone_else", "sessions": []}


def test_user_without_data_gets_empty_list_not_404(server):
    r = httpx.get(_url(server.url, "nobody_yet"), timeout=5)
    assert r.status_code == 200, r.text
    assert r.json() == {"user_id": "nobody_yet", "sessions": []}
    assert contract_errors("history", r.json()) == []


BAD_USER_IDS = [
    "ab",
    "Demo_User",
    "a" * 65,
    "bad.user",
    "%E4%BD%A0%E5%A5%BD",
    "abc%0A",  # 結尾換行：Python 的 $ 會吃掉它
    "abc%20",
    "a" * 3000,  # 錯誤訊息不能把整串帶回（合約 message 最多 2000 字）
]


@pytest.mark.parametrize(
    "user_id", BAD_USER_IDS, ids=lambda v: v if len(v) < 70 else f"{len(v)}_chars"
)
def test_bad_user_id_is_400(server, user_id):
    r = httpx.get(_url(server.url, user_id), timeout=5)
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "bad_request"
    assert contract_errors("error", r.json()) == []


BAD_LIMITS = ["0", "201", "-1", "abc", "", "1_0", "+4", " 4", "４", "1.5", "1" * 5000]


@pytest.mark.parametrize(
    "limit", BAD_LIMITS, ids=lambda v: v if len(v) < 10 else f"{len(v)}_digits"
)
def test_bad_limit_is_400(server, limit):
    r = httpx.get(_url(server.url, USER), params={"limit": limit}, timeout=5)
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "bad_request"
    assert contract_errors("error", r.json()) == []


def test_broken_index_is_500_not_a_half_list(server, report_store):
    index = report_store / "users" / USER / "index.json"
    index.parent.mkdir(parents=True)
    index.write_text("{}", encoding="utf-8")  # 不是陣列
    r = httpx.get(_url(server.url, USER), timeout=5)
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"
