"""D7a1 守門：預設關門（沒碼又沒 GC_API_OPEN=1 就不啟動）、設定值不合法就不啟動。

第 5 條用真的子程序（`python -m groundedcoach.api`）驗結束碼與那一行原因。
"""

from __future__ import annotations

import secrets

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.errors import GCError
from tests.api.conftest import ApiProcess
from tests.guard.conftest import CODE, StubRunner, bearer, write_stub_contracts


def start_api(tmp_path, **env) -> ApiProcess:
    contracts = write_stub_contracts(tmp_path / "contracts")
    return ApiProcess(
        tmp_path / "runs", tmp_path / "api.log", GC_CONTRACTS_DIR=str(contracts), **env
    )


# ---- 5：沒碼又沒 GC_API_OPEN=1 → 結束碼非 0、一行原因；設了才起得來 ----


def test_refuses_to_start_without_code_or_open_flag(tmp_path, monkeypatch):
    monkeypatch.delenv("GC_API_KEYS")
    p = start_api(tmp_path).start(wait=False)
    try:
        rc = p.proc.wait(timeout=30)
    finally:
        p.stop()
    lines = [ln for ln in p.log().splitlines() if ln.strip()]
    assert rc != 0
    assert len(lines) == 1, lines
    assert "GC_API_KEYS" in lines[0] and "GC_API_OPEN" in lines[0], lines


def test_starts_with_code_and_guards_uploads(tmp_path):
    p = start_api(tmp_path).start()
    try:
        assert httpx.get(p.url + "/api/health").status_code == 200
        assert httpx.post(p.url + "/api/jobs").status_code == 401
        r = httpx.post(p.url + "/api/jobs", headers=bearer(), data={"exercise": "bicep_curl"})
        assert r.status_code == 400  # 過了守門，輪到 D1e 檢查欄位
    finally:
        p.stop()
    assert CODE not in p.log()


def test_open_flag_starts_without_code_and_warns(tmp_path, monkeypatch):
    monkeypatch.delenv("GC_API_KEYS")
    p = start_api(tmp_path, GC_API_OPEN="1").start()
    try:
        r = httpx.post(p.url + "/api/jobs", data={"exercise": "bicep_curl"})
        assert r.status_code == 400  # 不查碼：直接到 D1e 的欄位檢查
    finally:
        p.stop()
    warnings = [ln for ln in p.log().splitlines() if "WARNING" in ln and "GC_API_OPEN" in ln]
    assert len(warnings) == 1, p.log()
    assert "demo code" in warnings[0]


def test_no_code_flag_starts_without_code_and_warns_limits_stay(tmp_path, monkeypatch):
    monkeypatch.delenv("GC_API_KEYS")
    p = start_api(tmp_path, GC_API_NO_CODE="1").start()
    try:
        r = httpx.post(p.url + "/api/jobs", data={"exercise": "bicep_curl"})
        assert r.status_code == 400  # 不查碼：直接到 D1e 的欄位檢查
    finally:
        p.stop()
    warnings = [ln for ln in p.log().splitlines() if "WARNING" in ln and "GC_API_NO_CODE" in ln]
    assert len(warnings) == 1, p.log()
    assert "rate limits stay on" in warnings[0]


# ---- 設定值不合法 → 拒絕啟動（訊息不印出示範碼）----


def closed_app(tmp_path, routes_dir=None):
    settings = ApiSettings(runs_dir=tmp_path / "runs", exercises_dir=EXERCISES_DIR, open=False)
    return create_app(settings, routes_dir=routes_dir, runner=StubRunner())


@pytest.mark.parametrize(
    "name, value, needle",
    [
        ("GC_API_KEYS", " , ", "GC_API_KEYS"),
        ("GC_RATE_UPLOADS_PER_MIN", "-1", "GC_RATE_UPLOADS_PER_MIN"),
        ("GC_RATE_CALLS_PER_MIN", "many", "GC_RATE_CALLS_PER_MIN"),
        ("GC_CORS_ORIGINS", "*", "GC_CORS_ORIGINS"),
        ("GC_CORS_ORIGINS", "coach.example.test", "GC_CORS_ORIGINS"),
    ],
)
def test_bad_settings_refuse_to_start(tmp_path, monkeypatch, name, value, needle):
    monkeypatch.setenv(name, value)
    with pytest.raises(GCError, match=needle):
        closed_app(tmp_path)


@pytest.mark.parametrize(
    "prefix",
    [
        "two words-",  # 有空白
        "通行碼-",  # 非 ASCII：守門用 latin-1 解標頭、再編 utf-8 比對，永遠對不上
        "ｃｏｄｅ-",  # 全形字，同上
    ],
)
def test_bad_code_refused_without_echoing_it(tmp_path, monkeypatch, prefix):
    suffix = secrets.token_hex(4)  # 每次隨機：錯誤訊息裡不能出現整串，也不能出現後綴
    secretish = prefix + suffix
    monkeypatch.setenv("GC_API_KEYS", secretish)
    with pytest.raises(GCError, match="GC_API_KEYS: code #1") as e:
        closed_app(tmp_path)
    assert secretish not in str(e.value) and suffix not in str(e.value)


def test_unknown_gc_auth_value_refuses_to_start(tmp_path):
    d = tmp_path / "routes"
    d.mkdir()
    (d / "typo.py").write_text(
        "from starlette.responses import JSONResponse\n"
        "from starlette.routing import Route\n"
        "async def ep(request):\n    return JSONResponse({})\n"
        "ep.gc_auth = 'nobody'\n"
        "routes = [Route('/api/typo', ep)]\n",
        encoding="utf-8",
    )
    with pytest.raises(GCError, match="/api/typo.*gc_auth"):
        closed_app(tmp_path, routes_dir=d)
