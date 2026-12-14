"""ROY-787：GET /api/jobs/{job_id}/mcp/calls：一個工作的完整流程紀錄（Agent 流程紀錄頁用）。

資料來源：runs/mcp_audit.jsonl（每次 MCP 呼叫）、runs/judge_calls.jsonl（決策模型）、runs/llm_calls.jsonl
（語言模型）、這個工作的進度事件（毫秒時間、哪一站）、報告（查核結果）。回應照合約 McpCalls
（contracts/src/mcp_calls.ts）。不給 user_id、提示詞、模型回的原文；MCP 參數只給鍵名。
"""

from __future__ import annotations

import dataclasses
import json

import httpx
import pytest

from groundedcoach.api.app import create_app
from groundedcoach.api.jobs import JobRequest
from groundedcoach.mcp.middleware import audit
from tests.api.conftest import LiveServer, contract_errors, needs_zod, zod_errors

JOB = "job_20261213134027_0e1e44f3"
SID = "s_20261213134027_0e1e44f3"
USER = "4bd88e8b-d1e7-4437-a8f5-b07d8bb1a243"  # 不能出現在回應裡
PROMPT_TEXT = "SYSTEM PROMPT do-not-leak"
LLM_TEXT = "LLM RAW OUTPUT do-not-leak"
SEVEN = ["vision", "standards", "judge", "verifier", "profile", "session", "coach"]


def _audit(ts, kind, name, ns, ms, args=None, ok=True, job=JOB):
    return {"ts": ts, "kind": kind, "name": name, "args": args if args is not None else {}, "ok": ok,
            "ms": ms, "namespace": ns, "job_id": job}  # fmt: skip


def _event(seq, ts, step, phase, ms=None, kind=None, name=None, ok=None):
    return {"seq": seq, "ts": ts, "job_id": JOB, "step_id": step, "step_name": step, "phase": phase,
            "state": "done" if phase != "start" else "running", "ms": ms, "progress": None, "error": None,
            "kind": kind, "name": name, "ok": ok, "stub": None if kind is None else False}  # fmt: skip


def _judge(rep, latency, outcome="ok", session=SID):
    results = [
        {"question_id": "torso_swing", "choice": "none", "probabilities": {"none": 0.73},
         "raw_confidence": 0.73, "verdict": "no", "judgeable": True},
        {"question_id": "elbow_flare", "choice": None, "probabilities": None, "raw_confidence": None,
         "verdict": None, "judgeable": False},
    ]  # fmt: skip
    return {"ts": "2026-12-13T13:40:48Z", "provider": "openrouter", "model": "google/gemini-decision-1",
            "upstream": "Google AI Studio", "session_id": session, "exercise": "bicep_curl", "rep": rep,
            "question_ids": ["torso_swing"], "keyframe_ids": [f"rep{rep}_mid"], "latency_ms": latency,
            "cost_usd": 0.0004, "outcome": outcome, "error_type": None if outcome == "ok" else "TimeoutError",
            "results": json.dumps(results)}  # fmt: skip


def _no_reply(rep, outcome, error_type, session=SID):
    """judge/service.py 沒拿到模型回應時寫的一列（ROY-795）：model、upstream、cost 是 null，每題不可判。"""
    blank = [{"question_id": q, "choice": None, "probabilities": {}, "raw_confidence": None, "verdict": None,
              "judgeable": False} for q in ("torso_swing", "elbow_flare")]  # fmt: skip
    return {"ts": "2026-12-13T13:40:49Z", "provider": "openrouter", "model": None, "upstream": None,
            "session_id": session, "exercise": "bicep_curl", "rep": rep,
            "question_ids": ["torso_swing", "elbow_flare"], "keyframe_ids": [f"rep{rep}_mid"],
            "latency_ms": 3001.2, "cost_usd": None, "outcome": outcome, "error_type": error_type,
            "results": blank}  # fmt: skip


