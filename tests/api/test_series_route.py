"""ROY-662 步驟 2：GET /api/sessions/{session_id}/series（合約 Series）。

server 一律是 uvicorn 綁 127.0.0.1 的真埠（tests/api/conftest.py 的 LiveServer），用 HTTP 打。
序列檔由真的分析產生（pipeline.analyze_video＋假姿勢後端，SeriesObserver 由登記表自動掛上）。
"""

from __future__ import annotations

import http.client
import json

import httpx
import pytest

from groundedcoach import contracts
from groundedcoach.api.app import create_app
from groundedcoach.api.routes import series as series_route
from groundedcoach.config import Settings
from groundedcoach.pipeline import analyze_video
from groundedcoach.vision.video import probe
from tests.api.conftest import LiveServer
from tests.fixtures.llm.synth_video import write_synth_mp4


@pytest.fixture
def analyzed(api_settings, tmp_path):
    """假後端分析一支 13 秒的合成影片，序列檔寫在 api_settings.runs_dir 底下。"""
    video = write_synth_mp4(tmp_path / "synth13.mp4", seconds=13.0, w=160, h=120)
    settings = Settings(data_dir=tmp_path, runs_dir=api_settings.runs_dir, pose_model="fake")
    res = analyze_video(video, "bicep_curl", settings=settings)
    return res, probe(video)


def test_get_series_returns_contract_series_with_every_frame(api_settings, analyzed):
    res, info = analyzed
    sid = res.session["session_id"]
    assert res.session["series_ref"] == f"sessions/{sid}.series.json"
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.get(f"{srv.url}/api/sessions/{sid}/series")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    data = r.json()
    assert contracts.validate("series", data) == []
    assert data["session_id"] == sid
    assert len(data["frames"]) == info.n_frames  # 幀數＝分析的幀數（沒有跳幀）
    assert all(len(f["kp"]) == 17 and f["angles"] for f in data["frames"])
    assert len(data["reps"]) == len(res.session["reps"]) == 5
    for rep, row in zip(data["reps"], res.session["reps"], strict=True):
        assert (rep["t_start"], rep["t_end"]) == (row["t_start"], row["t_end"])
        assert [p["name"] for p in rep["phases"]] == ["ascent", "top", "descent", "bottom"]
    meta = {a["key"]: a for a in data["angle_meta"]}
    assert meta["elbow_angle_right"]["marker"] == "①"
    assert all({"marker", "anchor", "label"} <= set(a) for a in data["angle_meta"])
    assert "available" in data["track"]
    on_disk = json.loads((api_settings.runs_dir / res.session["series_ref"]).read_text("utf-8"))
    assert data == on_disk


def test_unknown_session_is_404(api_settings):
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.get(f"{srv.url}/api/sessions/nope-0001/series")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "series not found"}}


def test_traversal_session_id_is_404_without_reading(api_settings, monkeypatch):
    secret = api_settings.runs_dir / "secret.series.json"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text('{"leak": true}', encoding="utf-8")
    (api_settings.runs_dir / "sessions").mkdir(exist_ok=True)
    touched = []
    real = series_route._read
    monkeypatch.setattr(series_route, "_read", lambda p: touched.append(p) or real(p))

    with LiveServer(create_app(api_settings)) as srv:
        host, port = srv.url.removeprefix("http://").split(":")
        for raw in (
            "/api/sessions/../series",
            "/api/sessions/..%2Fsecret/series",
            "/api/sessions/..%2F..%2Fsecret/series",
            "/api/sessions/%2E%2E/series",
            "/api/sessions/.hidden/series",
            "/api/sessions/%5C..%5Csecret/series",
            "/api/sessions/a%00b/series",
        ):
            conn = http.client.HTTPConnection(host, int(port), timeout=5)
            conn.request("GET", raw)  # http.client 不正規化 ..，原樣送出
            resp = conn.getresponse()
            body = resp.read().decode()
            conn.close()
            assert resp.status == 404, (raw, body)
            assert "leak" not in body
    assert touched == []  # 不合法的 id 完全沒碰到檔案


def test_session_id_with_dots_and_cjk_is_served(api_settings):
    """session_id 來自影片檔名：寫得出來的（write_session 同一套規則）就讀得回來。"""
    sid = "深蹲 set.1-20261211T000000-ab12"
    path = api_settings.runs_dir / "sessions" / f"{sid}.series.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"ok": true}', encoding="utf-8")
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.get(f"{srv.url}/api/sessions/{sid}/series")
    assert r.status_code == 200 and r.json() == {"ok": True}
