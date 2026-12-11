"""D1e 步驟 1：API 殼（上傳回 202、輪詢到 done、擋壞輸入、重啟、加端點只加檔、健康檢查）。

全部經真的埠打 HTTP（LiveServer 或子程序），不直接呼叫端點函式。
"""

from __future__ import annotations

import dataclasses
import hashlib
import http.client
import json
import shutil
import signal
import subprocess
import sys
import time
import types

import httpx
import pytest
from websockets.sync.client import connect as ws_connect

from groundedcoach.api import app as app_mod
from groundedcoach.api.app import DEFAULT_ROUTES_DIR, create_app, discover_routes
from groundedcoach.api.jobs import JobStore
from groundedcoach.config import REPO_ROOT
from groundedcoach.errors import GCError
from tests.api import fake_report_store
from tests.api.conftest import (
    LAUNCH,
    ApiProcess,
    LiveServer,
    contract_errors,
    poll_job,
    post_job,
)

# ---- 1、2：上傳回 202，輪詢到 done，回應過合約 ----


def test_upload_returns_202_then_done_and_report_passes_contract(
    api_settings, tiny_mp4, report_store
):
    with LiveServer(create_app(api_settings)) as srv:
        r = post_job(srv.url, tiny_mp4)
        assert r.status_code == 202, r.text
        body = r.json()
        job_id = body["job_id"]
        assert r.headers["location"] == f"/api/jobs/{job_id}"
        assert contract_errors("job_created", body) == []  # 合約 JobCreated：只有 job_id
        # 上傳檔串流落在 uploads/<job_id>/source.mp4，內容和原檔一樣
        stored = api_settings.runs_dir / "uploads" / job_id / "source.mp4"
        assert stored.read_bytes() == tiny_mp4.read_bytes()

        seen = poll_job(srv.url, job_id)
        for snap in seen:  # 中間的快照也要過合約
            assert contract_errors("job_status", snap) == [], snap
        final = seen[-1]
        assert final["state"] == "done" and final["error"] is None
        assert final["session_id"] and final["total_ms"] >= 0

        rep = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}/report")
        assert rep.status_code == 200
        # 報告正本經 ROY-675 的存檔函式存在 data/users/<user_id>/reports，不寫 runs/reports
        assert fake_report_store.calls == [("demo", final["session_id"])]
        saved = report_store / "users" / "demo" / "reports" / f"{final['session_id']}.json"
        assert json.loads(saved.read_text(encoding="utf-8")) == rep.json()
        assert not (api_settings.runs_dir / "reports").exists()
        assert contract_errors("report", rep.json()) == []
        assert rep.json()["session_id"] == final["session_id"]
        assert rep.json()["user_id"] == "demo"

        ses = httpx.get(f"{srv.url}/api/sessions/{final['session_id']}")
        assert ses.status_code == 200 and ses.json()["session_id"] == final["session_id"]


def test_form_fields_go_to_job_request(api_settings, tiny_mp4):
    with LiveServer(create_app(api_settings)) as srv:
        r = post_job(srv.url, tiny_mp4, lang="zh", consent_cloud="true", compare="1")
        assert r.status_code == 202, r.text
        job_id = r.json()["job_id"]
        poll_job(srv.url, job_id)
    req = JobStore(api_settings.runs_dir).get_request(job_id)
    assert (req.exercise, req.user_id, req.lang) == ("bicep_curl", "demo", "zh")
    assert req.options == {"consent_cloud": True, "compare": True}
    assert req.video_ref == f"uploads/{job_id}/source.mp4"  # 相對 GC_RUNS_DIR


# ---- 3：已知會被擋 ----


@pytest.mark.parametrize(
    ("fields", "needle"),
    [
        ({"exercise": None}, "missing field: exercise"),
        ({"exercise": "deadlift"}, "unknown exercise"),
        ({"user_id": None}, "missing field: user_id"),
        ({"user_id": "../etc"}, "user_id must match"),
        ({"lang": "fr"}, "lang must be one of"),
        ({"compare": "maybe"}, "compare must be true or false"),
    ],
)
def test_bad_fields_get_400_with_one_line(api_settings, tiny_mp4, fields, needle):
    with LiveServer(create_app(api_settings)) as srv:
        r = post_job(srv.url, tiny_mp4, **fields)
    assert r.status_code == 400
    assert contract_errors("error", r.json()) == []
    err = r.json()["error"]
    assert err["code"] == "bad_request"
    assert needle in err["message"] and "\n" not in err["message"]
    assert not (api_settings.runs_dir / "jobs").exists()  # 被擋的請求不建 job


