"""D8b1（ROY-620）：影片的時效簽名網址＋影片端點（Range）。

PM 12/11 定案：真後端每個 /api 都要示範碼，但網頁的 <video> 帶不了標頭，所以 session 的
media.video_url 是有時效的簽名網址。已知會被擋的輸入：沒碼也沒簽名、簽名被改、exp 被改、
換到別的路徑、過期 → 401；帶對的東西（簽名網址或示範碼）會過。
關鍵幀照 #76 的取圖端點、只認示範碼（PM 12/11 19:20：合約不加 keyframe_urls）。

全部經真的埠打 HTTP（守門開著、預設關門，tests/guard/conftest.py 的 serve）。
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from groundedcoach.api import media_urls
from groundedcoach.api.media_urls import BAD, EXPIRED, MISSING, OK, MediaSigner, load_ttl_sec
from groundedcoach.errors import GCError
from tests.api.conftest import REAL_CONTRACTS, ApiProcess, contract_errors, needs_zod, zod_errors
from tests.guard.conftest import ALLOWED_ORIGIN, CODE, bearer, upload

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64 + b"\xff\xd9"
FIXTURE = REAL_CONTRACTS / "fixtures" / "session" / "bicep_curl.json"


def write_session(runs_dir: Path, sid: str) -> dict:
    s = json.loads(FIXTURE.read_text(encoding="utf-8"))
    s["session_id"] = sid
    (runs_dir / "sessions").mkdir(parents=True, exist_ok=True)
    (runs_dir / "sessions" / f"{sid}.json").write_text(json.dumps(s), encoding="utf-8")
    kf = runs_dir / "keyframes" / sid
    kf.mkdir(parents=True, exist_ok=True)
    (kf / "rep1_bottom.jpg").write_bytes(JPEG)
    return s


def uploaded_session(srv, runs_dir: Path, video: Path) -> str:
    """真的上傳一支影片（後端存進 uploads/<job_id>/），再放一份這個 job 的 session。"""
    r = upload(srv.url, video, bearer())
    assert r.status_code == 202, r.text
    sid = "s_" + r.json()["job_id"].removeprefix("job_")
    write_session(runs_dir, sid)
    return sid


def app_of(srv):
    return srv.server.config.app


def get_session(srv, sid: str) -> dict:
    r = httpx.get(f"{srv.url}/api/sessions/{sid}", headers=bearer())
    assert r.status_code == 200, r.text
    return r.json()


def q(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


# ---- 簽名器本身 ----


def test_signer_accepts_only_its_own_path_and_exp():
    now = [1_000_000.0]
    s = MediaSigner(key=b"k" * 32, ttl_sec=60, clock=lambda: now[0])
    url = s.sign("/api/sessions/s_1/video")
    path, _, query = url.partition("?")
    assert path == "/api/sessions/s_1/video" and q(url)["exp"] == "1000060"
    assert s.verify(path, query) == OK
    assert s.verify(path, query.encode()) == OK
    assert s.verify("/api/sessions/s_2/video", query) == BAD  # 換路徑
    assert s.verify(path, query.replace("exp=1000060", "exp=1000061")) == BAD  # 改到期時間
    assert s.verify(path, query[:-1] + ("0" if query[-1] != "0" else "1")) == BAD  # 改簽名
    assert s.verify(path, "") == MISSING
    assert s.verify(path, query + "&" + query) == BAD  # 重複的參數
    assert s.verify(path, "exp=abc&sig=00") == BAD
    # 非 ASCII 的數字、太長的數字、非 ASCII 的簽名：回 BAD，不丟例外（之前會讓守門回 500）
    assert s.verify(path, "exp=%C2%B2&sig=" + q(url)["sig"]) == BAD
    assert s.verify(path, "exp=" + "9" * 5000 + "&sig=" + q(url)["sig"]) == BAD
    assert s.verify(path, "exp=1000060&sig=%C3%A9") == BAD
    assert s.verify(path, query.upper().replace("EXP", "exp").replace("SIG", "sig")) == BAD
    assert MediaSigner(key=b"x" * 32).verify(path, query) == BAD  # 別的金鑰（例：後端重開）
    now[0] += 60
    assert s.verify(path, query) == EXPIRED
    assert "k" * 8 not in repr(s)


def test_ttl_env(monkeypatch):
    assert load_ttl_sec({}) == 3600
    assert load_ttl_sec({"GC_MEDIA_URL_TTL_SEC": "120"}) == 120
    for bad in ("0", "-5", "1.5", "abc", "86401"):
        with pytest.raises(GCError, match="GC_MEDIA_URL_TTL_SEC"):
            load_ttl_sec({"GC_MEDIA_URL_TTL_SEC": bad})


# ---- 經守門：先紅後綠 ----


def test_video_needs_code_or_signed_url_and_plays_with_range(serve, runs_dir, tiny_mp4):
    body = tiny_mp4.read_bytes()
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        bare = f"{srv.url}/api/sessions/{sid}/video"
        # 紅：瀏覽器的 <video> 不帶碼 → 401
        r = httpx.get(bare)
        assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"

        t0 = int(time.time())
        s = get_session(srv, sid)
        assert contract_errors("session", s) == []
        url, exp_at = s["media"]["video_url"], s["media"]["expires_at"]
        assert url.startswith(f"/api/sessions/{sid}/video?exp=")
        exp = int(q(url)["exp"])
        assert t0 + 3600 <= exp <= int(time.time()) + 3600
        assert exp_at == media_urls.iso_utc(exp) and exp_at.endswith("Z")

        # 綠：同一個網址不帶碼就取得到
        r = httpx.get(srv.url + url, headers={"Origin": ALLOWED_ORIGIN})
        assert r.status_code == 200, r.text
        assert r.content == body
        assert r.headers["content-type"] == "video/mp4"
        assert r.headers["accept-ranges"] == "bytes"
        assert r.headers["cache-control"] == "no-store"
        assert r.headers["access-control-allow-origin"] == ALLOWED_ORIGIN

        # iPhone Safari 先送 Range：回 206
        r = httpx.get(srv.url + url, headers={"Range": "bytes=0-99"})
        assert r.status_code == 206, r.text
        assert r.content == body[:100]
        assert r.headers["content-range"] == f"bytes 0-99/{len(body)}"

        # 帶示範碼（api:check、腳本）照樣可以
        assert httpx.get(bare, headers=bearer()).content == body


def test_signature_is_bound_to_path_and_expiry(serve, runs_dir, tiny_mp4):
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        url = get_session(srv, sid)["media"]["video_url"]
        path, _, query = url.partition("?")
        sig, exp = q(url)["sig"], q(url)["exp"]
        kf_path = f"/api/sessions/{sid}/keyframes/rep1_bottom"

        tampered = [
            f"{path}?exp={exp}&sig={'0' * len(sig)}",  # 改簽名
            f"{path}?exp={int(exp) + 3600}&sig={sig}",  # 延長到期時間
            f"/api/sessions/s_other/video?{query}",  # 別場
        ]
        tampered += [
            f"{path}?exp=%C2%B2&sig={sig}",  # 非 ASCII 的數字
            f"{path}?exp={'9' * 5000}&sig={sig}",  # int() 吃不下的長度
            f"{path}?exp={exp}&sig=%C3%A9",  # 非 ASCII 的簽名
        ]
        for u in tampered:
            r = httpx.get(srv.url + u)
            assert r.status_code == 401, (u, r.text)
            assert r.json()["error"]["message"] == "invalid media link signature"
            assert r.headers["www-authenticate"].lower().startswith("bearer")

        # 關鍵幀不吃簽名（#76 的端點照舊只認示範碼）：影片的簽名拿去取關鍵幀 → 401
        for u in (kf_path, f"{kf_path}?{query}", media_urls.signer_for(app_of(srv)).sign(kf_path)):
            assert httpx.get(srv.url + u).status_code == 401, u
        r = httpx.get(srv.url + kf_path, headers=bearer())
        assert r.status_code == 200 and r.content == JPEG

        # 過期（把簽名器的時鐘撥到到期之後）
        signer = media_urls.signer_for(app_of(srv))
        real_clock = signer.clock
        signer.clock = lambda: real_clock() + 3601
        try:
            r = httpx.get(srv.url + url)
        finally:
            signer.clock = real_clock
        assert r.status_code == 401
        assert "expired" in r.json()["error"]["message"]
        assert httpx.get(srv.url + url).status_code == 200


def test_bad_signatures_are_not_counted_as_wrong_codes(serve, runs_dir, tiny_mp4):
    """猜碼上限（一分鐘 10 次）只算送錯的示範碼；簽名猜不到，被擋的簽名不拖累同一來源。"""
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        for _ in range(12):
            r = httpx.get(f"{srv.url}/api/sessions/{sid}/video?exp=9999999999&sig=00")
            assert r.status_code == 401
        assert httpx.get(srv.url + "/api/test/private", headers=bearer()).status_code == 200
        # 送錯的碼照算：帶錯碼＋壞簽名，第 11 次起 429
        codes = [
            httpx.get(
                f"{srv.url}/api/sessions/{sid}/video?exp=1&sig=00", headers=bearer("wrong")
            ).status_code
            for _ in range(11)
        ]
        assert codes[:10] == [401] * 10 and codes[10] == 429


def test_no_video_means_null_media_and_404(serve, runs_dir, tiny_mp4):
    with serve() as srv:
        write_session(runs_dir, "s_no_upload")  # 有 session、沒有上傳的 job
        s = get_session(srv, "s_no_upload")
        assert s["media"] == {"video_url": None, "expires_at": None}
        r = httpx.get(f"{srv.url}/api/sessions/s_no_upload/video", headers=bearer())
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"

        # 上傳了但影片已被清掉（D7a3）：media 兩欄 null；取影片照合約回 410 media_expired
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        url = get_session(srv, sid)["media"]["video_url"]
        shutil.rmtree(runs_dir / "uploads" / ("job_" + sid.removeprefix("s_")))
        assert get_session(srv, sid)["media"] == {"video_url": None, "expires_at": None}
        for r in (
            httpx.get(f"{srv.url}/api/sessions/{sid}/video", headers=bearer()),
            httpx.get(srv.url + url),  # 先前拿到、還沒過期的簽名網址
        ):
            assert r.status_code == 410, r.text
            assert r.json()["error"]["code"] == "media_expired"


def test_expires_at_is_capped_by_retention(serve, runs_dir, tiny_mp4, monkeypatch):
    """保存期限比簽名短時，expires_at 照清檔時間（網址到那時就不能用了）。"""
    monkeypatch.setenv("GC_RETENTION_HOURS", "0.01")  # 36 秒
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        t0 = time.time()
        url = get_session(srv, sid)["media"]["video_url"]
        assert int(q(url)["exp"]) <= t0 + 37
        assert httpx.get(srv.url + url).status_code == 200


def test_normalized_video_preferred_and_symlinks_ignored(serve, runs_dir, tiny_mp4, tmp_path):
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        up = runs_dir / "uploads" / ("job_" + sid.removeprefix("s_"))
        secret = tmp_path / "secret.mp4"
        secret.write_bytes(b"TOP-SECRET")
        (up / "normalized.mp4").symlink_to(secret)
        r = httpx.get(f"{srv.url}/api/sessions/{sid}/video", headers=bearer())
        assert r.status_code == 200 and r.content == tiny_mp4.read_bytes()  # 不跟 symlink

        (up / "normalized.mp4").unlink()
        (up / "normalized.mp4").write_bytes(b"NORMALIZED")
        r = httpx.get(f"{srv.url}/api/sessions/{sid}/video", headers=bearer())
        assert r.status_code == 200 and r.content == b"NORMALIZED"


def test_access_log_keeps_no_signature(serve, runs_dir, tiny_mp4):
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        url = get_session(srv, sid)["media"]["video_url"]
        assert httpx.get(srv.url + url).status_code == 200
    raw = (runs_dir / "api_access.jsonl").read_text(encoding="utf-8")
    assert q(url)["sig"] not in raw and "sig=" not in raw
    lines = [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
    assert any(ln["path"] == f"/api/sessions/{sid}/video" and ln["status"] == 200 for ln in lines)


@pytest.mark.parametrize("level", [None, "debug"])
def test_console_log_keeps_no_signature(tmp_path, tiny_mp4, level):
    """審查第 1 輪：uvicorn 預設的存取紀錄會把整個網址（含 ?exp=…&sig=…）印到主控台。
    起真的 `python -m groundedcoach.api`（預設 log 等級＝info；debug 也查），打一次簽名網址，
    主控台輸出裡不得有 sig=。每次呼叫照樣記在 api_access.jsonl（不含查詢字串）。"""
    runs_dir = tmp_path / "runs"
    env = {"GC_API_KEYS": CODE, "GC_API_RUNNER": "fixture"}
    proc = ApiProcess(runs_dir, tmp_path / "api.log", **env)
    if level is None:
        proc.env.pop("GC_API_LOG_LEVEL")  # ApiProcess 預設設成 warning；這裡要看沒設時的樣子
    else:
        proc.env["GC_API_LOG_LEVEL"] = level
    proc.start()
    try:
        r = upload(proc.url, tiny_mp4, bearer())
        assert r.status_code == 202, r.text
        job_id = r.json()["job_id"]
        deadline = time.monotonic() + 30
        while httpx.get(f"{proc.url}/api/jobs/{job_id}", headers=bearer()).json()["state"] not in (
            "done",
            "failed",
        ):
            assert time.monotonic() < deadline, "job not finished"
            time.sleep(0.05)
        sid = "s_" + job_id.removeprefix("job_")
        write_session(runs_dir, sid)  # job 跑完才放，fixture runner 不會再蓋掉
        r = httpx.get(f"{proc.url}/api/sessions/{sid}", headers=bearer())
        assert r.status_code == 200, r.text
        url = r.json()["media"]["video_url"]
        assert "sig=" in url
        assert httpx.get(proc.url + url).status_code == 200
    finally:
        proc.stop()
    console = proc.log()
    assert "[api] http://127.0.0.1:" in console  # 有抓到主控台輸出
    assert q(url)["sig"] not in console and "sig=" not in console, console
    raw = (runs_dir / "api_access.jsonl").read_text(encoding="utf-8")
    assert "sig=" not in raw
    lines = [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
    assert any(ln["path"] == f"/api/sessions/{sid}/video" and ln["status"] == 200 for ln in lines)


@needs_zod
def test_signed_session_passes_zod(serve, runs_dir, tiny_mp4, tmp_path):
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        s = get_session(srv, sid)
    assert zod_errors("Session", s, tmp_path / "zod") == []


def test_code_is_never_in_signed_urls(serve, runs_dir, tiny_mp4):
    with serve() as srv:
        sid = uploaded_session(srv, runs_dir, tiny_mp4)
        raw = json.dumps(get_session(srv, sid))
    assert CODE not in raw
