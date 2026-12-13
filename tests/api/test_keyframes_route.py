"""取圖端點（D2a3，ROY-656）：GET /api/sessions/{session_id}/keyframes/{keyframe_id} 回 JPEG。

路徑以合約 C1 步驟 1 為準（contracts/README.md「端點」）；keyframe_id＝session 的 keyframes[].id。
已知會被擋：檔名含 ../、編碼過的 ..、絕對路徑、指到外面的 symlink → 404，而且沒有讀到資料夾外的檔。
app 用 D1e 的 create_app（端點檔自動註冊），經真的埠打 HTTP（tests/api/conftest.py 的 LiveServer）；
路徑用 http.client 原樣送出，字面的 ../ 不會先被 client 正規化掉。
"""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.media_urls import signer_for
from groundedcoach.api.routes import keyframes as route
from groundedcoach.vision.keyframes import KeyframeObserver, purge
from tests.api.conftest import LiveServer
from tests.vision.test_keyframes import drive, synth_values

SECRET = b"TOP-SECRET-OUTSIDE-KEYFRAMES"
PATH = "/api/sessions/{session_id}/keyframes/{keyframe_id}"


def raw_get(url: str, path: str) -> tuple[int, str, bytes]:
    """http.client 不正規化 ..，路徑原樣送出；回 (狀態碼, content-type, body)。"""
    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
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
    # 進到端點的請求（路由有對到）收到的 session_id、keyframe_id
    resolved: list[tuple[str, str]] = []
    real_read, real_resolve = route.read_keyframe, route.resolve_keyframe

    def spy_read(path: Path) -> bytes:
        read.append(Path(path))
        return real_read(path)

    def spy_resolve(runs_dir, session_id, keyframe_id):
        resolved.append((session_id, keyframe_id))
        return real_resolve(runs_dir, session_id, keyframe_id)

    monkeypatch.setattr(route, "read_keyframe", spy_read)
    monkeypatch.setattr(route, "resolve_keyframe", spy_resolve)
    with LiveServer(create_app(api_settings)) as srv:
        yield SimpleNamespace(
            url=srv.url, runs=runs, kfs=kfs, read=read, resolved=resolved, tmp=tmp_path
        )


def test_route_is_served_by_the_app_create_app_builds(api_settings):
    """D1e 掃 api/routes/ 註冊：只加檔、不改 app.py；路徑和合約 C1 步驟 1 一樣。"""
    app = create_app(api_settings)
    gets = {r.path for r in app.routes if "GET" in (getattr(r, "methods", None) or ())}
    assert PATH in gets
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


# 第二欄＝誰擋：handler＝路由對到、進端點後由 resolve_keyframe 擋；router＝uvicorn 把 %2F 解成 /
# 或字面的 ../ 多出段數，路由對不到、端點沒被呼叫。兩種都要 404、而且一個檔都沒讀。
@pytest.mark.parametrize(
    ("path", "layer"),
    [
        ("/api/sessions/s1/keyframes/rep9_bottom", "handler"),  # 沒有這張
        ("/api/sessions/nope/keyframes/rep1_bottom", "handler"),  # 沒有這場
        ("/api/sessions/s1/keyframes/rep1_side", "handler"),  # 不是合法的 id
        ("/api/sessions/s1/keyframes/rep1_bottom.jpg", "handler"),  # id 不帶副檔名
        ("/api/sessions/s1/keyframes/secret", "handler"),  # 資料夾裡的 symlink（不是我們寫的檔名）
        ("/api/sessions/s1/keyframes/..", "handler"),  # 字面的 ..（keyframe_id）
        ("/api/sessions/../keyframes/rep1_bottom", "handler"),  # 字面的 ..（session_id）
        ("/api/sessions/s1/keyframes/%2e%2e", "handler"),  # 編碼過的 ..
        ("/api/sessions/%2e%2e/keyframes/rep1_bottom", "handler"),  # session 是編碼過的 ..
        ("/api/sessions/%2E%2E/keyframes/rep1_bottom", "handler"),  # 大寫編碼
        ("/api/sessions/s1/keyframes/..%5C..%5Csecret", "handler"),  # 反斜線
        ("/api/sessions/evil/keyframes/rep1_bottom", "handler"),  # session 資料夾是外指的 symlink
        ("/api/sessions/s1/keyframes/rep1_bottom%00", "handler"),  # NUL
        ("/api/sessions/s1/keyframes/../../sessions/s1.json", "router"),  # 字面的 ../
        ("/api/sessions/s1/keyframes/..%2F..%2Fsessions%2Fs1.json", "router"),  # 編碼過的 ../
        ("/api/sessions/s1/keyframes/%2E%2E%2F%2E%2E%2Fsecret", "router"),  # 大寫編碼的 ../
        ("/api/sessions/..%2F..%2F/keyframes/rep1_bottom", "router"),
        ("/api/sessions/s1/keyframes/%2Fetc%2Fpasswd", "router"),  # 絕對路徑
        ("/api/sessions/%2Ftmp/keyframes/rep1_bottom", "router"),
    ],
)
def test_traversal_and_unknown_ids_are_404_without_reading(served, path, layer):
    status, _, body = raw_get(served.url, path)
    assert status == 404, path
    assert SECRET not in body
    assert served.read == []  # 一個檔都沒讀
    assert len(served.resolved) == (1 if layer == "handler" else 0), served.resolved


