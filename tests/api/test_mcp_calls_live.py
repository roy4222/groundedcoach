"""ROY-781 第 3b 階段：GET /api/jobs/web-<set_key>/mcp/calls：即時那組的每一下（Agent 流程紀錄頁用）。

即時頁每一下打 POST /api/live/reps，經 MCP 依序呼叫 judge_ask_live_rep、verifier_check_rep，稽核檔
runs/mcp_audit.jsonl 每一下多兩列，job_id 是 web-<set_key>（set_key 是 UUID）。這種 id 不是工作（job store
裡沒有），只用稽核檔裡這個 job_id 的列組出合約 McpCalls：一個步驟「live_rep」（即時每一下），
每一列帶第幾下（Verifier 的列從參數 rep_row.rep 取）。稽核裡沒有這組的列＝404，跟不存在的工作一樣。
"""

from __future__ import annotations

import dataclasses
import json
import uuid

import httpx
import pytest

from groundedcoach.agents.runner import reset_main_server
from groundedcoach.api import agent_log
from groundedcoach.api.app import create_app
from groundedcoach.mcp.middleware import audit
from tests.api import test_live_reps as lr
from tests.api.conftest import LiveServer, contract_errors, needs_zod, zod_errors

SET = "1b4e28ba-2fa1-41d2-883f-0016d3cca427"
LIVE = f"web-{SET}"
OTHER_SET = "9f1c2d3e-4b5a-4c6d-8e7f-001122334455"
JUDGE_SECRET = "MODEL-ANSWER do-not-leak"  # 參數的值（模型的回答、瀏覽器的數字）不能出現在回應裡
RULE_VALUE = 37.123456


def _row(ts, name, ns, ms, args, job=LIVE, ok=True):
    return {"ts": ts, "kind": "tool", "name": name, "args": args, "ok": ok, "ms": ms, "namespace": ns,
            "job_id": job}  # fmt: skip


def _judge_args(rep, sid=LIVE):
    return {"session_id": sid, "exercise": "bicep_curl", "rep": rep,
            "keyframe_ids": [f"rep{rep}_bottom", f"rep{rep}_mid"], "view": None}  # fmt: skip


def _verifier_args(rep):
    rep_row = {"rep": rep, "exercise": "bicep_curl", "view": None, "counted": True, "flags": [],
               "rule_checks": [{"rule_id": "trunk_swing", "value": RULE_VALUE}]}  # fmt: skip
    return {
        "exercise": "bicep_curl",
        "rep_row": rep_row,
        "judge_results": [{"reason": JUDGE_SECRET}],
    }


def _pair(rep, t_judge, t_verifier, job=LIVE, judge_ok=True):
    return [
        _row(t_judge, "judge_ask_live_rep", "judge", 1450.5, _judge_args(rep, job), job, judge_ok),
        _row(t_verifier, "verifier_check_rep", "verifier", 3.2, _verifier_args(rep), job),
    ]


def _write(runs, rows):
    runs.mkdir(parents=True, exist_ok=True)
    (runs / audit.AUDIT_FILE).write_text(
        "".join(
            (r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows
        ),
        encoding="utf-8",
    )


def _setup(runs):
    """兩下（每下 judge、verifier 各一列），中間夾別的組、別的工作、沒帶 job_id 的列、壞掉的行。"""
    _write(runs, [
        *_pair(1, "2026-12-14T08:00:03", "2026-12-14T08:00:03"),
        *_pair(1, "2026-12-14T08:00:04", "2026-12-14T08:00:04", job=f"web-{OTHER_SET}"),
        _row("2026-12-14T08:00:04", "judge_ask_rep", "judge", 9.0, {"session_id": LIVE, "rep": 9},
             job="job_20261214080000_aaaaaaaa"),  # 參數裡有這組的 id，job_id 卻是別的工作
        _row("2026-12-14T08:00:05", "verifier_check_rep", "verifier", 1.0, _verifier_args(7), job=None),
        "{broken " + LIVE,
        *_pair(2, "2026-12-14T08:00:06", "2026-12-14T08:00:06", judge_ok=False),
    ])  # fmt: skip


def _get(app, job=LIVE):
    with LiveServer(app) as srv:
        return httpx.get(f"{srv.url}/api/jobs/{job}/mcp/calls", timeout=5)


@pytest.fixture
def audit_reads(monkeypatch):
    """記下讀了稽核檔幾次（每次讀＝_job_rows 被呼叫一次）。"""
    seen: list[str] = []
    real = audit._job_rows

    def spy(path, job_id):
        seen.append(job_id)
        return real(path, job_id)

    monkeypatch.setattr(audit, "_job_rows", spy)
    return seen


# ---- a. 有這組的列 → 200 -------------------------------------------------------------------


def test_live_set_lists_each_rep_judge_then_verifier(api_settings, audit_reads):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    r = _get(app)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["job_id"], body["session_id"]) == (LIVE, LIVE)
    calls = body["calls"]
    # 每下兩列：judge、verifier；別的組、別的工作、沒帶 job_id 的列、壞掉的行都不算
    assert [(c["seq"], c["name"], c["namespace"], c["rep"]) for c in calls] == [
        (1, "judge_ask_live_rep", "judge", 1),
        (2, "verifier_check_rep", "verifier", 1),
        (3, "judge_ask_live_rep", "judge", 2),
        (4, "verifier_check_rep", "verifier", 2),
    ]
    assert [c["ok"] for c in calls] == [True, True, False, True]
    assert {c["step_id"] for c in calls} == {"live_rep"}  # 一個步驟：即時每一下
    assert calls[0]["arg_keys"] == ["session_id", "exercise", "rep", "keyframe_ids", "view"]
    assert calls[1]["arg_keys"] == ["exercise", "rep_row", "judge_results"]
    assert calls[0]["ts"] == "2026-12-14T08:00:03Z"
    # 時間從這組第一次呼叫開始算（稽核只到秒）：第一下的 judge 是 0
    assert body["started_at"] == "2026-12-14T08:00:01.549Z"
    assert calls[0]["t_ms"] == 0
    assert calls[2]["t_ms"] == pytest.approx(3000.0, abs=1)
    assert [c["t_ms"] for c in calls] == sorted(c["t_ms"] for c in calls)
    # 只有稽核：沒有工作的站、報告、決策模型與語言模型的紀錄
    assert body["stages"] == [] and body["judge"] == [] and body["llm"] == []
    assert body["verifier"] is None and body["reps_counted"] is None and body["total_ms"] is None
    assert body["namespaces"] == list(audit.NAMESPACES)
    assert contract_errors("mcp_calls", body) == []
    assert audit_reads == [LIVE]  # 稽核檔只讀一次


