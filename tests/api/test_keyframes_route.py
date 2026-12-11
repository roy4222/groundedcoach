"""取圖端點（D2a3，ROY-656）：GET /api/sessions/{session_id}/keyframes/{keyframe_id} 回 JPEG。

路徑以合約 C1 步驟 1 為準（contracts/README.md「端點」）；keyframe_id＝session 的 keyframes[].id。
已知會被擋：檔名含 ../、編碼過的 ..、絕對路徑、指到外面的 symlink → 404，而且沒有讀到資料夾外的檔。
app 用 D1e 的 create_app（端點檔自動註冊），經真的埠打 HTTP（tests/api/conftest.py 的 LiveServer）；
路徑用 http.client 原樣送出，字面的 ../ 不會先被 client 正規化掉。
"""

from __future__ import annotations

import hashlib
import http.client
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from groundedcoach.api.app import create_app, discover_routes
from groundedcoach.api.routes import keyframes as route
from groundedcoach.vision.keyframes import KeyframeObserver, purge
from tests.api.conftest import LiveServer
from tests.vision.test_keyframes import drive, synth_values

SECRET = b"TOP-SECRET-OUTSIDE-KEYFRAMES"
PATH = "/api/sessions/{session_id}/keyframes/{keyframe_id}"


def raw_get(url: str, path: str) -> tuple[int, str, bytes]:
    """http.client 不正規化 ..，路徑原樣送出；回 (狀態碼, content-type, body)。"""
    host, port = url.removeprefix("http://").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=5)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.getheader("content-type", ""), resp.read()
    finally:
        conn.close()


@pytest.fixture
def served(api_settings, tmp_path, monkeypatch):
    """runs 裡有一場 s1（2 下、6 張）；runs 外面放一個秘密檔，記下端點讀過哪些檔。"""
    runs = api_settings.runs_dir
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
    with LiveServer(create_app(api_settings)) as srv:
        yield SimpleNamespace(url=srv.url, runs=runs, kfs=kfs, read=read, tmp=tmp_path)


def test_route_file_is_registered_by_create_app():
    """D1e 掃 api/routes/ 註冊：只加檔、不改 app.py；路徑和合約 C1 步驟 1 一樣。"""
    paths = {getattr(r, "path", None) for r in discover_routes()}
    assert PATH in paths
    assert [r.path for r in route.routes] == [PATH]


def test_every_keyframe_is_served_as_jpeg(served):
    for kf in served.kfs:
        status, ctype, body = raw_get(served.url, f"/api/sessions/s1/keyframes/{kf['id']}")
        assert status == 200, kf["id"]
        assert ctype == "image/jpeg"
        assert hashlib.sha256(body).hexdigest() == kf["sha256"]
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
        "/api/sessions/s1/keyframes/../../sessions/s1.json",  # 字面的 ../
        "/api/sessions/s1/keyframes/..",
        "/api/sessions/../keyframes/rep1_bottom",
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
    status, _, body = raw_get(served.url, path)
    assert status == 404, path
    assert SECRET not in body
    assert served.read == []  # 一個檔都沒讀


def test_404_body_uses_contract_error_shape(served):
    status, ctype, body = raw_get(served.url, "/api/sessions/s1/keyframes/rep9_top")
    assert status == 404
    assert ctype == "application/json"
    assert json.loads(body) == {"error": {"code": "not_found", "message": "keyframe not found"}}


def test_purged_keyframes_are_gone(served):
    assert purge("s1", served.runs) == 6
    assert raw_get(served.url, "/api/sessions/s1/keyframes/rep1_bottom")[0] == 404
