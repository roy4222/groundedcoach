"""WebRTC 信令端點與連線伺服器插槽（ROY-640 D7b2）。

第 4 步（先紅後綠）用真的 app（D1e 的 create_app＋D7a1 的守門）：不帶示範碼問伺服器清單回 401、
不存在的 live_id 送提案回 404、都帶對才回 200。守門沒裝時那幾條 skip（不拿假的守門充數）。
其他條件（400、已結束回 404、500、STUN 設定、一項一檔的掃描）不需要守門，用只有這兩個端點的 app 測。
錯誤代碼只用合約代碼表（contracts/src/errors.ts），C1f 第 7 節。
"""

from __future__ import annotations

import asyncio
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from starlette.applications import Starlette

from groundedcoach.api.routes import live_rtc
from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from groundedcoach.stream import ice_providers
from groundedcoach.stream.hub import LiveHub
from groundedcoach.stream.settings import LiveSettings
from groundedcoach.stream.transports import load_transports, webrtc

CODE = "test-code-640"
NO_SUCH_LIVE_ID = "nosuchlive_0123456789"  # 格式對（C1f LiveId），但沒有這一場
HAS_AIORTC = importlib.util.find_spec("aiortc") is not None
HAS_GUARD = importlib.util.find_spec("groundedcoach.api.security") is not None
C1F_SCHEMA = REPO_ROOT / "contracts" / "schema" / "live_event.schema.json"


def c1f(name: str):
    """C1f（ROY-623）匯出的 JSON Schema 裡的一個定義；合約還沒合併就 skip。"""
    if not C1F_SCHEMA.is_file():
        pytest.skip("C1f contract (contracts/schema/live_event.schema.json) is not merged yet")
    return _c1f(name)


def c1f_errors(name: str, doc) -> list[str]:
    """照 C1f 驗一份文件；合約還沒合併就不驗（回空清單），測試其他部分照跑。"""
    if not C1F_SCHEMA.is_file():
        return []
    return [f"{list(e.path)}: {e.message}" for e in _c1f(name).iter_errors(doc)]


def _c1f(name: str):
    import json

    from jsonschema import Draft202012Validator

    defs = json.loads(C1F_SCHEMA.read_text(encoding="utf-8"))["$defs"]
    return Draft202012Validator({"$ref": f"#/$defs/{name}", "$defs": defs})


async def _offer_sdp(video: bool = True) -> tuple[object, str]:
    """用 aiortc 產一份真的連線提案（手機送的那種，含影像軌和 gc-events 通道）。"""
    from aiortc import RTCConfiguration, RTCPeerConnection, VideoStreamTrack

    pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    if video:
        pc.addTrack(VideoStreamTrack())
    pc.createDataChannel(webrtc.EVENTS_LABEL)
    await pc.setLocalDescription(await pc.createOffer())
    return pc, pc.localDescription.sdp


def _bare_app(hub: LiveHub) -> Starlette:
    app = Starlette(routes=live_rtc.routes)
    app.state.live_hub = hub
    return app


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _hub(**kw) -> LiveHub:
    return LiveHub(
        LiveSettings(stall_sec=3.0, idle_close_sec=30.0, resume_sec=10.0),
        transports={"webrtc": webrtc.WebRTCTransport(providers=kw.pop("providers", []))},
        **kw,
    )


# ---- 端點標記（D7a1 的守門讀這個屬性）與自動註冊 ----


def test_endpoints_are_marked_for_the_guard():
    assert live_rtc.get_ice.gc_auth == "code"  # 問伺服器清單要示範碼
    assert live_rtc.post_offer.gc_auth == "live_id"  # 送提案靠 live_id
    paths = {(r.path, tuple(sorted(r.methods))) for r in live_rtc.routes}
    assert ("/api/live/rtc/ice", ("GET", "HEAD")) in paths
    assert ("/api/live/rtc/offer", ("POST",)) in paths


def test_webrtc_transport_is_discovered_without_aiortc_import():
    transports = load_transports()
    assert isinstance(transports.get("webrtc"), webrtc.WebRTCTransport)


# ---- 第 4 步：先紅後綠，用真的 app 和守門 ----


@pytest.fixture
def guarded_app(tmp_path, monkeypatch):
    if not HAS_GUARD:
        pytest.skip("D7a1 guard (groundedcoach.api.security) is not installed yet")
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import ApiSettings
    from groundedcoach.config import load_settings

    monkeypatch.setenv("GC_API_KEYS", CODE)
    monkeypatch.delenv("GC_API_OPEN", raising=False)
    monkeypatch.setenv("GC_STUN_URLS", "none")  # 測試機可能沒有對外網路
    settings = ApiSettings(
        runs_dir=tmp_path / "runs", exercises_dir=load_settings().exercises_dir, open=False
    )
    return create_app(settings, runner=SimpleNamespace(kind="none"))  # 不跑上傳工作