def _view_not_supported(rep, session=SID):
    """judge/service.py 在這一下沒有適合這個視角的題時寫的一列（ROY-798）：沒呼叫模型，question_ids 是空的。"""
    blank = [{"question_id": q, "choice": None, "probabilities": {}, "raw_confidence": None, "verdict": None,
              "judgeable": False} for q in ("torso_swing", "elbow_flare")]  # fmt: skip
    return {"ts": "2026-12-13T13:40:50Z", "provider": "openrouter", "model": None, "upstream": None,
            "session_id": session, "exercise": "bicep_curl", "rep": rep, "question_ids": [],
            "keyframe_ids": [f"rep{rep}_mid"], "latency_ms": 0.0, "cost_usd": None,
            "outcome": "view_not_supported", "error_type": None, "results": blank}  # fmt: skip


def _llm(session=SID):
    return {"call_id": "c1", "ts": "2026-12-13T13:40:54+00:00", "model": "qwen/qwen4-35b-a3b", "mode": "coach",
            "lang": "zh", "session_id": session, "prompt_ref": "coach_report_v1", "prompt": PROMPT_TEXT,
            "prompt_tokens": 1500, "completion_tokens": 228, "cost_usd": 0.0003618, "latency_ms": 4101.5,
            "n_images": 0, "text": LLM_TEXT, "role": "coach", "provider": "Alibaba", "finish_reason": "stop",
            "schema_ok": True, "error": None, "fallback_from": None}  # fmt: skip


def _verifier(status, reason=None, check="all"):
    return {"status": status, "inner_verdict": "supported", "check": check, "reason": "x" if reason else None,
            "reason_code": reason, "original_text": None}  # fmt: skip


REPORT = {
    "session_id": SID,
    "user_id": USER,
    "exercise": "bicep_curl",
    "sections": {"overview": {"reps_counted": 8}},
    "claims": [
        {"id": "s1", "text": "計入 8 下。", "rule_id": None, "verifier": _verifier("verified")},
        {
            "id": "s3",
            "text": "上臂穩定。",
            "rule_id": "upper_arm_swing",
            "verifier": _verifier("verified"),
        },
    ],
    "removed": [
        {
            "id": "s2",
            "text": "第 6 下身體不要擺。",
            "rule_id": "trunk_swing",
            "verifier": _verifier("undecidable", "rule_model_disagree", "cross_model"),
        },
        {
            "id": "s4",
            "text": "下一組身體不要擺。",
            "rule_id": "trunk_swing",
            "verifier": _verifier("undecidable", "rule_model_disagree", "cross_model"),
        },
    ],  # fmt: skip
}


def _write_lines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)) + "\n" for r in rows),
                    encoding="utf-8")  # fmt: skip


