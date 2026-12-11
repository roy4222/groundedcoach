"""設定與 GET /api/limits（驗收 7）：回的數字等於設定值，預設 95 MB、60 秒；格式照 C1c 的 Limits。"""

from __future__ import annotations

import json

import httpx
import pytest
from jsonschema import Draft202012Validator

from groundedcoach.api.app import create_app
from groundedcoach.api.settings import ApiSettings
from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.ingest import IngestSettingsError, load_ingest_settings, load_limits
from tests.api.conftest import LiveServer

VARS = ("GC_UPLOAD_MAX_SEC", "GC_INGEST_MAX_SIDE", "GC_INGEST_TIMEOUT_SEC",
        "GC_INGEST_KEEP_ORIGINAL", "GC_UPLOAD_MAX_BYTES")  # fmt: skip
LIMITS_SCHEMA = REPO_ROOT / "contracts" / "schema" / "limits.schema.json"  # C1c 合併後才有


def limits_errors(obj: dict) -> list[str]:
    """照 C1c contracts/src/limits.ts 驗。正本匯出檔在就用它；還沒合併時照票面同一組規則手驗。"""
    if LIMITS_SCHEMA.is_file():
        doc = json.loads(LIMITS_SCHEMA.read_text(encoding="utf-8"))
        schema = {**doc, "$ref": "#/$defs/Limits"} if "Limits" in doc.get("$defs", {}) else doc
        return [e.message for e in Draft202012Validator(schema).iter_errors(obj)]
    errs = []
    if set(obj) != {"max_bytes", "max_duration_sec", "accepted_types"}:
        errs.append(f"keys {sorted(obj)}")
    mb = obj.get("max_bytes")
    if not (isinstance(mb, int) and 1 <= mb <= 99_000_000):
        errs.append(f"max_bytes {mb!r}")
    sec = obj.get("max_duration_sec")
    if not (isinstance(sec, int | float) and 1 <= sec <= 600):
        errs.append(f"max_duration_sec {sec!r}")
    types = obj.get("accepted_types")
    if not (isinstance(types, list) and types and all(str(t).startswith("video/") for t in types)):
        errs.append(f"accepted_types {types!r}")
    return errs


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
    assert load_limits({})["max_bytes"] == 95_000_000


@pytest.mark.parametrize(
    ("env", "name"),
    [
        ({"GC_UPLOAD_MAX_SEC": "sixty"}, "GC_UPLOAD_MAX_SEC"),
        ({"GC_UPLOAD_MAX_SEC": "601"}, "GC_UPLOAD_MAX_SEC"),
        ({"GC_INGEST_MAX_SIDE": "0"}, "GC_INGEST_MAX_SIDE"),
        ({"GC_INGEST_TIMEOUT_SEC": "-1"}, "GC_INGEST_TIMEOUT_SEC"),
        ({"GC_INGEST_KEEP_ORIGINAL": "maybe"}, "GC_INGEST_KEEP_ORIGINAL"),
    ],
)
def test_bad_values_are_rejected_not_defaulted(env, name):
    with pytest.raises(IngestSettingsError, match=name):
        load_ingest_settings(env)


def test_max_bytes_only_matters_to_limits():
    """D7a1 的變數設錯，只讓 /api/limits 回 500；05_ingest 站不讀它，工作照跑。"""
    env = {"GC_UPLOAD_MAX_BYTES": "100000000"}  # 超過 C1c 的上限（Cloudflare 100 MB 再留表頭）
    with pytest.raises(IngestSettingsError, match="GC_UPLOAD_MAX_BYTES"):
        load_limits(env)
    assert load_ingest_settings(env).max_duration_sec == 60.0


class _NoJobs:
    """這幾條只打 /api/limits，不跑工作（fixture runner 要 C1 步驟 2 的範例報告，與本票無關）。"""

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
    assert limits_errors(body) == []


def test_limits_endpoint_follows_settings(server, monkeypatch):
    monkeypatch.setenv("GC_UPLOAD_MAX_SEC", "45")
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", "1000000")
    body = httpx.get(server.url + "/api/limits", timeout=5).json()
    assert (body["max_bytes"], body["max_duration_sec"]) == (1_000_000, 45)
    assert limits_errors(body) == []


def test_limits_endpoint_bad_setting_is_contract_error(server, monkeypatch):
    monkeypatch.setenv("GC_UPLOAD_MAX_SEC", "sixty")
    r = httpx.get(server.url + "/api/limits", timeout=5)
    assert r.status_code == 500
    assert r.json()["error"]["code"] == "internal"
    assert "GC_UPLOAD_MAX_SEC" in r.json()["error"]["message"]
