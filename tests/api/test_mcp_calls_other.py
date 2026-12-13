"""ROY-789：GET /api/jobs/other/mcp/calls：不屬於任何工作的 MCP 呼叫（Agent 流程紀錄頁 /agent-log/other 用）。

設定頁存 Profile 經 MCP 的 profile_save（ROY-788），稽核檔 runs/mcp_audit.jsonl 多一列，job_id 是 null；
這種列原本任何 log 頁都看不到。保留 id「other」（工作是 job_…、即時那組是 web-<uuid>，不會撞），
只用稽核檔裡 job_id 是 null 的列組出合約 McpCalls：最新的在前（seq 1 是最新的）、最多最近 OTHER_LIMIT 列；
參數只回鍵名。沒有這種列＝200、calls 是空陣列（頁面顯示空狀態），不是 404。
"""

from __future__ import annotations

import json

import httpx
import pytest

from groundedcoach.agents.runner import reset_main_server
from groundedcoach.api import agent_log
from groundedcoach.api.app import create_app
from groundedcoach.mcp.middleware import audit
from tests.api.conftest import LiveServer, contract_errors, needs_zod, zod_errors
from tests.store._contract import profile_example

OTHER = "other"
LIVE = "web-1b4e28ba-2fa1-41d2-883f-0016d3cca427"
JOB = "job_20261214080000_aaaaaaaa"
SECRET = "SECRET-ARG-VALUE do-not-leak"  # 參數的值不能出現在回應裡


def _row(ts, name, ns, args, job=None, ok=True, ms=12.5, kind="tool"):
    return {"ts": ts, "kind": kind, "name": name, "args": args, "ok": ok, "ms": ms, "namespace": ns,
            "job_id": job}  # fmt: skip