def _setup(app, runs, *, report=True):
    """一組縮小版的 21:40 真跑：profile、standards、vision、兩下 judge（同時發出）、coach 的 prompt、存報告。"""
    req = JobRequest(
        JOB, SID, USER, "bicep_curl", "zh", f"uploads/{JOB}/source.mp4", "2026-12-13T13:40:27.707Z"
    )
    app.state.jobs.create(req)
    _write_lines(runs / audit.AUDIT_FILE, [
        _audit("2026-12-13T13:40:35", "tool", "profile_get", "profile", 45.79, {"user_id": USER}),
        _audit("2026-12-13T13:40:35", "resource", "gc://standards/rules/bicep_curl", "standards", 40.82),
        _audit("2026-12-13T13:40:45", "tool", "vision_analyze_set", "vision", 10037.11,
               {"video_ref": f"uploads/{JOB}/normalized.mp4", "user_id": USER, "exercise": "bicep_curl"}),
        _audit("2026-12-13T13:40:46", "tool", "judge_ask_rep", "judge", 1443.26, {"session_id": SID, "rep": 2}),
        _audit("2026-12-13T13:40:48", "tool", "judge_ask_rep", "judge", 2599.6, {"session_id": SID, "rep": 1},
               ok=False),
        _audit("2026-12-13T13:40:46", "tool", "judge_ask_rep", "judge", 1.0, {"rep": 1}, job="job_other"),
        _audit("2026-12-13T13:40:49", "prompt", "coach_report", "coach", 1.13, {"user_id": USER, "lang": "zh"}),
        _audit("2026-12-13T13:40:54", "tool", "session_save_report", "session", 112.42,
               {"user_id": USER, "report": {"summary": PROMPT_TEXT}}),
        "{broken",
    ])  # fmt: skip
    _write_lines(runs / "jobs" / f"{JOB}.events.jsonl", [
        _event(1, "2026-12-13T13:40:35.221Z", "profile", "start"),
        _event(2, "2026-12-13T13:40:35.353Z", "profile", "mcp_call", 129, "tool", "profile_get", True),
        _event(3, "2026-12-13T13:40:35.371Z", "standards", "mcp_call", 59, "resource",
               "gc://standards/rules/{exercise}", True),
        _event(4, "2026-12-13T13:40:45.437Z", "pose", "mcp_call", 10048, "tool", "vision_analyze_set", True),
        _event(5, "2026-12-13T13:40:46.900Z", "judge", "mcp_call", 1448, "tool", "judge_ask_rep", True),
        _event(6, "2026-12-13T13:40:48.056Z", "judge", "mcp_call", 2605, "tool", "judge_ask_rep", False),
        _event(7, "2026-12-13T13:40:49.923Z", "coach", "mcp_call", 3, "prompt", "coach_report", True),
        # session_save_report 沒有對應的事件：時間改用稽核的秒數算
    ])  # fmt: skip
    _write_lines(runs / "judge_calls.jsonl", [_judge(2, 1396.0), _judge(1, 2579.8, "timeout"),
                                              _judge(3, 1.0, session="s_other")])  # fmt: skip
    _write_lines(runs / "llm_calls.jsonl", [_llm(), _llm(session="s_other")])
    if report:
        app.state.jobs.reports.save(USER, SID, REPORT)


def _get(app, job=JOB, headers=None):
    with LiveServer(app) as srv:
        return httpx.get(f"{srv.url}/api/jobs/{job}/mcp/calls", headers=headers or {}, timeout=5)


def test_calls_list_every_audit_row_of_this_job_in_order(api_settings):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    r = _get(app)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["job_id"], body["session_id"], body["exercise"]) == (JOB, SID, "bicep_curl")
    assert body["namespaces"] == SEVEN
    calls = body["calls"]
    # 這個工作 7 列（別的工作、壞掉的行不算），照稽核順序
    assert [c["seq"] for c in calls] == [1, 2, 3, 4, 5, 6, 7]
    assert [c["name"] for c in calls] == [
        "profile_get", "gc://standards/rules/bicep_curl", "vision_analyze_set", "judge_ask_rep",
        "judge_ask_rep", "coach_report", "session_save_report",
    ]  # fmt: skip
    assert [c["namespace"] for c in calls] == [
        "profile",
        "standards",
        "vision",
        "judge",
        "judge",
        "coach",
        "session",
    ]
    assert [c["ok"] for c in calls] == [True, True, True, True, False, True, True]
    assert calls[0]["ts"] == "2026-12-13T13:40:35Z"  # 稽核沒有時區：補上 UTC 的 Z
    # 參數只給鍵名；rep 另給一欄
    assert calls[0]["arg_keys"] == ["user_id"]
    assert calls[2]["arg_keys"] == ["video_ref", "user_id", "exercise"]
    assert [c["rep"] for c in calls] == [None, None, None, 2, 1, None, None]
    # 開始時間：對得到進度事件時用事件的毫秒（結束時間減 client 的耗時），從工作建立算起
    assert calls[0]["t_ms"] == pytest.approx(35353 - 129 - 27707, abs=1)
    assert calls[1]["t_ms"] == pytest.approx(35371 - 59 - 27707, abs=1)  # 事件名是樣板也對得到
    assert calls[3]["t_ms"] == pytest.approx(46900 - 1448 - 27707, abs=1)
    assert [c["step_id"] for c in calls] == [
        "profile",
        "standards",
        "pose",
        "judge",
        "judge",
        "coach",
        None,
    ]
    # 對不到事件：稽核的秒數減 MCP 的耗時
    assert calls[6]["t_ms"] == pytest.approx(54000 - 112.42 - 27707, abs=1)
    assert body["started_at"] == "2026-12-13T13:40:27.707Z"
    assert contract_errors("mcp_calls", body) == []


