"""D7a1 守門：每個守門各有一個已知會被擋的輸入，也測同一條路帶對的東西會過。

全部經真的埠打 HTTP（D1e 的 LiveServer）；不換掉驗證函式、不關守門（開放模式只在
test_open_mode_* 裡測「哪些照常」）。
"""

from __future__ import annotations

import json
import socket

import httpx
import pytest
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect as ws_connect

from tests.guard.conftest import (
    ALLOWED_ORIGIN,
    CODE,
    OTHER_CODE,
    OTHER_ORIGIN,
    bearer,
    key_id,
    upload,
)

MB = 1_000_000  # 和 guard_settings.MB 一樣用十進位


def access_lines(runs_dir) -> list[dict]:
    p = runs_dir / "api_access.jsonl"
    if not p.exists():
        return []
    return [json.loads(ln) for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def big_file(tmp_path, size: int):
    p = tmp_path / "big.mp4"
    p.write_bytes(b"\0" * size)
    return p


def multipart_stream(boundary: str, payload_bytes: int):
    """沒有 Content-Length 的分塊上傳（httpx 收到 iterator 就用 chunked）。"""
    yield (
        f'--{boundary}\r\nContent-Disposition: form-data; name="exercise"\r\n\r\n'
        f'bicep_curl\r\n--{boundary}\r\nContent-Disposition: form-data; name="user_id"\r\n\r\n'
        f'demo_novice\r\n--{boundary}\r\nContent-Disposition: form-data; name="video"; '
        f'filename="big.mp4"\r\nContent-Type: video/mp4\r\n\r\n'
    ).encode()
    chunk = b"\0" * 65536
    for _ in range(payload_bytes // len(chunk)):
        yield chunk
    yield f"\r\n--{boundary}--\r\n".encode()


# ---- 1：示範碼 ----


def test_no_code_401_wrong_code_401_right_code_202(serve, tiny_mp4):
    with serve() as srv:
        r = httpx.post(srv.url + "/api/jobs")
        assert r.status_code == 401, r.text
        assert r.json()["error"]["code"] == "unauthorized"
        assert r.headers["www-authenticate"].lower().startswith("bearer")

        assert upload(srv.url, tiny_mp4, bearer("not-the-code")).status_code == 401
        assert upload(srv.url, tiny_mp4, {"Authorization": CODE}).status_code == 401  # 沒有 Bearer
        r = upload(srv.url, tiny_mp4, bearer())
        assert r.status_code == 202, r.text
        assert r.json()["job_id"]


def test_any_configured_code_works_and_unknown_api_path_needs_code(serve, monkeypatch):
    monkeypatch.setenv("GC_API_KEYS", f"{CODE}, {OTHER_CODE}")
    with serve() as srv:
        # 沒碼時不洩漏端點存不存在：一律 401；有碼才看得到 404
        assert httpx.get(srv.url + "/api/no-such-thing").status_code == 401
        assert httpx.get(srv.url + "/api/no-such-thing", headers=bearer()).status_code == 404
        r = httpx.get(srv.url + "/api/test/private", headers=bearer(OTHER_CODE))
        assert r.status_code == 200 and r.json() == {"who": "private"}


def test_repeated_wrong_codes_get_429_even_with_the_right_code(serve):
    with serve() as srv:
        codes = [
            httpx.get(srv.url + "/api/test/private", headers=bearer(f"guess-{i}"))
            for i in range(10)
        ]
        assert [r.status_code for r in codes] == [401] * 10
        r = httpx.get(srv.url + "/api/test/private", headers=bearer())
        assert r.status_code == 429, r.text
        assert r.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(r.headers["retry-after"]) <= 60
        # 別的來源不受影響
        other = {**bearer(), "Cf-Connecting-Ip": "198.51.100.4"}
        assert httpx.get(srv.url + "/api/test/private", headers=other).status_code == 200


# ---- 2：限流 ----


def test_sixth_upload_in_a_minute_is_429_with_retry_after(serve, tiny_mp4):
    with serve() as srv:
        codes = [upload(srv.url, tiny_mp4, bearer()).status_code for _ in range(5)]
        assert codes == [202] * 5
        r = upload(srv.url, tiny_mp4, bearer())
        assert r.status_code == 429, r.text
        assert r.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(r.headers["retry-after"]) <= 60
        assert "5" in r.json()["error"]["message"]
        # 來源看 Cf-Connecting-Ip：另一個訪客還能傳
        r = upload(srv.url, tiny_mp4, {**bearer(), "Cf-Connecting-Ip": "203.0.113.7"})
        assert r.status_code == 202, r.text


def test_calls_per_minute_limit(serve, monkeypatch):
    monkeypatch.setenv("GC_RATE_CALLS_PER_MIN", "3")
    with serve() as srv:
        got = [
            httpx.get(srv.url + "/api/test/private", headers=bearer()).status_code for _ in range(4)
        ]
        assert got == [200, 200, 200, 429]


# ---- 3：大小上限 ----


def test_too_large_upload_413_states_limit(serve, monkeypatch, tmp_path, runs_dir):
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", str(MB))
    big = big_file(tmp_path, 2 * MB)
    with serve() as srv:
        r = upload(srv.url, big, bearer())
        assert r.status_code == 413, r.text
        err = r.json()["error"]
        assert err["code"] == "too_large"
        assert "1 MB" in err["message"] and str(MB) in err["message"]
        # 大小在示範碼之前檢查：沒碼的超大請求也是 413
        assert upload(srv.url, big).status_code == 413
    assert not (runs_dir / "uploads").exists() or not any((runs_dir / "uploads").iterdir())


def test_chunked_upload_without_content_length_is_cut_at_limit(serve, monkeypatch, runs_dir):
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", str(MB))
    b = "gcboundary"
    with serve() as srv:
        r = httpx.post(
            srv.url + "/api/jobs",
            content=multipart_stream(b, 3 * MB),
            headers={**bearer(), "Content-Type": f"multipart/form-data; boundary={b}"},
            timeout=30,
        )
        assert "content-length" not in r.request.headers
        assert r.status_code == 413, r.text
        assert r.json()["error"]["code"] == "too_large"
    assert not (runs_dir / "jobs").exists()


def test_upload_just_under_limit_passes(serve, monkeypatch, tiny_mp4):
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", str(tiny_mp4.stat().st_size + 4096))
    with serve() as srv:
        assert upload(srv.url, tiny_mp4, bearer()).status_code == 202


def declared_only(url: str, length: int) -> tuple[int, dict]:
    """只送表頭、宣告 Content-Length 卻不送 body：守門要在讀 body 前就回（不必真的傳 95 MB）。"""
    host, port = url.removeprefix("http://").split(":")
    head = (
        f"POST /api/jobs HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {CODE}\r\n"
        f"Content-Type: video/mp4\r\nContent-Length: {length}\r\nConnection: close\r\n\r\n"
    )
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        sock.sendall(head.encode("ascii"))
        raw = b""
        while chunk := sock.recv(65536):
            raw += chunk
    status_line, _, rest = raw.partition(b"\r\n")
    return int(status_line.split()[1]), json.loads(rest.partition(b"\r\n\r\n")[2])


def test_default_limit_is_the_one_get_api_limits_reports(serve):
    """上限只有一個來源（ROY-667 的 load_limits）：沒設變數時守門擋的就是 /api/limits 的預設值。"""
    with serve() as srv:
        limit = httpx.get(srv.url + "/api/limits", headers=bearer()).json()["max_bytes"]
        status, body = declared_only(srv.url, limit + 1)
    assert limit == 95 * MB  # Boss 12/10：單檔 95 MB；C1c 的 Limits 範例同值
    assert status == 413 and body["error"]["code"] == "too_large"
    assert f"95 MB ({limit} bytes)" in body["error"]["message"]


def test_bad_limit_env_starts_but_lets_nothing_in(serve, monkeypatch, tiny_mp4, runs_dir):
    """照 ROY-667：上限設錯時程序照常起來、GET /api/limits 回 500；守門也回 500，不收任何上傳。"""
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", "120000000")  # 超過 C1c 的 99,000,000
    with serve() as srv:
        r = upload(srv.url, tiny_mp4, bearer())
        assert r.status_code == 500, r.text
        assert r.json()["error"]["code"] == "internal"
        assert httpx.get(srv.url + "/api/limits", headers=bearer()).status_code == 500
    assert not (runs_dir / "jobs").exists()


# ---- 4：MCP 不對外（假的 /mcp，不靠 D1g）----


def test_mcp_local_200_forwarded_404(serve):
    with serve() as srv:
        r = httpx.get(srv.url + "/mcp")
        assert r.status_code == 200 and r.json() == {"fake_mcp": True}
        for hdr in ({"Cf-Connecting-Ip": "203.0.113.9"}, {"X-Forwarded-For": "203.0.113.9"}):
            r = httpx.get(srv.url + "/mcp", headers={**hdr, **bearer()})
            assert r.status_code == 404, (hdr, r.text)
            assert r.json()["error"]["code"] == "not_found"
        r = httpx.post(srv.url + "/mcp", headers={"Cf-Connecting-Ip": "203.0.113.9"})
        assert r.status_code == 404
        # 轉送進來的 /api/ 照常（有碼就過）
        r = httpx.get(srv.url + "/api/health", headers={"Cf-Connecting-Ip": "203.0.113.9"})
        assert r.status_code == 200


# ---- 6：健康檢查公開；gc_auth 標記 ----


def test_health_needs_no_code(serve):
    with serve() as srv:
        r = httpx.get(srv.url + "/api/health")
        assert r.status_code == 200 and r.json()["status"] == "ok"


def test_gc_auth_markers(serve):
    with serve() as srv:
        assert httpx.get(srv.url + "/api/test/public").json() == {"who": "public"}
        assert httpx.get(srv.url + "/api/test/live").json() == {"who": "live"}
        assert httpx.get(srv.url + "/api/test/private").status_code == 401
        ws = srv.url.replace("http://", "ws://")
        with ws_connect(ws + "/api/test/ws-live") as c:
            assert c.recv(timeout=5) == "live"
        with pytest.raises(InvalidStatus) as e:
            ws_connect(ws + "/api/test/ws-private").close()
        assert e.value.response.status_code == 403
        with ws_connect(ws + "/api/test/ws-private", additional_headers=bearer()) as c:
            assert c.recv(timeout=5) == "private"


# ---- 7：瀏覽器預檢 ----


def preflight(url: str, origin: str) -> httpx.Response:
    return httpx.options(
        url + "/api/jobs",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


def test_preflight_allowed_origin_ok_without_code(serve):
    with serve() as srv:
        r = preflight(srv.url, ALLOWED_ORIGIN)
        assert r.status_code in (200, 204), r.text
        assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
        allowed = [h.strip().lower() for h in r.headers["access-control-allow-headers"].split(",")]
        assert "authorization" in allowed
        methods = {m.strip() for m in r.headers["access-control-allow-methods"].split(",")}
        assert {"GET", "POST", "PUT", "DELETE"} <= methods  # 合約 §4＋即時結束場次的 DELETE


def test_preflight_other_origin_gets_no_allow_headers(serve):
    with serve() as srv:
        r = preflight(srv.url, OTHER_ORIGIN)
        assert r.status_code not in (200, 204)
        leaked = [h for h in r.headers if h.lower().startswith("access-control-allow")]
        assert leaked == [], dict(r.headers)


def test_browser_can_read_guard_errors(serve, tiny_mp4):
    """401／429 也帶 CORS 標頭，前端才讀得到錯誤與 Retry-After。"""
    with serve() as srv:
        o = {"Origin": ALLOWED_ORIGIN}
        r = httpx.post(srv.url + "/api/jobs", headers=o)
        assert r.status_code == 401
        assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
        for _ in range(5):
            upload(srv.url, tiny_mp4, {**o, **bearer()})
        r = upload(srv.url, tiny_mp4, {**o, **bearer()})
        assert r.status_code == 429
        assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
        assert "retry-after" in r.headers["access-control-expose-headers"].lower()


# ---- 9：存取紀錄 ----


def test_access_log_one_line_per_call_without_the_code(serve, runs_dir, tiny_mp4):
    with serve() as srv:
        calls = [
            httpx.get(srv.url + "/api/health"),
            httpx.post(srv.url + "/api/jobs"),
            upload(srv.url, tiny_mp4, bearer()),
            httpx.get(srv.url + "/api/test/private", headers=bearer("wrong-code")),
            httpx.get(srv.url + "/mcp", headers={"Cf-Connecting-Ip": "203.0.113.9"}),
            preflight(srv.url, ALLOWED_ORIGIN),
        ]
        statuses = [r.status_code for r in calls]
        lines = access_lines(runs_dir)
    assert statuses == [200, 401, 202, 401, 404, 200]
    assert len(lines) == len(calls)
    assert [ln["status"] for ln in lines] == statuses
    for ln in lines:
        assert set(ln) == {"ts", "method", "path", "status", "ms", "key_id"}
        assert ln["ts"].endswith("Z") and isinstance(ln["ms"], int) and ln["ms"] >= 0
    assert [(ln["method"], ln["path"]) for ln in lines] == [
        ("GET", "/api/health"),
        ("POST", "/api/jobs"),
        ("POST", "/api/jobs"),
        ("GET", "/api/test/private"),
        ("GET", "/mcp"),
        ("OPTIONS", "/api/jobs"),
    ]
    assert [ln["key_id"] for ln in lines] == [None, None, key_id(CODE), None, None, None]
    raw = (runs_dir / "api_access.jsonl").read_text(encoding="utf-8")
    assert CODE not in raw and "wrong-code" not in raw and "Bearer" not in raw


# ---- GC_API_OPEN=1：不查碼、不限流；大小、來源、/mcp、紀錄照常 ----


def test_open_mode_skips_code_and_rate_but_keeps_the_rest(
    serve, monkeypatch, tmp_path, runs_dir, tiny_mp4
):
    monkeypatch.setenv("GC_UPLOAD_MAX_BYTES", str(MB))
    monkeypatch.delenv("GC_API_KEYS")
    big = big_file(tmp_path, 2 * MB)
    with serve(open=True) as srv:
        assert [upload(srv.url, tiny_mp4).status_code for _ in range(7)] == [202] * 7
        assert upload(srv.url, big).status_code == 413
        r = httpx.get(srv.url + "/mcp", headers={"Cf-Connecting-Ip": "203.0.113.9"})
        assert r.status_code == 404
        r = preflight(srv.url, OTHER_ORIGIN)
        assert not [h for h in r.headers if h.lower().startswith("access-control-allow")]
        assert len(access_lines(runs_dir)) == 10  # 紀錄在回應送完之前就寫好


# ---- GC_API_NO_CODE=1（ROY-784）：不查示範碼，限流照常 ----


def test_no_code_mode_skips_code_but_keeps_rate_limits(serve, monkeypatch, tiny_mp4):
    monkeypatch.delenv("GC_API_KEYS")
    monkeypatch.setenv("GC_API_NO_CODE", "1")
    monkeypatch.setenv("GC_RATE_CALLS_PER_MIN", "3")
    with serve() as srv:
        got = [httpx.get(srv.url + "/api/test/private").status_code for _ in range(4)]
        assert got == [200, 200, 200, 429]  # 不帶碼也過；呼叫次數照樣限
        codes = [upload(srv.url, tiny_mp4).status_code for _ in range(6)]
        assert codes == [202] * 5 + [429]  # 第 6 次上傳照樣 429


# ---- /api/health 的 auth（ROY-784）：前端靠它決定要不要顯示示範碼欄位 ----


def test_health_reports_whether_a_code_is_needed(serve, monkeypatch):
    with serve() as srv:
        assert httpx.get(srv.url + "/api/health").json()["auth"] == "code"
    monkeypatch.delenv("GC_API_KEYS")
    monkeypatch.setenv("GC_API_NO_CODE", "1")
    with serve() as srv:
        assert httpx.get(srv.url + "/api/health").json()["auth"] == "none"
    monkeypatch.delenv("GC_API_NO_CODE")
    with serve(open=True) as srv:
        assert httpx.get(srv.url + "/api/health").json()["auth"] == "none"