def test_missing_video_gets_400(api_settings):
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.post(srv.url + "/api/jobs", data={"exercise": "bicep_curl", "user_id": "demo"})
    assert r.status_code == 400
    assert r.json()["error"]["message"] == "missing file field: video"


def test_unknown_job_404(api_settings):
    with LiveServer(create_app(api_settings)) as srv:
        for path in ("/api/jobs/job_nope", "/api/jobs/job_nope/events", "/api/sessions/s_nope"):
            r = httpx.get(srv.url + path)
            assert r.status_code == 404, path
            assert r.json()["error"]["code"] == "not_found"
            assert contract_errors("error", r.json()) == []


def test_traversal_job_id_404_without_reading_files(api_settings, monkeypatch):
    secret = api_settings.runs_dir / "secret.json"
    secret.parent.mkdir(parents=True)
    secret.write_text('{"status": {"leak": true}}', encoding="utf-8")
    touched = []
    real = JobStore._job_path
    monkeypatch.setattr(JobStore, "_job_path", lambda self, j: touched.append(j) or real(self, j))

    with LiveServer(create_app(api_settings)) as srv:
        host, port = srv.url.removeprefix("http://").split(":")
        for raw in ("/api/jobs/..", "/api/jobs/%2E%2E", "/api/jobs/..%2Fsecret",
                    "/api/jobs/../secret", "/api/jobs/..%2F..%2Fsecret/events"):  # fmt: skip
            conn = http.client.HTTPConnection(host, int(port), timeout=5)
            conn.request("GET", raw)  # http.client 不正規化 ..，原樣送出
            resp = conn.getresponse()
            body = resp.read().decode()
            conn.close()
            assert resp.status == 404, (raw, body)
            assert "leak" not in body
    assert touched == []  # 不合法的 id 完全沒碰到 job 檔的路徑