def test_judge_and_language_model_calls_of_this_session(api_settings):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    body = _get(app).json()
    assert [(j["rep"], j["outcome"], j["latency_ms"]) for j in body["judge"]] == [
        (2, "ok", 1396.0),
        (1, "timeout", 2579.8),
    ]
    j = body["judge"][0]
    assert (
        j["model"] == "google/gemini-decision-1"
        and j["cost_usd"] == 0.0004
        and j["error_type"] is None
    )
    assert body["judge"][1]["error_type"] == "TimeoutError"
    assert j["answers"] == [
        {"question_id": "torso_swing", "choice": "none", "probability": 0.73, "judgeable": True},
        {"question_id": "elbow_flare", "choice": None, "probability": None, "judgeable": False},
    ]
    assert body["llm"] == [{
        "ts": "2026-12-13T13:40:54Z", "role": "coach", "model": "qwen/qwen4-35b-a3b", "latency_ms": 4101.5,
        "prompt_tokens": 1500, "completion_tokens": 228, "cost_usd": 0.0003618, "finish_reason": "stop",
        "schema_ok": True, "ok": True, "fallback_from": None,
    }]  # fmt: skip


def test_model_timeout_without_a_model_is_still_listed(api_settings):
    """ROY-795：第 2 下模型逾時，judge_calls.jsonl 那一列 model 是 null：照樣回（model 是 null），畫面才標得出失敗。
    model 是 null 又 ok 的列（寫入端不會寫）照舊不回；別的 session 的照舊不回。"""
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    _write_lines(api_settings.runs_dir / "judge_calls.jsonl", [
        _judge(1, 1396.0), _no_reply(2, "timeout", "TimeoutError"), _no_reply(3, "ok", None),
        _no_reply(2, "timeout", "TimeoutError", session="s_other"),
    ])  # fmt: skip
    body = _get(app).json()
    assert [(j["rep"], j["model"], j["outcome"]) for j in body["judge"]] == [
        (1, "google/gemini-decision-1", "ok"),
        (2, None, "timeout"),
    ]
    assert body["judge"][1] == {
        "ts": "2026-12-13T13:40:49Z", "rep": 2, "model": None, "latency_ms": 3001.2, "cost_usd": None,
        "outcome": "timeout", "error_type": "TimeoutError",
        "answers": [
            {"question_id": "torso_swing", "choice": None, "probability": None, "judgeable": False},
            {"question_id": "elbow_flare", "choice": None, "probability": None, "judgeable": False},
        ],
        "question_ids": ["torso_swing", "elbow_flare"],
    }  # fmt: skip
    assert contract_errors("mcp_calls", body) == []


@needs_zod
def test_model_timeout_without_a_model_passes_the_zod_contract(api_settings, tmp_path):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    _write_lines(
        api_settings.runs_dir / "judge_calls.jsonl", [_no_reply(2, "timeout", "TimeoutError")]
    )
    body = _get(app).json()
    assert [j["model"] for j in body["judge"]] == [None]
    assert zod_errors("McpCalls", body, tmp_path / "zod") == []


def test_judge_rows_carry_the_questions_actually_asked(api_settings):
    """ROY-798：每一列回寫入端記的 question_ids（這一下實際問模型的題）。逾時那一下這個視角不問的題不在裡面；
    整下都不問（view_not_supported）是空陣列；舊紀錄沒有這欄、或這欄壞掉（不是非空字串的清單）就不給這個鍵，
    畫面照舊推（合約裡是 optional）。"""
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    timeout_one = {**_no_reply(2, "timeout", "TimeoutError"), "question_ids": ["torso_swing"]}
    old = {k: v for k, v in _judge(3, 1396.0).items() if k != "question_ids"}
    broken = [
        {**_judge(4, 1.0), "question_ids": bad}
        for bad in ("torso_swing", ["torso_swing", ""], [1], None)
    ]
    _write_lines(api_settings.runs_dir / "judge_calls.jsonl",
                 [_judge(1, 1396.0), timeout_one, _view_not_supported(5), old, *broken])  # fmt: skip
    body = _get(app).json()
    missing = "（沒有這個鍵）"
    assert [(j["rep"], j["outcome"], j.get("question_ids", missing)) for j in body["judge"]] == [
        (1, "ok", ["torso_swing"]),
        (2, "timeout", ["torso_swing"]),
        (5, "view_not_supported", []),
        (3, "ok", missing),
        (4, "ok", missing),
        (4, "ok", missing),
        (4, "ok", missing),
        (4, "ok", missing),
    ]
    # 每題的回答照舊回全部的題（沒問的也在），問了哪些看 question_ids
    assert [a["question_id"] for a in body["judge"][1]["answers"]] == ["torso_swing", "elbow_flare"]
    assert contract_errors("mcp_calls", body) == []


