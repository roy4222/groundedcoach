"""診斷頁與上傳結果（ROY-630 X6a）：沒設 GC_LIVE_PROBE=1 一律 404；上傳寫進 runs/probe/。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.testclient import TestClient

from groundedcoach.api.routes import live_probe
from groundedcoach.config import load_settings

RESULT = {
    "device": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Safari/604.1",
    "transport": "webrtc",
    "width": 640,
    "height": 480,
    "fps_target": 15,
    "candidate": {"local": "host", "remote": "host", "path": "direct"},
    "latency_ms": {"n": 3, "p50": 81.0, "p95": 120.0, "min": 70.0, "max": 120.0},
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    """只掛這個端點檔的小 app；404 的格式和 D1e 一樣（{error:{code,message}}）。"""

    async def not_found(request, exc: HTTPException):
        return JSONResponse(
            {"error": {"code": "not_found", "message": exc.detail}}, status_code=exc.status_code
        )

    monkeypatch.delenv("GC_LIVE_PROBE", raising=False)
    monkeypatch.delenv("GC_PROBE_RESULT_MAX_KB", raising=False)
    app = Starlette(routes=live_probe.routes, exception_handlers={HTTPException: not_found})
    app.state.settings = SimpleNamespace(runs_dir=tmp_path)
    return TestClient(app)


def test_page_and_upload_do_not_exist_unless_probe_is_on(client, monkeypatch, tmp_path):
    off_page = client.get("/api/live/probe")
    off_upload = client.post("/api/live/probe/results", json=RESULT)
    unknown = client.get("/api/live/no-such-path")
    assert off_page.status_code == off_upload.status_code == unknown.status_code == 404
    assert off_page.json() == unknown.json()
    assert not (tmp_path / "probe").exists()

    monkeypatch.setenv("GC_LIVE_PROBE", "1")
    on = client.get("/api/live/probe?synthetic=1&transport=ws")
    assert on.status_code == 200
    assert on.headers["content-type"].startswith("text/html")
    assert on.headers["cache-control"] == "no-store"
    assert "Live probe" in on.text and "probe_echo" in on.text
    assert "playsinline" in on.text and "muted" in on.text  # 手機的 video 要有這兩個


def test_upload_writes_one_json_under_runs_probe(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GC_LIVE_PROBE", "1")
    r = client.post("/api/live/probe/results", json=RESULT)
    assert r.status_code == 201
    files = list((tmp_path / "probe").glob("*.json"))
    assert [f"probe/{f.name}" for f in files] == [r.json()["file"]]
    assert "_webrtc_" in files[0].name
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert {k: saved[k] for k in RESULT} == RESULT
    assert saved["received_at"].endswith("+00:00")
    assert not list((tmp_path / "probe").glob(".*"))  # 沒留下暫存檔


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        ({"device": ""}, "device"),
        ({"transport": "carrier-pigeon"}, "transport"),
        ({"width": "640"}, "width"),
        ({"height": 10}, "height"),
        ({"width": True}, "width"),
        ({"latency_ms": None}, "latency_ms"),
    ],
)
def test_upload_rejects_results_missing_the_basics(client, monkeypatch, tmp_path, change, fragment):
    monkeypatch.setenv("GC_LIVE_PROBE", "1")
    r = client.post("/api/live/probe/results", json={**RESULT, **change})
    assert r.status_code == 400
    assert fragment in r.json()["error"]["message"]
    assert not list((tmp_path / "probe").glob("*.json"))


def test_upload_rejects_non_json_and_oversized_bodies(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GC_LIVE_PROBE", "1")
    assert client.post("/api/live/probe/results", content=b"{nope").status_code == 400
    assert client.post("/api/live/probe/results", json=[RESULT]).status_code == 400
    monkeypatch.setenv("GC_PROBE_RESULT_MAX_KB", "1")
    big = {**RESULT, "latency_samples_ms": list(range(2000))}
    r = client.post("/api/live/probe/results", json=big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "too_large"

    def chunks():  # 沒有 Content-Length、邊送邊算
        yield json.dumps(big).encode()

    assert client.post("/api/live/probe/results", content=chunks()).status_code == 413
    assert not (tmp_path / "probe").exists()


def test_auth_marks_for_the_d7a1_guard():
    assert live_probe.page.gc_auth == "none"  # 瀏覽器開網址帶不了標頭
    assert live_probe.save_result.gc_auth == "code"


def test_full_app_with_guard_404_then_200_and_upload_needs_the_demo_code(tmp_path, monkeypatch):
    """D1e（app）與 D7a1（守門）都合併後才跑：驗收第 2、4 步的狀態碼。"""
    pytest.importorskip("groundedcoach.api.app", reason="D1e (ROY-682) not merged")
    pytest.importorskip("groundedcoach.api.security", reason="D7a1 (ROY-672) not merged")
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import ApiSettings

    for name in ("GC_API_OPEN", "GC_CORS_ORIGINS", "GC_LIVE_PROBE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_API_KEYS", "probe-test-code")
    settings = ApiSettings(runs_dir=tmp_path, exercises_dir=load_settings().exercises_dir)
    with TestClient(create_app(settings, runner=lambda *a, **k: None)) as c:
        assert c.get("/api/live/probe").status_code == 404
        monkeypatch.setenv("GC_LIVE_PROBE", "1")
        assert c.get("/api/live/probe").status_code == 200
        assert c.post("/api/live/probe/results", json=RESULT).status_code == 401
        auth = {"authorization": "Bearer probe-test-code"}
        r = c.post("/api/live/probe/results", json=RESULT, headers=auth)
        assert r.status_code == 201, r.text
        assert (tmp_path / r.json()["file"]).is_file()


def test_a_bad_size_limit_gives_a_structured_error(client, monkeypatch, tmp_path):
    monkeypatch.setenv("GC_LIVE_PROBE", "1")
    monkeypatch.setenv("GC_PROBE_RESULT_MAX_KB", "512k")
    r = client.post("/api/live/probe/results", json=RESULT)
    assert r.status_code == 500
    assert "GC_PROBE_RESULT_MAX_KB" in r.json()["error"]["message"]
    assert not (tmp_path / "probe").exists()