def test_symlink_swapped_in_after_the_check_is_not_followed(served, monkeypatch):
    """檢查完、讀檔前，檔案被換成指到外面的 symlink → 讀檔不跟 symlink（O_NOFOLLOW），回 404。"""
    real_resolve = route.resolve_keyframe

    def swap_after_check(runs_dir, session_id, keyframe_id):
        path = real_resolve(runs_dir, session_id, keyframe_id)
        path.unlink()
        path.symlink_to(served.tmp / "secret.jpg")
        return path

    monkeypatch.setattr(route, "resolve_keyframe", swap_after_check)
    status, _, body = raw_get(served.url, "/api/sessions/s1/keyframes/rep1_bottom")
    assert status == 404
    assert SECRET not in body


def test_404_body_uses_contract_error_shape(served):
    status, ctype, body = raw_get(served.url, "/api/sessions/s1/keyframes/rep9_top")
    assert status == 404
    assert ctype == "application/json"
    assert json.loads(body) == {"error": {"code": "not_found", "message": "keyframe not found"}}


def test_purged_keyframes_are_gone(served):
    assert purge("s1", served.runs) == 6
    assert raw_get(served.url, "/api/sessions/s1/keyframes/rep1_bottom")[0] == 404


def test_keyframes_still_need_the_demo_code_not_open_not_signed(api_settings, monkeypatch):
    """PM 第 3 輪第 2 項（/stream 報告的關鍵幀 401）修在前端：帶示範碼 fetch、轉 object URL。
    端點本身不放寬：守門開著時，沒帶碼、碼錯、拿影片的簽名器簽關鍵幀路徑（端點是 code，不收簽名）都 401。"""
    monkeypatch.setenv("GC_API_OPEN", "0")
    monkeypatch.setenv("GC_API_KEYS", "kf-test-code-619")
    settings = dataclasses.replace(api_settings, open=False)
    drive(KeyframeObserver("s1", settings.runs_dir), synth_values(1))
    assert route.get_keyframe.__dict__.get("gc_auth", "code") == "code"
    app = create_app(settings)
    path = "/api/sessions/s1/keyframes/rep1_bottom"
    with LiveServer(app) as srv:
        none = httpx.get(srv.url + path)
        wrong = httpx.get(srv.url + path, headers={"Authorization": "Bearer nope"})
        signed = httpx.get(srv.url + signer_for(app).sign(path))
        ok = httpx.get(srv.url + path, headers={"Authorization": "Bearer kf-test-code-619"})
    for r in (none, wrong, signed):
        assert r.status_code == 401, r.text
        assert r.json()["error"]["code"] == "unauthorized"
    assert ok.status_code == 200 and ok.headers["content-type"] == "image/jpeg"
    assert ok.content[:3] == b"\xff\xd8\xff"