def _write(runs, rows):
    runs.mkdir(parents=True, exist_ok=True)
    (runs / audit.AUDIT_FILE).write_text(
        "".join(
            (r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows
        ),
        encoding="utf-8",
    )


def _setup(runs):
    """兩列 job_id 是 null（profile_save、別的工具），中間夾工作、即時那組、壞掉的行。"""
    _write(runs, [
        _row("2026-12-14T07:59:00", "profile_get", "profile", {"user_id": SECRET}, job=JOB),
        _row("2026-12-14T08:00:01", "profile_save", "profile", ["profile", "user_id"]),
        _row("2026-12-14T08:00:02", "judge_ask_live_rep", "judge", {"rep": 1, "session_id": SECRET},
             job=LIVE),
        "{broken null",
        _row("2026-12-14T08:00:03", "judge_ask_rep", "judge", {"session_id": SECRET, "rep": 2,
             "report": {"job_id": None}}, job=JOB),  # 參數裡有 "job_id": null，本身是工作的列
        _row("2026-12-14T09:30:05", "verifier_check_rep", "verifier",
             {"exercise": SECRET, "rep_row": {"rep": 3, "note": SECRET}}, ok=False, ms=3.2),
        _row("2026-12-14T09:30:06", "judge_ask_live_rep", "judge", {"rep": 2}, job=LIVE),
    ])  # fmt: skip


def _get(app, job=OTHER):
    with LiveServer(app) as srv:
        return httpx.get(f"{srv.url}/api/jobs/{job}/mcp/calls", timeout=5)


# ---- a. 只回 job_id 是 null 的列，最新的在前，只有鍵名 --------------------------------------------


def test_other_lists_only_calls_without_a_job_newest_first(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    r = _get(app)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"  # 每存一次 Profile 就多一列：不給瀏覽器快取
    body = r.json()
    assert (body["job_id"], body["session_id"]) == (OTHER, OTHER)
    calls = body["calls"]
    assert [(c["seq"], c["name"], c["namespace"], c["ok"]) for c in calls] == [
        (1, "verifier_check_rep", "verifier", False),
        (2, "profile_save", "profile", True),
    ]
    assert calls[0]["arg_keys"] == ["exercise", "rep_row"]
    assert calls[1]["arg_keys"] == ["profile", "user_id"]
    assert [c["ts"] for c in calls] == ["2026-12-14T09:30:05Z", "2026-12-14T08:00:01Z"]
    assert calls[0]["ms"] == 3.2 and calls[0]["kind"] == "tool"
    assert calls[0]["rep"] == 3  # 跟 job_calls 同一個規則（rep_row.rep）
    # 不屬於任何工作：沒有「從工作開始算」的時間、沒有站、沒有報告與模型紀錄
    assert all(c["t_ms"] is None and c["step_id"] is None for c in calls)
    assert body["started_at"] is None and body["total_ms"] is None and body["reps_counted"] is None
    assert body["stages"] == [] and body["judge"] == [] and body["llm"] == []
    assert body["verifier"] is None and body["exercise"] is None
    assert body["namespaces"] == list(audit.NAMESPACES)
    assert contract_errors("mcp_calls", body) == []


def test_other_never_leaks_argument_values(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    raw = _get(app).text
    assert SECRET not in raw
    assert "user_id" in raw  # 只有鍵名（profile_save 的 args 本來就只記鍵名）
    assert JOB not in raw and LIVE not in raw  # 別的工作、即時那組的列不混進來


# ---- b. 超過 N 列只回最近 N 列 -------------------------------------------------------------------


def test_other_keeps_only_the_latest_n(api_settings):
    n = agent_log.OTHER_LIMIT
    assert 10 <= n <= 200
    total = n + 7
    rows = [
        _row(f"2026-12-14T08:{i // 60:02d}:{i % 60:02d}", "profile_save", "profile",
             ["profile", "user_id"], ms=float(i))
        for i in range(total)
    ]  # fmt: skip
    rows.insert(3, _row("2026-12-14T08:00:03", "judge_ask_rep", "judge", {"rep": 1}, job=JOB))
    _write(api_settings.runs_dir, rows)
    calls = _get(create_app(api_settings)).json()["calls"]
    assert len(calls) == n
    assert [c["ms"] for c in calls] == [float(i) for i in range(total - 1, total - 1 - n, -1)]
    assert [c["seq"] for c in calls] == list(range(1, n + 1))


# ---- c. 沒有這種列 → 200、calls 是空的 -------------------------------------------------------------


def test_other_without_null_rows_is_an_empty_list(api_settings):
    _write(api_settings.runs_dir, [
        _row("2026-12-14T08:00:01", "profile_get", "profile", {"user_id": "x"}, job=JOB),
        _row("2026-12-14T08:00:02", "judge_ask_live_rep", "judge", {"rep": 1}, job=LIVE),
    ])  # fmt: skip
    r = _get(create_app(api_settings))
    assert r.status_code == 200, r.text
    assert r.json()["calls"] == []
    assert contract_errors("mcp_calls", r.json()) == []


def test_other_without_audit_file_is_an_empty_list(api_settings):
    r = _get(create_app(api_settings))
    assert r.status_code == 200, r.text
    assert r.json()["calls"] == []


def test_jobs_and_live_sets_are_unchanged(api_settings):
    """一般工作、即時那組照舊：不存在的工作 404；即時那組只看自己的列。"""
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    assert _get(app, job=JOB).status_code == 404  # job store 裡沒有這個工作
    assert _get(app, job="Other").status_code == 404  # 只認小寫的 other
    live = _get(app, job=LIVE).json()
    assert [c["name"] for c in live["calls"]] == ["judge_ask_live_rep", "judge_ask_live_rep"]


# ---- d. 通過 McpCalls 的 Zod 驗證（含 seq 連續這類跨欄位規則） ------------------------------------


@needs_zod
def test_other_passes_the_zod_contract(api_settings, tmp_path):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    assert zod_errors("McpCalls", _get(app).json(), tmp_path / "zod") == []
    _write(api_settings.runs_dir, [])
    assert zod_errors("McpCalls", _get(app).json(), tmp_path / "zod") == []


# ---- e. 真的存一次 Profile（經 MCP 的 profile_save）再讀：看得到那列、看不到值 -------------------------


@pytest.fixture
def mcp_env(api_settings, monkeypatch):
    monkeypatch.setenv("GC_RUNS_DIR", str(api_settings.runs_dir))
    reset_main_server()  # 主 server 照這個測試的 runs 資料夾重建（稽核檔寫在這裡）
    yield api_settings
    reset_main_server()


@needs_zod
def test_real_profile_save_shows_up_without_values(mcp_env, contracts_dir, tmp_path):
    update = profile_example("update_example", contracts_dir)  # 有暱稱、身高、體重、傷病
    user = "u789_profile"
    with LiveServer(create_app(mcp_env)) as srv:
        put = httpx.put(f"{srv.url}/api/users/{user}/profile", json=update, timeout=30)
        got = httpx.get(f"{srv.url}/api/jobs/{OTHER}/mcp/calls", timeout=5)
    assert put.status_code == 200, put.text
    assert got.status_code == 200, got.text
    print("GET mcp/calls (other) =", got.text[:600])
    body = got.json()
    assert [(c["name"], c["namespace"], c["ok"], c["arg_keys"]) for c in body["calls"]] == [
        ("profile_save", "profile", True, ["profile", "user_id"])
    ]
    # 文字的值（使用者代號、暱稱、傷病部位與補充）整份回應都找不到
    injury = update["injuries"][0]
    for value in (user, update["nickname"], injury["area"], injury["note"]):
        assert value not in got.text, value
    # 數字的值（身高、體重）：時間與耗時本身是數字，可能剛好含 175、78，扣掉這兩欄再找
    rest = json.dumps(
        {
            **body,
            "calls": [{k: v for k, v in c.items() if k not in ("ts", "ms")} for c in body["calls"]],
        }
    )
    for value in (str(update["height_cm"]), str(update["weight_kg"])):
        assert value not in rest, value
    assert zod_errors("McpCalls", body, tmp_path / "zod") == []


# ---- f. resource 的 URI 帶著識別碼（user://profile/<user_id>）：換回模板，回應裡找不到 id（PR #128 審查 P1） ----

USER_ID = "u_secret789"


def test_resource_uris_show_templates_not_ids(api_settings):
    """遠端 MCP（例：Inspector）讀 user://profile/<user_id> 時，稽核的 name 是完整 URI、job_id 是 null。
    other 頁照主 server 掛的名字（命名表 mounted_uri）換回模板；對不上的只留 scheme 和 namespace。"""
    _write(api_settings.runs_dir, [
        _row("2026-12-14T08:00:01", f"user://profile/{USER_ID}", "profile", {}, kind="resource"),
        _row("2026-12-14T08:00:02", "gc://standards/rules/bicep_curl", "standards", {}, kind="resource"),
        _row("2026-12-14T08:00:03", f"user://profile/{USER_ID}/extra", "profile", {}, kind="resource"),
        _row("2026-12-14T08:00:04", f"remote://{USER_ID}/notes?x={USER_ID}", None, {},
             kind="resource"),  # namespace 對不到（稽核寫 null）
        _row("2026-12-14T08:00:05", f"user://profile/{USER_ID}", "profile", {}, kind="resource",
             job=JOB),  # 工作的列：不在這一頁
    ])  # fmt: skip
    r = _get(create_app(api_settings))
    assert r.status_code == 200, r.text
    calls = r.json()["calls"]
    assert [(c["kind"], c["name"], c["namespace"]) for c in calls] == [
        ("resource", "remote://{?}", "unknown"),
        ("resource", "user://profile/{?}", "profile"),
        ("resource", "gc://standards/rules/{exercise}", "standards"),
        ("resource", "user://profile/{user_id}", "profile"),
    ]
    assert USER_ID not in r.text
    assert contract_errors("mcp_calls", r.json()) == []


def test_job_pages_keep_the_full_resource_uri(api_settings):
    """只改 other 頁：即時那組（web-…）照舊回稽核記的 URI（跟改之前一樣）。"""
    _write(api_settings.runs_dir, [
        _row("2026-12-14T08:00:01", "gc://standards/rules/bicep_curl", "standards", {}, kind="resource",
             job=LIVE),
    ])  # fmt: skip
    calls = _get(create_app(api_settings), job=LIVE).json()["calls"]
    assert [c["name"] for c in calls] == ["gc://standards/rules/bicep_curl"]


@needs_zod
def test_real_resource_read_does_not_leak_the_user_id(mcp_env, tmp_path):
    """真的經主 server 讀一次 user://profile/<id>（沒帶 job_id），再打 other：看得到那列，看不到 id。"""
    import anyio
    from fastmcp import Client

    from groundedcoach.agents.runner import main_server

    async def read():
        async with Client(main_server()) as c:
            return await c.read_resource(f"user://profile/{USER_ID}")

    assert anyio.run(read)  # 沒填過背景的使用者回預設
    with LiveServer(create_app(mcp_env)) as srv:
        got = httpx.get(f"{srv.url}/api/jobs/{OTHER}/mcp/calls", timeout=5)
    assert got.status_code == 200, got.text
    print("GET mcp/calls (other) =", got.text[:600])
    rows = [(c["kind"], c["name"], c["namespace"], c["ok"]) for c in got.json()["calls"]]
    assert rows == [("resource", "user://profile/{user_id}", "profile", True)]
    assert USER_ID not in got.text
    raw = (mcp_env.runs_dir / audit.AUDIT_FILE).read_text(encoding="utf-8")
    assert USER_ID in raw  # 稽核檔格式不變：原本就記完整 URI
    assert zod_errors("McpCalls", got.json(), tmp_path / "zod") == []