def test_refuses_to_start_without_open_flag_or_security(tmp_path):
    # 守門模組（ROY-672）已經在 repo 裡：子程序先把它擋掉（sys.modules 設 None＝找不到）再啟動
    p = ApiProcess(tmp_path / "runs", tmp_path / "api.log", GC_API_OPEN="0")
    block = "import sys; sys.modules['groundedcoach.api.security'] = None; "
    out = subprocess.run(
        [sys.executable, "-c", block + LAUNCH],
        env=p.env,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    lines = [ln for ln in (out.stdout + out.stderr).splitlines() if ln.strip()]
    assert out.returncode != 0
    assert lines == [
        "groundedcoach.api: refusing to start: groundedcoach.api.security not found "
        "and GC_API_OPEN is not 1"
    ]


def test_security_hook_installed_when_present(api_settings, monkeypatch):
    fake = types.ModuleType("groundedcoach.api.security")
    fake.install = lambda app: setattr(app.state, "secured", True)
    monkeypatch.setitem(sys.modules, "groundedcoach.api.security", fake)
    app = create_app(
        dataclasses.replace(api_settings, open=False)
    )  # 有守門模組：沒設 GC_API_OPEN 也能啟動
    assert app.state.secured is True


def test_broken_security_module_refuses_start(api_settings, monkeypatch):
    def boom(name):
        raise ImportError("broken security module")

    monkeypatch.setattr(app_mod.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(app_mod.importlib, "import_module", boom)
    with pytest.raises(ImportError):
        app_mod.load_hooks(api_settings)


# ---- 4：重啟後報告不變、還在跑的 job 變 failed（interrupted）----


def test_restart_keeps_report_and_interrupts_running_job(tmp_path, tiny_mp4, contracts_dir):
    runs = tmp_path / "runs"
    fx = {"GC_CONTRACTS_DIR": str(contracts_dir)}
    a = ApiProcess(runs, tmp_path / "a.log", **fx).start()
    try:
        job1 = post_job(a.url, tiny_mp4).json()["job_id"]
        sid = poll_job(a.url, job1)[-1]["session_id"]
        before = httpx.get(f"{a.url}/api/sessions/{sid}/report").content
        events_before = httpx.get(f"{a.url}/api/jobs/{job1}/events").json()
    finally:
        a.stop()

    # 第二個程序：每則事件慢 300 ms，job 停在 running 時直接 SIGKILL（模擬當機）
    b = ApiProcess(runs, tmp_path / "b.log", GC_API_FIXTURE_DELAY_MS="300", **fx).start()
    try:
        job2 = post_job(b.url, tiny_mp4).json()["job_id"]
        deadline = time.monotonic() + 10
        while httpx.get(f"{b.url}/api/jobs/{job2}").json()["state"] != "running":
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        b.stop(signal.SIGKILL)
    assert JobStore(runs).get(job2)["state"] == "running"  # 檔案裡還是 running

    c = ApiProcess(runs, tmp_path / "c.log", **fx).start()
    try:
        after = httpx.get(f"{c.url}/api/sessions/{sid}/report").content
        st2 = httpx.get(f"{c.url}/api/jobs/{job2}").json()
        ev2 = httpx.get(f"{c.url}/api/jobs/{job2}/events").json()
        events_after = httpx.get(f"{c.url}/api/jobs/{job1}/events").json()
    finally:
        c.stop()
    assert hashlib.sha256(after).hexdigest() == hashlib.sha256(before).hexdigest()
    assert st2["state"] == "failed"
    assert st2["error"]["code"] == "interrupted"
    assert st2["stages"] and all(s["state"] in ("done", "failed") for s in st2["stages"])
    assert any(s["error"] == st2["error"] for s in st2["stages"])  # 當機時在跑的那站
    assert contract_errors("job_status", st2) == []
    assert ev2[-1]["step_id"] == "done" and ev2[-1]["state"] == "failed"
    assert [e["seq"] for e in ev2] == list(range(1, len(ev2) + 1))
    assert events_after == events_before  # 重啟後事件還查得到
    assert "marked 1 interrupted job(s) failed" in c.log()


# ---- 5：加端點只加檔 ----

PING = """
from starlette.responses import JSONResponse
from starlette.routing import Route

async def ping(request):
    return JSONResponse({"pong": True})

routes = [Route("/api/ping", ping)]
"""

ECHO_WS = """
from starlette.routing import WebSocketRoute

async def echo(ws):
    await ws.accept()
    await ws.send_text("echo:" + await ws.receive_text())
    await ws.close()

routes = [WebSocketRoute("/api/ws/echo", echo)]
"""


def test_new_route_file_is_registered(api_settings, tmp_path):
    routes_dir = tmp_path / "routes"
    shutil.copytree(DEFAULT_ROUTES_DIR, routes_dir, ignore=shutil.ignore_patterns("__pycache__"))
    (routes_dir / "ping.py").write_text(PING, encoding="utf-8")
    (routes_dir / "ws_echo.py").write_text(ECHO_WS, encoding="utf-8")
    with LiveServer(create_app(api_settings, routes_dir=routes_dir)) as srv:
        r = httpx.get(srv.url + "/api/ping")
        assert r.status_code == 200 and r.json() == {"pong": True}
        assert httpx.get(srv.url + "/api/health").status_code == 200  # 原有端點還在
        with ws_connect(srv.url.replace("http://", "ws://") + "/api/ws/echo") as ws:
            ws.send("hi")
            assert ws.recv(timeout=5) == "echo:hi"


def test_route_file_without_routes_or_duplicate_path_is_rejected(tmp_path):
    d = tmp_path / "r1"
    d.mkdir()
    (d / "bad.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(GCError, match="bad.py: route file must define a list named `routes`"):
        discover_routes(d)
    d2 = tmp_path / "r2"
    d2.mkdir()
    (d2 / "a.py").write_text(PING, encoding="utf-8")
    (d2 / "b.py").write_text(PING, encoding="utf-8")
    with pytest.raises(GCError, match=r"b.py: GET /api/ping already defined in a.py"):
        discover_routes(d2)


# ---- 6：健康檢查 ----


def test_health(api_settings):
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.get(srv.url + "/api/health")
    assert r.status_code == 200
    h = r.json()
    git = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert h["version"] == "0.1.0"
    assert h["commit"] == git
    assert h["hostname"]
    assert h["runner"] == "fixture"
    assert h["namespaces"] == {}  # 主 MCP server（D1a）還沒有：沒有掛載任何 namespace


def test_health_counts_tools_per_namespace(api_settings, tmp_path, monkeypatch):
    """照 D1a 的介面：servers/<ns>.py 的 NAMESPACE＋list_components(main) 的 tools。"""
    servers_dir = tmp_path / "servers"
    servers_dir.mkdir()
    (servers_dir / "vision.py").write_text('NAMESPACE = "vision"\n', encoding="utf-8")
    (servers_dir / "session_store.py").write_text('NAMESPACE = "session_store"\n', encoding="utf-8")
    mcp_pkg = types.ModuleType("groundedcoach.mcp")
    mcp_pkg.__path__ = []
    servers_pkg = types.ModuleType("groundedcoach.mcp.servers")
    servers_pkg.__path__ = [str(servers_dir)]
    main_mod = types.ModuleType("groundedcoach.mcp.main")
    main_mod.build_main = lambda: "main"

    async def list_components(main):
        assert main == "main"
        tools = ["vision_pose", "vision_track", "session_store_get", "session_store_put"]
        return {"tools": [*tools, {"name": "session_store_list"}], "resources": []}

    main_mod.list_components = list_components
    for name, mod in [
        ("groundedcoach.mcp", mcp_pkg),
        ("groundedcoach.mcp.servers", servers_pkg),
        ("groundedcoach.mcp.main", main_mod),
    ]:
        monkeypatch.setitem(sys.modules, name, mod)
    with LiveServer(create_app(api_settings, hook_names=(app_mod.SECURITY_HOOK,))) as srv:
        h = httpx.get(srv.url + "/api/health").json()
    assert h["namespaces"] == {"session_store": 3, "vision": 2}


# ---- orchestrator runner 的設定（D1d 的 GC_ORCH_*）在啟動時就驗 ----


def test_orchestrator_bad_mode_refuses_start(tmp_path):
    env = {"GC_API_RUNNER": "orchestrator", "GC_ORCH_MODE": "bogus", "GC_API_OPEN": "1"}
    p = ApiProcess(tmp_path / "runs", tmp_path / "api.log", **env).start(wait=False)
    try:
        rc = p.proc.wait(timeout=30)
    finally:
        p.stop()
    lines = [ln for ln in p.log().splitlines() if ln.strip() and "WARNING" not in ln]
    assert rc != 0
    assert lines == ["groundedcoach.api: GC_ORCH_MODE 只能是 sequential｜parallel，收到 'bogus'"]


# ---- 報告存檔層（ROY-675）壞掉或還沒裝：job 標 failed，原因寫清楚 ----


def test_report_store_missing_fails_job_and_report_503(api_settings, tiny_mp4, monkeypatch):
    monkeypatch.setitem(sys.modules, "groundedcoach.store.sessions", None)  # import 會失敗
    with LiveServer(create_app(api_settings)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
        rep = httpx.get(f"{srv.url}/api/sessions/s_whatever/report")
    assert final["state"] == "failed" and final["session_id"] is None
    assert final["error"]["code"] == "report_store_unavailable"
    assert contract_errors("job_status", final) == []
    assert rep.status_code == 503 and rep.json()["error"]["code"] == "report_store_unavailable"


def test_report_save_failure_fails_job(api_settings, tiny_mp4, monkeypatch):
    def boom(user_id, session_id, report):
        raise OSError("disk full")

    monkeypatch.setattr(sys.modules["groundedcoach.store.sessions"], "save_report", boom)
    with LiveServer(create_app(api_settings)) as srv:
        job_id = post_job(srv.url, tiny_mp4).json()["job_id"]
        final = poll_job(srv.url, job_id)[-1]
    assert final["state"] == "failed"
    assert final["error"] == {"code": "report_save_failed", "message": "disk full"}
    assert all(s["state"] in ("done", "skipped") for s in final["stages"])
