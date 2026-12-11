"""取圖端點（D2a3，ROY-656）：GET /api/sessions/{session_id}/keyframes/{keyframe_id} 回 JPEG。

路徑以合約 C1 步驟 1 為準（contracts/README.md「端點」）；keyframe_id＝session 的 keyframes[].id。
已知會被擋：檔名含 ../、編碼過的 ..、絕對路徑、指到外面的 symlink → 404，而且沒有讀到資料夾外的檔。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from groundedcoach.api.routes import keyframes as route
from groundedcoach.vision.keyframes import KeyframeObserver
from tests.vision.test_keyframes import drive, synth_values

SECRET = b"TOP-SECRET-OUTSIDE-KEYFRAMES"


def make_app(runs: Path) -> Starlette:
    """ROY-682（D1e）合併前的替身：只掛這個端點檔的 routes，settings 只放 runs_dir。"""
    app = Starlette(routes=route.routes)
    app.state.settings = SimpleNamespace(runs_dir=runs)
    return app


@pytest.fixture
def served(tmp_path, monkeypatch):
    """runs 裡有一場 s1（2 下、6 張）；runs 外面放一個秘密檔，記下端點讀過哪些檔。"""
    runs = tmp_path / "runs"
    kfs = drive(KeyframeObserver("s1", runs), synth_values(2))["keyframes"]
    (runs / "sessions").mkdir(parents=True)
    (runs / "sessions" / "s1.json").write_bytes(SECRET)
    (tmp_path / "secret.jpg").write_bytes(SECRET)
    (runs / "keyframes" / "s1" / "secret.jpg").symlink_to(tmp_path / "secret.jpg")
    (runs / "keyframes" / "evil").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "rep1_bottom.jpg").write_bytes(SECRET)
    read: list[Path] = []
    real = route.read_keyframe

    def spy(path: Path) -> bytes:
        read.append(Path(path))
        return real(path)

    monkeypatch.setattr(route, "read_keyframe", spy)
    with TestClient(make_app(runs)) as client:
        yield SimpleNamespace(client=client, runs=runs, kfs=kfs, read=read, tmp=tmp_path)


def test_every_keyframe_is_served_as_jpeg(served):
    for kf in served.kfs:
        r = served.client.get(f"/api/sessions/s1/keyframes/{kf['id']}")
        assert r.status_code == 200, kf["id"]
        assert r.headers["content-type"] == "image/jpeg"
        assert hashlib.sha256(r.content).hexdigest() == kf["sha256"]
    assert len(served.read) == 6
    root = (served.runs / "keyframes").resolve()
    assert all(p.resolve().is_relative_to(root) for p in served.read)


@pytest.mark.parametrize(
    "path",
    [
        "/api/sessions/s1/keyframes/rep9_bottom",  # 沒有這張
        "/api/sessions/nope/keyframes/rep1_bottom",  # 沒有這場
        "/api/sessions/s1/keyframes/rep1_side",  # 不是合法的 id
        "/api/sessions/s1/keyframes/rep1_bottom.jpg",  # id 不帶副檔名
        "/api/sessions/s1/keyframes/secret",  # 資料夾裡的 symlink（不是我們寫的檔名）
        "/api/sessions/s1/keyframes/..%2F..%2Fsessions%2Fs1.json",  # 編碼過的 ../
        "/api/sessions/s1/keyframes/%2e%2e",  # 編碼過的 ..
        "/api/sessions/s1/keyframes/%2E%2E%2F%2E%2E%2Fsecret",  # 大寫編碼
        "/api/sessions/s1/keyframes/..%5C..%5Csecret",  # 反斜線
        "/api/sessions/%2e%2e/keyframes/rep1_bottom",  # session 是 ..
        "/api/sessions/..%2F..%2F/keyframes/rep1_bottom",
        "/api/sessions/evil/keyframes/rep1_bottom",  # session 資料夾是指到外面的 symlink
        "/api/sessions/s1/keyframes/%2Fetc%2Fpasswd",  # 絕對路徑
        "/api/sessions/%2Ftmp/keyframes/rep1_bottom",
        "/api/sessions/s1/keyframes/rep1_bottom%00",  # NUL
    ],
)
def test_traversal_and_unknown_ids_are_404_without_reading(served, path):
    r = served.client.get(path)
    assert r.status_code == 404, path
    assert SECRET not in r.content
    assert served.read == []  # 一個檔都沒讀


def test_404_body_uses_contract_error_shape(served):
    r = served.client.get("/api/sessions/s1/keyframes/rep9_top")
    assert r.status_code == 404
    assert r.json() == {"error": {"code": "not_found", "message": "keyframe not found"}}


def test_purged_keyframes_are_gone(served):
    from groundedcoach.vision.keyframes import purge

    assert purge("s1", served.runs) == 6
    assert served.client.get("/api/sessions/s1/keyframes/rep1_bottom").status_code == 404
