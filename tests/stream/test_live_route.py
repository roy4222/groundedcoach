"""即時場次的 HTTP 端點（ROY-619 驗收 2、4、8）。

示範碼（驗收 4）用 D7a1 真的守門模組；D1e 的路由自動註冊也用真的。兩者還沒合併到 main 時，
那兩條 skip 並寫明原因；其餘直接把 live.routes 掛在 Starlette 上打 HTTP。
"""

from __future__ import annotations

import asyncio
import time

import cv2
import httpx
import numpy as np
import pytest
from starlette.applications import Starlette

from groundedcoach.api.routes import live
from groundedcoach.stream import Frame, LiveHub, LiveSettings

JPEG = cv2.imencode(".jpg", np.zeros((8, 8, 3), np.uint8))[1].tobytes()
BODY = {"exercise": "bicep_curl", "user_id": "demo"}


class FakeTransport:
    name = "fake"

    async def close(self, live_id: str) -> None:
        pass


class SlowEngine:
    """每幀算 0.2 秒（每秒 5 幀），讓丟幀真的發生。"""

    async def run(self, ctx) -> None:
        while True:
            await ctx.next_frame()
            await asyncio.sleep(0.2)


def make_hub(**kw) -> LiveHub:
    return LiveHub(LiveSettings(), transports={"fake": FakeTransport()}, **kw)


def run(scenario, hub: LiveHub | None = None, app: Starlette | None = None):
    """在同一個 event loop 裡開 app、跑 scenario(client, hub)、最後關總機。"""
    hub = hub or make_hub()
    if app is None:
        app = Starlette(routes=live.routes)
    app.state.live_hub = hub

    async def go():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            try:
                return await scenario(c, hub)
            finally:
                await hub.aclose()

    return asyncio.run(go())


async def _events_until_closed(h) -> list[dict]:
    async def run_():
        return [ev async for ev in h.events()]

    return await asyncio.wait_for(run_(), 2)


def test_creating_twice_closes_the_first_with_superseded():
    async def scenario(c, hub):
        r1 = await c.post("/api/live/sessions", json=BODY)
        h1 = await hub.attach(r1.json()["live_id"], "fake")
        r2 = await c.post("/api/live/sessions", json=BODY)
        evs = await _events_until_closed(h1)
        g1 = await c.get(f"/api/live/sessions/{r1.json()['live_id']}")
        g2 = await c.get(f"/api/live/sessions/{r2.json()['live_id']}")
        return r1, r2, evs, g1, g2

    r1, r2, evs, g1, g2 = run(scenario)
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["live_id"] != r2.json()["live_id"]
    assert evs[-1] == {"type": "closed", "reason": "superseded"}
    assert g1.json()["state"] == "closed" and g1.json()["close_reason"] == "superseded"
    assert g2.json()["state"] == "waiting"


def test_get_reports_frames_fps_dropped_and_state():
    async def scenario(c, hub):
        lid = (await c.post("/api/live/sessions", json=BODY)).json()["live_id"]
        h = await hub.attach(lid, "fake")
        t0 = time.monotonic()
        for i in range(30):  # 每秒 30 幀送 1 秒，引擎每秒只吃 5 幀
            await asyncio.sleep(max(0.0, t0 + i / 30 - time.monotonic()))
            h.push(Frame(time.monotonic(), jpeg=JPEG))
        got = (await c.get(f"/api/live/sessions/{lid}")).json()
        return got, hub.current.slot.dropped, hub.current.slot.taken

    got, dropped, taken = run(scenario, hub=make_hub(engine_factory=SlowEngine))
    assert got["frames_received"] == 30
    assert 25 <= got["fps"] <= 31
    assert got["frames_dropped"] == dropped and 20 <= dropped <= 27
    assert 3 <= taken <= 7
    assert got["state"] == "live" and got["transport"] == "fake" and got["exercise"] == "bicep_curl"


def test_delete_closes_with_reason_deleted_and_unknown_ids_are_404():
    async def scenario(c, hub):
        lid = (await c.post("/api/live/sessions", json=BODY)).json()["live_id"]
        h = await hub.attach(lid, "fake")
        d1 = await c.delete(f"/api/live/sessions/{lid}")
        evs = await _events_until_closed(h)
        d2 = await c.delete(f"/api/live/sessions/{lid}")
        g404 = await c.get("/api/live/sessions/not-a-live-id")
        d404 = await c.delete("/api/live/sessions/not-a-live-id")
        return d1, evs, d2, g404, d404

    d1, evs, d2, g404, d404 = run(scenario)
    assert d1.status_code == 200 and d1.json()["close_reason"] == "deleted"
    assert evs[-1] == {"type": "closed", "reason": "deleted"}
    assert d2.status_code == 200 and d2.json()["state"] == "closed"  # 再刪一次不變
    for r in (g404, d404):
        assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"content": b""},
        {"content": b"exercise=bicep_curl"},
        {"json": ["bicep_curl"]},
        {"json": {"user_id": "demo"}},
        {"json": {"exercise": "jumping_jacks", "user_id": "demo"}},
        {"json": {"exercise": "bicep_curl"}},
        {"json": {"exercise": "bicep_curl", "user_id": "../etc"}},
        {"json": {"exercise": "bicep_curl", "user_id": "demo\n"}},
    ],
)
def test_bad_create_requests_are_400_and_create_nothing(kwargs):
    async def scenario(c, hub):
        r = await c.post("/api/live/sessions", **kwargs)
        return r, hub.current

    r, current = run(scenario)
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
    assert current is None


def test_endpoints_are_marked_for_the_guard():
    marks = {(r.path, *r.methods - {"HEAD"}): r.endpoint.gc_auth for r in live.routes}
    assert marks == {
        ("/api/live/sessions", "POST"): "code",
        ("/api/live/sessions/{live_id}", "GET"): "live_id",
        ("/api/live/sessions/{live_id}", "DELETE"): "live_id",
    }


def test_create_needs_the_demo_code(monkeypatch):
    security = pytest.importorskip(
        "groundedcoach.api.security", reason="D7a1（ROY-672）的示範碼守門還沒合併到 main"
    )
    monkeypatch.delenv("GC_API_OPEN", raising=False)
    monkeypatch.setenv("GC_API_KEYS", "test-code-619")
    app = Starlette(routes=live.routes)
    security.install(app)

    async def scenario(c, hub):
        none = await c.post("/api/live/sessions", json=BODY)
        wrong = await c.post(
            "/api/live/sessions", json=BODY, headers={"Authorization": "Bearer nope"}
        )
        ok = await c.post(
            "/api/live/sessions", json=BODY, headers={"Authorization": "Bearer test-code-619"}
        )
        got = await c.get(f"/api/live/sessions/{ok.json()['live_id']}")  # 靠 live_id，不帶碼
        return none, wrong, ok, got, hub.current

    none, wrong, ok, got, current = run(scenario, app=app)
    assert none.status_code == wrong.status_code == 401
    assert none.json()["error"]["code"] == "unauthorized"
    assert ok.status_code == 201 and ok.json()["live_id"] == current.live_id
    assert got.status_code == 200


def test_d1e_discovers_the_live_routes():
    app_mod = pytest.importorskip(
        "groundedcoach.api.app", reason="D1e（ROY-682）的路由自動註冊還沒合併到 main"
    )
    found = {(r.path, m) for r in app_mod.discover_routes() for m in r.methods - {"HEAD"}}
    assert {
        ("/api/live/sessions", "POST"),
        ("/api/live/sessions/{live_id}", "GET"),
        ("/api/live/sessions/{live_id}", "DELETE"),
    } <= found