@needs_zod
def test_judge_rows_with_question_ids_pass_the_zod_contract(api_settings, tmp_path):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    old = {k: v for k, v in _judge(3, 1396.0).items() if k != "question_ids"}
    _write_lines(api_settings.runs_dir / "judge_calls.jsonl",
                 [_judge(1, 1396.0), _no_reply(2, "timeout", "TimeoutError"), _view_not_supported(5), old])  # fmt: skip
    body = _get(app).json()
    assert [j.get("question_ids") for j in body["judge"]] == [
        ["torso_swing"],
        ["torso_swing", "elbow_flare"],
        [],
        None,
    ]
    assert zod_errors("McpCalls", body, tmp_path / "zod") == []


def test_verifier_summary_comes_from_the_report(api_settings):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    body = _get(app).json()
    v = body["verifier"]
    assert v["mcp_calls"] == 0  # ROY-788 前查核不經 MCP：照實是 0
    assert (v["passed"], v["blocked"]) == (2, 2)
    assert v["reasons"] == [{"reason_code": "rule_model_disagree", "count": 2}]
    assert [(s["id"], s["blocked"]) for s in v["sentences"]] == [("s1", False), ("s3", False), ("s2", True),
                                                                 ("s4", True)]  # fmt: skip
    assert v["sentences"][2]["check"] == "cross_model"
    assert body["reps_counted"] == 8


def test_never_leaks_user_id_prompt_or_model_text(api_settings):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    r = _get(app)
    assert r.status_code == 200, r.text
    raw = r.text
    assert USER not in raw
    assert PROMPT_TEXT not in raw and LLM_TEXT not in raw
    assert "normalized.mp4" not in raw  # 參數的值一律不給


def test_without_report_the_verifier_is_null(api_settings):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir, report=False)
    body = _get(app).json()
    assert body["verifier"] is None
    assert len(body["calls"]) == 7
    assert contract_errors("mcp_calls", body) == []


def test_unknown_job_is_404(api_settings):
    r = _get(create_app(api_settings), job="job_nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_needs_the_demo_code(api_settings, monkeypatch):
    """預設守門：要示範碼；沒帶、帶錯都 401，帶對才 200。"""
    monkeypatch.setenv("GC_API_OPEN", "0")
    monkeypatch.setenv("GC_API_KEYS", "calls-test-code-787")
    app = create_app(dataclasses.replace(api_settings, open=False))
    _setup(app, api_settings.runs_dir)
    with LiveServer(app) as srv:
        url = f"{srv.url}/api/jobs/{JOB}/mcp/calls"
        none = httpx.get(url, timeout=5)
        wrong = httpx.get(url, headers={"Authorization": "Bearer nope"}, timeout=5)
        ok = httpx.get(url, headers={"Authorization": "Bearer calls-test-code-787"}, timeout=5)
    for r in (none, wrong):
        assert r.status_code == 401, r.text
        assert r.json()["error"]["code"] == "unauthorized"
    assert ok.status_code == 200
    assert "calls-test-code-787" not in ok.text


@needs_zod
def test_calls_pass_the_zod_contract(api_settings, tmp_path):
    app = create_app(api_settings)
    _setup(app, api_settings.runs_dir)
    body = _get(app).json()
    assert zod_errors("McpCalls", body, tmp_path / "zod") == []