def test_red_then_green_through_guard(guarded_app):
    asyncio.run(_red_then_green(guarded_app, real_offer=HAS_AIORTC))


async def _red_then_green(app, real_offer: bool) -> None:
    auth = {"Authorization": f"Bearer {CODE}"}
    async with _client(app) as c:
        r = await c.get(live_rtc.ICE_PATH)
        assert r.status_code == 401, r.text  # 不帶示範碼
        r = await c.get(live_rtc.ICE_PATH, headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401, r.text
        r = await c.get(live_rtc.ICE_PATH, headers=auth)
        assert r.status_code == 200 and r.json() == {"iceServers": [], "expires_at": None}

        r = await c.post(
            live_rtc.OFFER_PATH, json={"live_id": NO_SUCH_LIVE_ID, "sdp": "v=0", "type": "offer"}
        )
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"

        r = await c.post(
            "/api/live/sessions",
            json={"exercise": "bicep_curl", "user_id": "route_test"},
            headers=auth,
        )
        assert r.status_code == 201, r.text
        live_id = r.json()["live_id"]
        if not real_offer:
            return
        pc, sdp = await _offer_sdp()
        try:
            offer = {"live_id": live_id, "type": "offer", "sdp": sdp, "rotate": None}
            assert c1f_errors("RtcOffer", offer) == []  # 測試送的就是合約的形狀
            r = await c.post(live_rtc.OFFER_PATH, json=offer)
            assert r.status_code == 200, r.text  # 送提案不用示範碼，靠 live_id
            ans = r.json()
            assert c1f_errors("RtcAnswer", ans) == []
            assert ans["type"] == "answer" and ans["sdp"].startswith("v=0")
            assert "a=recvonly" in ans["sdp"]  # 後端只收不送影像
        finally:
            await pc.close()
            from groundedcoach.api.routes.live import get_hub

            hub = get_hub(app)
            await hub.transports["webrtc"].aclose()
            await hub.aclose()


# ---- 不需要守門的條件 ----


def test_ice_lists_default_stun_and_scanned_providers(monkeypatch):
    monkeypatch.delenv("GC_STUN_URLS", raising=False)
    hub = _hub(providers=ice_providers.load_providers())

    async def go():
        async with _client(_bare_app(hub)) as c:
            r = await c.get(live_rtc.ICE_PATH)
        assert r.status_code == 200
        body = r.json()
        assert body == {
            "iceServers": [{"urls": ["stun:stun.cloudflare.com:3478"]}],
            "expires_at": None,
        }
        assert c1f_errors("IceServers", body) == []

    asyncio.run(go())


def test_stun_urls_setting():
    f = ice_providers.stun_urls_from_env
    assert f({}) == ice_providers.DEFAULT_STUN_URLS
    assert f({"GC_STUN_URLS": "  "}) == ice_providers.DEFAULT_STUN_URLS
    assert f({"GC_STUN_URLS": "none"}) == ()
    assert f({"GC_STUN_URLS": "stun:a.example:3478, stuns:b.example:5349"}) == (
        "stun:a.example:3478",
        "stuns:b.example:5349",
    )
    with pytest.raises(GCError, match="GC_STUN_URLS"):
        f({"GC_STUN_URLS": "turn:a.example:3478"})


def test_provider_scan_adds_one_file_one_source(tmp_path: Path, capsys):
    """加來源只加檔（D7b4 的 TURN 會這樣加）；壞掉的來源跳過，STUN 照樣回。"""
    (tmp_path / "turn.py").write_text(
        "class P:\n"
        "    async def ice_servers(self):\n"
        "        return [\n"
        "            {'urls': 'turn:t.example:3478', 'username': 'u', 'credential': 'c',\n"
        "             'expires_at': '2026-12-11T13:00:00+08:00', 'ttl': 3600},\n"
        "            {'urls': ['turns:t.example:5349'], 'username': 'u2', 'credential': 'c2',\n"
        "             'expires_at': '2026-12-11T04:30:00Z'},\n"
        "        ]\n"
        "def make_provider():\n"
        "    return P()\n",
        encoding="utf-8",
    )
    # 格式不對的來源整個跳過：TURN 沒憑證、有憑證沒到期時間、只給 username
    for i, entry in enumerate(
        [
            "{'urls': ['turn:x.example:3478']}",
            "{'urls': ['turn:x.example:3478'], 'username': 'u', 'credential': 'c'}",
            "{'urls': ['stun:x.example:3478'], 'username': 'u'}",
        ]
    ):
        (tmp_path / f"y{i}.py").write_text(
            "class P:\n"
            "    async def ice_servers(self):\n"
            f"        return [{entry}]\n"
            "def make_provider():\n"
            "    return P()\n",
            encoding="utf-8",
        )
    (tmp_path / "unset.py").write_text("def make_provider():\n    return None\n", encoding="utf-8")
    (tmp_path / "zbroken.py").write_text(
        "class P:\n"
        "    async def ice_servers(self):\n"
        "        raise RuntimeError('secret-should-not-print')\n"
        "def make_provider():\n"
        "    return P()\n",
        encoding="utf-8",
    )
    (tmp_path / "_private.py").write_text("raise SystemExit('must not be imported')\n")
    providers = ice_providers.load_providers(tmp_path, env={"GC_STUN_URLS": "stun:s.example:3478"})
    assert len(providers) == 6  # STUN、turn、y0–y2、zbroken；unset 回 None 不算
    servers = asyncio.run(ice_providers.gather_ice_servers(providers))
    assert servers == [
        {"urls": ["stun:s.example:3478"]},
        {
            "urls": ["turn:t.example:3478"],
            "username": "u",
            "credential": "c",
            "expires_at": "2026-12-11T13:00:00+08:00",
        },
        {
            "urls": ["turns:t.example:5349"],
            "username": "u2",
            "credential": "c2",
            "expires_at": "2026-12-11T04:30:00Z",
        },
    ]
    body = ice_providers.ice_response(servers)  # 到期時間取最早的；清單項不帶 expires_at
    assert body["expires_at"] == "2026-12-11T04:30:00Z"
    assert [sorted(e) for e in body["iceServers"]] == [
        ["urls"],
        ["credential", "urls", "username"],
        ["credential", "urls", "username"],
    ]
    assert c1f_errors("IceServers", body) == []
    err = capsys.readouterr().err
    assert "P failed: RuntimeError" in err and "secret-should-not-print" not in err


def test_provider_file_without_factory_is_rejected(tmp_path: Path):
    (tmp_path / "bad.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(GCError, match="make_provider"):
        ice_providers.load_providers(tmp_path, env={})


def test_error_codes_are_in_contract_table():
    """端點回的錯誤代碼和狀態碼都在合約代碼表（contracts/src/errors.ts）裡，C1f 第 7 節。"""
    src = (REPO_ROOT / "contracts" / "src" / "errors.ts").read_text(encoding="utf-8")
    block = src.split("export const ERROR_CODES = {", 1)[1].split("} as const", 1)[0]
    table = {c: int(st) for c, st in re.findall(r"^\s+(\w+): \{ status: (\d+),", block, re.M)}
    assert table, "errors.ts 的格式變了，讀不到代碼表"
    route_src = Path(live_rtc.__file__).read_text(encoding="utf-8")
    calls = re.findall(r"return _error\(\s*([^,]+),\s*(\S+?),", route_src)
    assert calls and all(st.isdigit() and c.startswith('"') for st, c in calls), (
        calls
    )  # 都寫死才查得到
    used = {(int(st), c.strip('"')) for st, c in calls}
    assert {c for _, c in used} == {"bad_request", "not_found", "internal"}
    assert sorted((st, c) for st, c in used if table.get(c) != st) == []


def test_offer_validation_errors():
    async def go():
        hub = _hub()
        live = await hub.create("bicep_curl", "route_test")
        base = {"live_id": live.live_id, "sdp": "v=0", "type": "offer"}
        async with _client(_bare_app(hub)) as c:
            cases = [
                (b"not json", 400, "bad_request"),
                ([1, 2], 400, "bad_request"),
                ({**base, "live_id": None}, 400, "bad_request"),
                ({**base, "live_id": "short"}, 400, "bad_request"),  # 不合 C1f LiveId
                ({**base, "live_id": NO_SUCH_LIVE_ID}, 404, "not_found"),
                ({**base, "extra": 1}, 400, "bad_request"),  # C1f RtcOffer 是 strictObject
                ({**base, "rotate": "90"}, 400, "bad_request"),
                ({**base, "rotate": False}, 400, "bad_request"),
                ({**base, "type": "answer"}, 400, "bad_request"),
                ({**base, "sdp": ""}, 400, "bad_request"),
                ({**base, "sdp": "x" * (live_rtc.MAX_SDP_CHARS + 1)}, 400, "bad_request"),
                ({**base, "rotate": 45}, 400, "bad_request"),
                ({**base, "rotate": True}, 400, "bad_request"),
            ]
            for body, status, code in cases:
                kw = {"content": body} if isinstance(body, bytes) else {"json": body}
                r = await c.post(live_rtc.OFFER_PATH, **kw)
                assert (r.status_code, r.json()["error"]["code"]) == (status, code), body
            await hub.close(live.live_id, "deleted")
            r = await c.post(live_rtc.OFFER_PATH, json=base)  # 那一場已結束：C1f 回 404
            assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
            assert "ended" in r.json()["error"]["message"]
        await hub.aclose()

    asyncio.run(go())


def test_offer_without_aiortc_is_500(monkeypatch):
    monkeypatch.setattr(webrtc, "available", lambda: False)

    async def go():
        hub = _hub()
        live = await hub.create("bicep_curl", "route_test")
        async with _client(_bare_app(hub)) as c:
            r = await c.post(
                live_rtc.OFFER_PATH, json={"live_id": live.live_id, "sdp": "v=0", "type": "offer"}
            )
        assert r.status_code == 500 and r.json()["error"]["code"] == "internal"
        assert "webrtc is unavailable" in r.json()["error"]["message"]
        assert live.state == "waiting"  # 沒接上總機
        await hub.aclose()

    asyncio.run(go())


@pytest.mark.skipif(not HAS_AIORTC, reason="needs the live extra: uv sync --extra live")
def test_bad_offers_do_not_touch_the_hub():
    async def go():
        hub = _hub()
        live = await hub.create("bicep_curl", "route_test")
        pc, sdp_no_video = await _offer_sdp(video=False)
        await pc.close()
        pc, sdp = await _offer_sdp()
        await pc.close()
        # 沒等候選位址收集完就送（trickle 的做法）：C1f 說要擋
        sdp_no_candidates = "".join(
            ln for ln in sdp.splitlines(keepends=True) if not ln.startswith("a=candidate:")
        )
        cases = [
            ("v=0 garbage\r\na=candidate:1 1 udp 1 127.0.0.1 9 typ host\r\n", "cannot parse"),
            (sdp_no_video, "no video"),
            (sdp_no_candidates, "no a=candidate"),
        ]
        async with _client(_bare_app(hub)) as c:
            for bad, why in cases:
                r = await c.post(
                    live_rtc.OFFER_PATH, json={"live_id": live.live_id, "sdp": bad, "type": "offer"}
                )
                err = r.json()["error"]
                assert (r.status_code, err["code"]) == (400, "bad_request"), r.text
                assert why in err["message"], r.text
        assert live.state == "waiting" and hub.transports["webrtc"].connections == []
        await hub.aclose()

    asyncio.run(go())


def test_bad_stun_setting_disables_only_webrtc(monkeypatch, capsys):
    """GC_STUN_URLS 寫錯：總機照樣建得起來（別的傳輸能用），WebRTC 的兩個端點回 500 internal。"""
    monkeypatch.setenv("GC_STUN_URLS", "turn:not-a-stun.example:3478")
    transports = load_transports()
    t = transports["webrtc"]
    assert t.error and "GC_STUN_URLS" in t.error
    assert "webrtc disabled" in capsys.readouterr().err

    async def go():
        hub = LiveHub(LiveSettings(stall_sec=3.0, idle_close_sec=30.0), transports=transports)
        live = await hub.create("bicep_curl", "route_test")
        async with _client(_bare_app(hub)) as c:
            r = await c.get(live_rtc.ICE_PATH)
            assert r.status_code == 500 and r.json()["error"]["code"] == "internal"
            r = await c.post(
                live_rtc.OFFER_PATH, json={"live_id": live.live_id, "sdp": "v=0", "type": "offer"}
            )
            assert r.status_code == 500 and r.json()["error"]["code"] == "internal"
        await hub.aclose()

    asyncio.run(go())


@pytest.mark.skipif(not HAS_AIORTC, reason="needs the live extra: uv sync --extra live")
def test_extra_ice_fields_are_not_passed_to_aiortc():
    entry = {"urls": ["turn:t.example:3478"], "username": "u", "credential": "c"}
    servers = webrtc.rtc_ice_servers([{**entry, "expires_at": "2026-12-11T04:30:00Z"}])
    assert len(servers) == 1
    assert (servers[0].urls, servers[0].username, servers[0].credential) == (
        ["turn:t.example:3478"],
        "u",
        "c",
    )


@pytest.mark.skipif(not HAS_AIORTC, reason="needs the live extra: uv sync --extra live")
def test_rotate_is_clockwise():
    """rotate＝順時針轉幾度才正：橫拿的畫面左上角的點，轉 90 度後到右上角。"""
    import av
    import cv2
    import numpy as np

    img = np.zeros((480, 640, 3), np.uint8)
    img[:40, :40] = 255  # 左上角
    frame = av.VideoFrame.from_ndarray(img, format="bgr24")
    for rotate, corner in [(0, (0, 0)), (90, (0, -1)), (180, (-1, -1)), (270, (-1, 0))]:
        bgr, jpeg = webrtc._to_bgr_jpeg(frame, rotate, 90)
        assert bgr.shape == ((640, 480, 3) if rotate in (90, 270) else (480, 640, 3))
        y, x = corner
        assert bgr[y, x].mean() > 200, rotate
        assert cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR).shape == bgr.shape


# ---- C1f 的上行控制與事件編號（不需要 aiortc）----


def test_parse_control_follows_c1f():
    assert webrtc.parse_control('{"type": "ping", "t_client": 12.5}') == {
        "type": "ping",
        "t_client": 12.5,
    }
    assert webrtc.parse_control('{"type": "ping", "t_client": 0}')["t_client"] == 0
    # 轉不成 float 的大整數也是 ≥ 0 的數字（C1f），不能讓解析丟 OverflowError
    huge = '{"type": "ping", "t_client": 1' + "0" * 400 + "}"
    assert webrtc.parse_control(huge)["t_client"] == 10**400
    assert webrtc.parse_control('{"type": "end_set"}') == {"type": "end_set"}
    bad = [
        b"binary",
        "not json",
        "[1]",
        '{"type": "set_end"}',  # 下行事件名，不是上行控制
        '{"type": "ping"}',
        '{"type": "ping", "t_client": -1}',
        '{"type": "ping", "t_client": true}',
        '{"type": "ping", "t_client": "1"}',
        '{"type": "ping", "t_client": NaN}',
        '{"type": "ping", "t_client": -1' + "0" * 400 + "}",
        '{"type": "ping", "t_client": 1, "x": 1}',
        '{"type": "end_set", "now": true}',
        '{"type": "ping", "t_client": 1, "pad": "' + "x" * webrtc.MAX_CONTROL_BYTES + '"}',
    ]
    for raw in bad:
        with pytest.raises(ValueError):
            webrtc.parse_control(raw)


def test_control_parser_agrees_with_c1f_schema():
    """parse_control 收的和合約的 LiveControl 一樣（大小上限是傳輸自己加的，不在比對內）。"""
    import json

    schema = c1f("LiveControl")
    samples = [
        '{"type": "ping", "t_client": 12.5}',
        '{"type": "ping", "t_client": 0}',
        '{"type": "end_set"}',
        '{"type": "ping"}',
        '{"type": "ping", "t_client": -1}',
        '{"type": "ping", "t_client": "1"}',
        '{"type": "ping", "t_client": 1, "x": 1}',
        '{"type": "end_set", "now": true}',
        '{"type": "set_end"}',
        "[1]",
    ]
    for raw in samples:
        try:
            webrtc.parse_control(raw)
            ours = True
        except ValueError:
            ours = False
        assert ours == schema.is_valid(json.loads(raw)), raw


def test_transport_made_events_match_c1f_schema():
    """傳輸產生的事件（pong、bad_message）經 handle.emit 由總機蓋 seq、t 後要過合約；
    換掉舊連線時總機給舊的 closed（superseded）也一樣。"""
    from groundedcoach.stream.engine_api import event

    schema = c1f("LiveEvent")

    async def go():
        hub = _hub()
        live = await hub.create("bicep_curl", "route_test")
        old = await hub.attach(live.live_id, "webrtc")
        h = await hub.attach(live.live_id, "webrtc")  # 換一支手機
        h.emit({"type": "pong", "t_client": 1234.5})
        h.emit(event("error", code="bad_message", message="ping needs only t_client"))
        got_old = [e async for e in old.events()]
        got = []
        async for e in h.events():
            got.append(e)
            if len(got) == 3:
                break
        await hub.aclose()
        return got_old, got

    got_old, got = asyncio.run(go())
    assert [e["type"] for e in got_old] == ["hello", "closed"]
    assert got_old[-1]["reason"] == "superseded"
    assert [e["type"] for e in got] == ["hello", "pong", "error"]
    assert got[0]["transport"] == "webrtc"
    seqs = [e["seq"] for e in got_old + got]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)  # 換手機不重編
    for e in [got_old[-1], *got[1:]]:
        errors = [x.message for x in schema.iter_errors(e)]
        assert not errors, (e, errors)
