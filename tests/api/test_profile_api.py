"""GET｜PUT /api/users/{user_id}/profile（ROY-675 D5a 步驟 2）：真的開埠、真的落檔、重啟還在。

API 子程序直接跑 `python -m groundedcoach.api`（真的 groundedcoach.store），用 orchestrator runner：
這裡不跑分析，不需要合約的報告範例檔；合約、資料都指到暫存資料夾。
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import types
from pathlib import Path

import anyio
import httpx
import pytest
from fastmcp import Client

from groundedcoach.config import REPO_ROOT
from groundedcoach.mcp import build_main
from tests.store._contract import all_files, contracts_copy, env_for, profile_example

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


class _Api:
    """`python -m groundedcoach.api` 子程序，綁 127.0.0.1 的空埠；只停自己開的這個 PID。"""

    def __init__(self, d, log: Path):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.log = log
        self.env = env_for(
            d.data,
            d.runs,
            d.contracts,
            GC_API_OPEN="1",
            GC_API_PORT=str(port),
            GC_API_RUNNER="orchestrator",
            GC_API_LOG_LEVEL="warning",
        )
        self.proc: subprocess.Popen | None = None

    def start(self) -> _Api:
        with open(self.log, "a", encoding="utf-8") as log:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "groundedcoach.api"],
                env=self.env,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=REPO_ROOT,
            )
        deadline = time.monotonic() + 30
        while True:
            if self.proc.poll() is not None:
                raise RuntimeError(f"api exited rc={self.proc.returncode}: {self.log.read_text()}")
            try:
                if httpx.get(self.url + "/api/health", timeout=1).status_code == 200:
                    return self
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                self.stop()
                raise RuntimeError(f"api did not become healthy: {self.log.read_text()}")
            time.sleep(0.1)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


def _api(d) -> _Api:
    return _Api(d, d.log)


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


def test_put_contract_update_example_then_get(dirs):
    """合約的 PUT body 範例（ProfileUpdate，update_example.json）→ 200；GET 回整份 UserProfile，
    使用者填的 8 欄和範例相同，其他 4 欄由後端填。"""
    update = profile_example("update_example", dirs.contracts)
    api = _api(dirs).start()
    try:
        put = httpx.put(api.url + URL.format("demo"), json=update, timeout=10)
        got = httpx.get(api.url + URL.format("demo"), timeout=10)
    finally:
        api.stop()
    assert put.status_code == 200, put.text
    assert got.status_code == 200 and got.json() == put.json()
    saved = got.json()
    assert {k: saved[k] for k in update} == update
    assert saved["user_id"] == "demo" and saved["is_default"] is False and saved["updated_at"]


def _audit_rows(runs: Path) -> list[str]:
    path = runs / "mcp_audit.jsonl"
    return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []


def test_put_saves_through_mcp_profile_save_and_audit_keeps_only_key_names(dirs):
    """ROY-788：設定頁存 Profile 經 MCP 的 profile_save：稽核多一列，args 只有鍵名、job_id 是 null；
    身高、體重、傷病的值都不進稽核。驗證不過的（400）不送 MCP，稽核不多列。"""
    update = profile_example("update_example", dirs.contracts)  # 有傷病
    api = _api(dirs).start()
    try:
        before = _audit_rows(dirs.runs)
        put = httpx.put(api.url + URL.format("demo"), json=update, timeout=30)
        after_put = _audit_rows(dirs.runs)
        bad = httpx.put(api.url + URL.format("demo"), json={**update, "height_cm": -5}, timeout=10)
        after_bad = _audit_rows(dirs.runs)
    finally:
        api.stop()
    assert put.status_code == 200, put.text
    assert put.json()["height_cm"] == update["height_cm"] and put.json()["is_default"] is False
    new = after_put[len(before) :]
    print("audit row:", new)
    assert len(new) == 1
    row = json.loads(new[0])
    assert {k: row[k] for k in ("kind", "name", "namespace", "ok", "job_id")} == {
        "kind": "tool",
        "name": "profile_save",
        "namespace": "profile",
        "ok": True,
        "job_id": None,
    }
    assert row["args"] == ["profile", "user_id"]  # 只有鍵名
    rest = json.dumps({k: v for k, v in row.items() if k not in ("ts", "ms")}, ensure_ascii=False)
    for value in ("175", "78", "shoulder", "右肩", "阿傑", "demo"):
        assert value not in rest, value
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "bad_request"
    assert after_bad == after_put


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
