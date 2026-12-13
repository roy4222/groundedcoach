"""ROY-762：GET /api/jobs/{job_id}/mcp：這個工作用到的 MCP 呼叫，依 namespace 分組。

資料來源是 D1a 的稽核檔 runs/mcp_audit.jsonl（mcp/middleware/audit.py）。7 個 namespace 全列，
沒用到的是 0；別的工作、沒帶 job_id 的列不算。回應照合約 McpUsage（contracts/src/mcp_usage.ts）。
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import JobRequest, now_iso
from groundedcoach.mcp.middleware import audit
from tests.api.conftest import LiveServer, contract_errors, needs_zod, zod_errors

JOB = "job_20261213092550_4344f088"
SEVEN = ["vision", "standards", "judge", "verifier", "profile", "session", "coach"]


def _row(ns: str | None, ok: bool = True, ms: float = 1.0, job: str | None = JOB, name="x"):
    return {"ts": "2026-12-13T09:25:51", "kind": "tool", "name": name, "args": {}, "ok": ok,
            "ms": ms, "namespace": ns, "job_id": job}  # fmt: skip


def _write_audit(runs, rows: list[dict | str]) -> None:
    runs.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    (runs / audit.AUDIT_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _create_job(app, job_id: str = JOB) -> None:
    sid = "s_" + job_id.removeprefix("job_")
    req = JobRequest(job_id, sid, "demo_user", "bicep_curl", "en", f"uploads/{job_id}/source.mp4",
                     now_iso())  # fmt: skip
    app.state.jobs.create(req)


def test_usage_groups_this_jobs_calls_by_namespace(api_settings):
    rows = [
        _row("profile", ms=6.72),
        _row("standards", ms=6.15),
        _row("profile", ms=3.58),
        _row("vision", ms=17293.2),
        *[_row("judge", ms=1139.04) for _ in range(9)],
        _row("judge", ok=False, ms=10.0),
        _row("coach", ms=1.2),
        _row("judge", job="job_other"),  # 別的工作
        _row("session", job=None),  # 沒帶 job_id（例如 MCP 直接被呼叫）
        "{not json",  # 壞掉的一行跳過，不讓整個端點 500
    ]
    _write_audit(api_settings.runs_dir, rows)
    app = create_app(api_settings)
    _create_job(app)
    with LiveServer(app) as srv:
        r = httpx.get(f"{srv.url}/api/jobs/{JOB}/mcp", timeout=5)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["job_id"] == JOB
    got = {n["namespace"]: n for n in body["namespaces"]}
    assert [n["namespace"] for n in body["namespaces"]] == SEVEN  # 7 個全列，照流程的順序
    assert (got["judge"]["calls"], got["judge"]["failed"]) == (10, 1)
    assert got["judge"]["ms"] == pytest.approx(9 * 1139.04 + 10.0, abs=0.01)
    assert (got["profile"]["calls"], got["profile"]["ms"]) == (2, pytest.approx(10.3))
    assert (got["vision"]["calls"], got["standards"]["calls"], got["coach"]["calls"]) == (1, 1, 1)
    assert got["verifier"] == {"namespace": "verifier", "calls": 0, "failed": 0, "ms": 0}
    assert got["session"]["calls"] == 0  # 沒帶 job_id 的列不算
    assert contract_errors("mcp_usage", body) == []


def test_job_without_audit_rows_lists_seven_zeros(api_settings):
    app = create_app(api_settings)
    _create_job(app)
    with LiveServer(app) as srv:
        body = httpx.get(f"{srv.url}/api/jobs/{JOB}/mcp", timeout=5).json()
    assert [(n["namespace"], n["calls"], n["failed"], n["ms"]) for n in body["namespaces"]] == [
        (ns, 0, 0, 0) for ns in SEVEN
    ]


def test_namespace_not_in_the_list_is_appended(api_settings):
    """稽核裡出現清單外的 namespace（例：遠端掛的）接在 7 個後面；對不到掛載（null）記 unknown。"""
    _write_audit(api_settings.runs_dir, [_row("remote_x"), _row(None), _row(None, ok=False)])
    app = create_app(api_settings)
    _create_job(app)
    with LiveServer(app) as srv:
        body = httpx.get(f"{srv.url}/api/jobs/{JOB}/mcp", timeout=5).json()
    names = [n["namespace"] for n in body["namespaces"]]
    assert names == [*SEVEN, "remote_x", "unknown"]
    assert body["namespaces"][-1] == {"namespace": "unknown", "calls": 2, "failed": 1, "ms": 2.0}
    assert contract_errors("mcp_usage", body) == []


def test_unknown_job_is_404(api_settings):
    with LiveServer(create_app(api_settings)) as srv:
        r = httpx.get(f"{srv.url}/api/jobs/job_nope/mcp", timeout=5)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_the_seven_namespaces_are_what_the_main_server_mounts():
    """清單寫在 audit.NAMESPACES（照流程排）；和 D1a 掃 servers/ 掛上去的要一樣，加 server 時一起改。"""
    from groundedcoach.mcp.main import build_main, list_components

    mounted = asyncio.run(list_components(build_main()))["namespaces"]
    assert sorted(audit.NAMESPACES) == sorted(mounted)
    assert list(audit.NAMESPACES) == SEVEN


@needs_zod
def test_usage_passes_the_zod_contract(api_settings, tmp_path):
    _write_audit(api_settings.runs_dir, [_row("judge", ok=False, ms=3.5), _row("vision")])
    app = create_app(api_settings)
    _create_job(app)
    with LiveServer(app) as srv:
        body = httpx.get(f"{srv.url}/api/jobs/{JOB}/mcp", timeout=5).json()
    assert zod_errors("McpUsage", body, tmp_path / "zod") == []
