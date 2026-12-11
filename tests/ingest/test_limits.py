"""設定與 GET /api/limits（驗收 7）：回的數字等於設定值，預設 95 MB、60 秒；05_ingest 站擋的秒數
和 /api/limits 告訴前端的是同一個來源（groundedcoach.api.limits）。端點本身的格式檢查在 tests/api/test_limits.py。
"""

from __future__ import annotations

import httpx
import pytest

from groundedcoach.api import limits as L
from groundedcoach.api.app import create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.ingest import IngestSettingsError, load_ingest_settings
from tests.api.conftest import LiveServer, contract_errors

VARS = ("GC_INGEST_MAX_SIDE", "GC_INGEST_TIMEOUT_SEC", "GC_INGEST_KEEP_ORIGINAL",
        L.ENV_MAX_BYTES, L.ENV_MAX_DURATION_SEC, L.ENV_ACCEPTED_TYPES)  # fmt: skip


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in VARS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GC_API_OPEN", "1")


def test_defaults():
    s = load_ingest_settings({})
    assert (s.max_duration_sec, s.max_side, s.timeout_sec, s.keep_original) == (
        60.0,
        720,
        300.0,
        False,
    )


@pytest.mark.parametrize(
    ("env", "name"),
    [
        ({"GC_INGEST_MAX_SIDE": "0"}, "GC_INGEST_MAX_SIDE"),
        ({"GC_INGEST_TIMEOUT_SEC": "-1"}, "GC_INGEST_TIMEOUT_SEC"),
        ({"GC_INGEST_KEEP_ORIGINAL": "maybe"}, "GC_INGEST_KEEP_ORIGINAL"),
    ],
)
def test_bad_values_are_rejected_not_defaulted(env, name):
    with pytest.raises(IngestSettingsError, match=name):
        load_ingest_settings(env)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        (L.ENV_MAX_DURATION_SEC, "sixty"),
        (L.ENV_MAX_DURATION_SEC, "601"),
        (L.ENV_MAX_BYTES, "100000000"),  # 超過 C1c 的上限：/api/limits 回 500，這一站也不收
    ],
)
def test_bad_upload_limit_is_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(IngestSettingsError, match=name):
        load_ingest_settings()


class _NoJobs:
    """這幾條只打 /api/limits，不跑工作。"""

    kind = "none"


@pytest.fixture
def server(tmp_path):
    settings = ApiSettings(runs_dir=tmp_path / "runs", exercises_dir=EXERCISES_DIR, open=True)
    with LiveServer(create_app(settings, runner=_NoJobs())) as srv:
        yield srv


def test_limits_endpoint_defaults(server):
    r = httpx.get(server.url + "/api/limits", timeout=5)
    assert r.status_code == 200
    body = r.json()
    assert body == {
        "max_bytes": 95_000_000,
        "max_duration_sec": 60,
        "accepted_types": ["video/mp4", "video/quicktime", "video/webm"],
    }
    assert contract_errors("limits", body) == []
    assert load_ingest_settings().max_duration_sec == body["max_duration_sec"]


def test_endpoint_and_station_follow_the_same_setting(server, monkeypatch):
    monkeypatch.setenv(L.ENV_MAX_DURATION_SEC, "45")
    monkeypatch.setenv(L.ENV_MAX_BYTES, "1000000")
    body = httpx.get(server.url + "/api/limits", timeout=5).json()
    assert (body["max_bytes"], body["max_duration_sec"]) == (1_000_000, 45)
    assert load_ingest_settings().max_duration_sec == 45.0
