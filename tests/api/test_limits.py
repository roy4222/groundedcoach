"""GET /api/limits（ROY-667，合約 C1c 的 Limits）：值只有一個來源 groundedcoach.api.limits。

真的開埠（conftest 的 LiveServer），用 httpx 打 HTTP。
"""

from __future__ import annotations

import json

import httpx
import pytest

from groundedcoach.api import limits as L
from groundedcoach.api.app import create_app
from groundedcoach.errors import GCError
from tests.api.conftest import REAL_CONTRACTS, LiveServer, contract_errors, needs_zod, zod_errors

ENVS = (L.ENV_MAX_BYTES, L.ENV_MAX_DURATION_SEC, L.ENV_ACCEPTED_TYPES)


@pytest.fixture(autouse=True)
def _no_limit_env(monkeypatch):
    for name in ENVS:
        monkeypatch.delenv(name, raising=False)


def _get(api_settings) -> httpx.Response:
    with LiveServer(create_app(api_settings)) as srv:
        return httpx.get(srv.url + "/api/limits", timeout=5)


def test_default_matches_contract_mock_and_frontend_fallback(api_settings, tmp_path):
    r = _get(api_settings)
    assert r.status_code == 200, r.text
    body = r.json()
    # 合約 mock 的值＝前端讀不到 /api/limits 時的備用值（src/web/.../upload/checks.ts 的 DEFAULT_LIMITS）
    mock = json.loads((REAL_CONTRACTS / "fixtures" / "limits" / "default.json").read_text())
    assert body == mock
    assert body == L.load_limits().to_json()
    assert contract_errors("limits", body) == []


@needs_zod
def test_default_passes_zod(api_settings, tmp_path):
    assert zod_errors("Limits", _get(api_settings).json(), tmp_path / "zod") == []


def test_caps_match_contract_schema():
    """合約的上限（Cloudflare 100 MB 減 1 MB、600 秒）和這裡擋的一樣。"""
    schema = json.loads((REAL_CONTRACTS / "schema" / "limits.schema.json").read_text())
    props = schema["$defs"]["Limits"]["properties"]
    assert L.MAX_BYTES_CAP == props["max_bytes"]["maximum"] == 99_000_000
    assert L.MAX_DURATION_CAP_SEC == props["max_duration_sec"]["maximum"]
    assert {"pattern": "^" + L.MIME_RE.pattern.replace("/", "\\/") + "$"} in props[
        "accepted_types"
    ]["items"]["allOf"]


def test_endpoint_serves_the_same_values_the_backend_reads(api_settings, monkeypatch):
    """改環境變數 → 端點和 load_limits()（後端擋上傳讀的）一起變：同一個來源。"""
    monkeypatch.setenv(L.ENV_MAX_BYTES, "50000000")
    monkeypatch.setenv(L.ENV_MAX_DURATION_SEC, "45")
    monkeypatch.setenv(L.ENV_ACCEPTED_TYPES, " video/mp4 , video/webm ")
    r = _get(api_settings)
    assert r.status_code == 200, r.text
    expected = {
        "max_bytes": 50_000_000,
        "max_duration_sec": 45,
        "accepted_types": ["video/mp4", "video/webm"],
    }
    assert r.json() == expected
    assert L.load_limits().to_json() == expected
    assert contract_errors("limits", r.json()) == []


def test_contract_edges_are_accepted(monkeypatch):
    monkeypatch.setenv(L.ENV_MAX_BYTES, "99000000")
    monkeypatch.setenv(L.ENV_MAX_DURATION_SEC, "600")
    assert L.load_limits().to_json()["max_bytes"] == 99_000_000
    monkeypatch.setenv(L.ENV_MAX_BYTES, "1")
    monkeypatch.setenv(L.ENV_MAX_DURATION_SEC, "1")
    got = L.load_limits().to_json()
    assert (got["max_bytes"], got["max_duration_sec"]) == (1, 1)
    assert contract_errors("limits", got) == []


BAD_ENV = [
    (L.ENV_MAX_BYTES, "99000001"),  # 超過 Cloudflare 上限減 multipart 餘裕
    (L.ENV_MAX_BYTES, "100000000"),
    (L.ENV_MAX_BYTES, "0"),
    (L.ENV_MAX_BYTES, "-5"),
    (L.ENV_MAX_BYTES, "1_000"),
    (L.ENV_MAX_BYTES, "+1000"),
    (L.ENV_MAX_BYTES, "1e6"),
    (L.ENV_MAX_BYTES, "９５"),
    (L.ENV_MAX_BYTES, "95MB"),
    (L.ENV_MAX_BYTES, "1" * 5000),  # 太長：int() 本身會丟 ValueError，要先擋成 GCError
    (L.ENV_MAX_DURATION_SEC, "601"),
    (L.ENV_MAX_DURATION_SEC, "0"),
    (L.ENV_MAX_DURATION_SEC, "1.5"),
    (L.ENV_ACCEPTED_TYPES, "image/png"),
    (L.ENV_ACCEPTED_TYPES, "video/mp4,Video/MP4"),
    (L.ENV_ACCEPTED_TYPES, "video/"),
    (L.ENV_ACCEPTED_TYPES, ","),
    (L.ENV_ACCEPTED_TYPES, "video/mp4;codecs=avc1"),
]


@pytest.mark.parametrize(("name", "value"), BAD_ENV)
def test_bad_env_is_refused_naming_the_variable(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(GCError) as e:
        L.load_limits()
    assert str(e.value).startswith(name)  # 訊息指出是哪個變數錯


def test_bad_env_answers_500_not_an_out_of_contract_limit(api_settings, monkeypatch):
    monkeypatch.setenv(L.ENV_MAX_BYTES, "120000000")
    r = _get(api_settings)
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"
    assert contract_errors("error", r.json()) == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_bytes": True},
        {"max_bytes": 1.0},
        {"max_duration_sec": 0},
        {"accepted_types": ()},
        {"accepted_types": ["video/mp4"]},
        {"accepted_types": ("video/mp4\n",)},
    ],
)
def test_limits_object_refuses_out_of_contract_values(kwargs):
    with pytest.raises(GCError):
        L.Limits(**kwargs)