def test_uppercase_uuid_is_the_same_set(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    r = _get(app, job=f"web-{SET.upper()}")
    assert r.status_code == 200, r.text
    assert r.json()["job_id"] == LIVE  # 稽核記的是小寫（live_reps 存的 set_key 是標準格式）
    assert len(r.json()["calls"]) == 4


def test_live_set_never_leaks_argument_values(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    raw = _get(app).text
    assert JUDGE_SECRET not in raw
    assert str(RULE_VALUE) not in raw
    assert "rep1_bottom" not in raw  # 關鍵幀代號也是參數的值
    assert "base64" not in raw and "data:image" not in raw


# ---- b. 沒有這組的列 → 404 ------------------------------------------------------------------


def test_live_set_without_audit_rows_is_404(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    r = _get(app, job=f"web-{uuid.uuid4()}")
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "not_found"


def test_live_set_without_audit_file_is_404(api_settings):
    r = _get(create_app(api_settings))
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


# ---- c. 不合法的 id → 404，不讀稽核檔 ---------------------------------------------------------


@pytest.mark.parametrize(
    "job",
    [
        "web-not-a-uuid",
        f"web-{SET}x",
        f"web-{SET[:-1]}",
        f"web-{SET.replace('-', '')}",  # uuid.UUID 收，但 live_reps 只存標準格式
        f"web_{SET}",
        "web-..%2F..%2Fx",
        "web-%2E%2E",
        "job_nope",
    ],
)
def test_bad_or_unknown_ids_are_404_without_reading_the_audit(api_settings, audit_reads, job):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    r = _get(app, job=job)
    assert r.status_code == 404, r.text
    assert audit_reads == []


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        (LIVE, LIVE),
        (f"web-{SET.upper()}", LIVE),
        (f"WEB-{SET}", None),
        (f"web-{SET}\n", None),  # $ 會放過結尾的換行：要整串比對
        ("web-../../x", None),
        (f"web-{SET}/../x", None),
        (f"web-{{{SET}}}", None),
        (f"web-urn:uuid:{SET}", None),
        ("job_20261213134027_0e1e44f3", None),
        ("", None),
    ],
)
def test_live_set_id_only_takes_web_dash_uuid(job_id, expected):
    assert agent_log.live_set_id(job_id) == expected


# ---- d. 別的組、別的工作不混進來 ---------------------------------------------------------------


def test_other_sets_and_jobs_stay_separate(api_settings):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    other = _get(app, job=f"web-{OTHER_SET}").json()
    assert [(c["name"], c["rep"]) for c in other["calls"]] == [
        ("judge_ask_live_rep", 1),
        ("verifier_check_rep", 1),
    ]
    assert other["job_id"] == f"web-{OTHER_SET}"
    # 參數裡帶了這組 id 的別的工作不算進來；工作本身沒有就照舊 404
    assert _get(app, job="job_20261214080000_aaaaaaaa").status_code == 404


@needs_zod
def test_live_set_passes_the_zod_contract(api_settings, tmp_path):
    app = create_app(api_settings)
    _setup(api_settings.runs_dir)
    body = _get(app).json()
    assert zod_errors("McpCalls", body, tmp_path / "zod") == []


# ---- 真的打兩下 POST /api/live/reps（假模型）再讀 ------------------------------------------------


@pytest.fixture
def live_env(api_settings, monkeypatch):
    for name in lr.LIVE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GC_RUNS_DIR", str(api_settings.runs_dir))
    monkeypatch.setenv("GC_JUDGE_PROVIDER", "fake")
    monkeypatch.setenv("GC_LIVE_JUDGE", "on")
    reset_main_server()  # 主 server 照這個測試的 runs 資料夾重建（稽核檔寫在這裡）
    yield api_settings
    reset_main_server()


def test_two_real_reps_show_four_calls(live_env):
    m = lr.meta(rep=1)
    with LiveServer(create_app(dataclasses.replace(live_env))) as srv:
        for rep in (1, 2):
            r = lr.post(srv.url, {**m, "rep": rep})
            assert r.status_code == 200, r.text
        got = httpx.get(f"{srv.url}/api/jobs/web-{m['set_key']}/mcp/calls", timeout=5)
    assert got.status_code == 200, got.text
    body = got.json()
    print("GET mcp/calls (live) =", json.dumps(body, ensure_ascii=False)[:800])
    assert [(c["name"], c["namespace"], c["rep"], c["ok"]) for c in body["calls"]] == [
        ("judge_ask_live_rep", "judge", 1, True),
        ("verifier_check_rep", "verifier", 1, True),
        ("judge_ask_live_rep", "judge", 2, True),
        ("verifier_check_rep", "verifier", 2, True),
    ]
    assert contract_errors("mcp_calls", body) == []
