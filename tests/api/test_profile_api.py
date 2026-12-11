"""GET｜PUT /api/users/{user_id}/profile（ROY-675 D5a 步驟 2）：真的開埠、真的落檔、重啟還在。

API 子程序用 orchestrator runner：這裡不跑分析，不需要合約的報告範例檔。
"""

from __future__ import annotations

import json
import types

import anyio
import httpx
import pytest
from fastmcp import Client

from groundedcoach.mcp import build_main
from tests.api.conftest import ApiProcess
from tests.store._contract import all_files, contracts_copy, profile_example

URL = "/api/users/{}/profile"


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    d = types.SimpleNamespace(
        data=tmp_path / "data",
        runs=tmp_path / "runs",
        contracts=contracts_copy(tmp_path / "contracts"),
        log=tmp_path / "api.log",
    )
    monkeypatch.setenv("GC_DATA_DIR", str(d.data))
    monkeypatch.setenv("GC_RUNS_DIR", str(d.runs))
    monkeypatch.setenv("GC_CONTRACTS_DIR", str(d.contracts))
    return d


def _api(d) -> ApiProcess:
    return ApiProcess(
        d.runs,
        d.log,
        GC_DATA_DIR=str(d.data),
        GC_CONTRACTS_DIR=str(d.contracts),
        GC_API_RUNNER="orchestrator",
    )


def _mcp_get(user_id: str) -> dict:
    async def go():
        async with Client(build_main()) as c:
            return await c.call_tool("profile_get", {"user_id": user_id})

    return json.loads(anyio.run(go).content[0].text)


def test_put_get_restart_and_mcp_sees_the_same(dirs):
    """驗收 7、8：PUT 範例檔 → 200；GET 取回同一份；重啟後仍在；經 MCP 拿到同一份。"""
    example = profile_example("demo_novice", dirs.contracts)
    api = _api(dirs).start()
    try:
        put = httpx.put(api.url + URL.format("demo"), json=example, timeout=10)
        got = httpx.get(api.url + URL.format("demo"), timeout=10)
    finally:
        api.stop()
    assert put.status_code == 200, put.text
    assert got.status_code == 200 and got.json() == put.json()
    saved = put.json()
    assert saved["user_id"] == "demo" and saved["is_default"] is False
    same = {k for k in example if k not in ("user_id", "updated_at", "is_demo", "is_default")}
    assert {k: saved[k] for k in same} == {k: example[k] for k in same}

    api2 = _api(dirs).start()  # 新程序
    try:
        again = httpx.get(api2.url + URL.format("demo"), timeout=10)
    finally:
        api2.stop()
    assert again.status_code == 200 and again.json() == saved
    assert _mcp_get("demo") == saved  # MCP 和 API 讀同一份


def test_new_user_gets_the_default_with_is_default(dirs):
    api = _api(dirs).start()
    try:
        r = httpx.get(api.url + URL.format("never_filled"), timeout=10)
    finally:
        api.stop()
    assert r.status_code == 200
    assert r.json()["is_default"] is True and r.json()["level"] == "beginner"
    assert all_files(dirs.data) == []


@pytest.mark.parametrize(
    ("patch", "field"),
    [
        ({"height_cm": -5}, "height_cm"),
        ({"level": "god"}, "level"),
        ({"favorite_food": "rice"}, "favorite_food"),
    ],
)
def test_bad_profile_gets_400_with_field_name_and_file_kept(dirs, patch, field):
    """驗收 9：身高 -5、程度 god、多了合約沒有的欄位 → 400，指出欄位名；檔案沒被改。"""
    example = profile_example("demo_novice", dirs.contracts)
    api = _api(dirs).start()
    try:
        first = httpx.put(api.url + URL.format("demo"), json=example, timeout=10)
        path = dirs.data / "users" / "demo" / "profile.json"
        before = path.read_bytes()
        bad = httpx.put(api.url + URL.format("demo"), json={**example, **patch}, timeout=10)
        after = httpx.get(api.url + URL.format("demo"), timeout=10)
    finally:
        api.stop()
    assert first.status_code == 200
    assert bad.status_code == 400, bad.text
    err = bad.json()["error"]
    assert err["code"] == "bad_request" and field in err["message"], err
    assert path.read_bytes() == before
    assert after.json() == first.json()


def test_bad_user_id_and_non_json_body_get_400(dirs):
    api = _api(dirs).start()
    try:
        bad_id = httpx.put(api.url + URL.format("Demo"), json={}, timeout=10)
        bad_get = httpx.get(api.url + URL.format("ab"), timeout=10)
        not_json = httpx.put(
            api.url + URL.format("demo"),
            content=b"not json",
            headers={"Content-Type": "application/json"},
            timeout=10,
        )
        not_object = httpx.put(api.url + URL.format("demo"), json=[1, 2], timeout=10)
    finally:
        api.stop()
    assert bad_id.status_code == 400 and "invalid user_id" in bad_id.json()["error"]["message"]
    assert bad_get.status_code == 400
    assert not_json.status_code == 400 and not_json.json()["error"]["code"] == "bad_request"
    assert not_object.status_code == 400
    assert all_files(dirs.data) == []
