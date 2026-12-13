"""run.py 的離線測試：假的 HTTP（httpx.MockTransport），不打真的 API、不花錢。

跑法：uv run pytest experiments/X18_live_judge -q
端到端那一個會建主 MCP server（記憶體內），走和真的量測同一條路：直接呼叫 OpenRouterJudge、
經 MCP 呼叫 judge_ask_rep、假模型量開銷、verifier 計時、和規則比。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.judge.providers import openrouter

_spec = importlib.util.spec_from_file_location("x18_run", Path(__file__).with_name("run.py"))
run = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = run  # dataclass 要從 sys.modules 找得到模組
_spec.loader.exec_module(run)

FAKE_KEY = "test-key-0123456789abcdef"  # 假的；只用來確認它不會出現在輸出和檔案裡
# 長得像 OpenRouter 金鑰的假字串：執行時才拼起來，原始碼裡沒有完整的樣子（公開前掃描會擋）
KEY_LOOKALIKE = "sk" + "-or-v1-" + "abcdefgh1234"
SID = "x18test-session"
# configure_env 會改的變數：先交給 monkeypatch，測完還原
TOUCHED = (
    "GC_RUNS_DIR",
    "GC_JUDGE_PROVIDER",
    "GC_JUDGE_CACHE",
    "GC_JUDGE_CACHE_DIR",
    "GC_JUDGE_OPENROUTER_FALLBACK",
    "GC_JUDGE_OPENROUTER_RETRIES",
    "GC_JUDGE_OPENROUTER_PINS",
    "GC_JUDGE_OPENROUTER_MODEL",
    "GC_JUDGE_TIMEOUT_S",
)


# ---------- 小工具 ----------


def test_percentiles():
    xs = list(range(1, 11))
    assert run.p50(xs) == 5.5
    assert run.p90(xs) == pytest.approx(9.1)  # inclusive：1 + 0.9 × 9
    assert run.p90([7.0]) == 7.0
    assert run.p50([]) is None and run.p90([]) is None


def test_estimate_default_run_is_under_the_default_cap():
    est = run.estimate_cost(list(run.MODELS), [1, 3], 10, 2)
    # 每家 (2500＋5500) token × 10 下 × 2 條路；gemini、gpt 0.016，jev 0.00672，clef 0.00608
    assert est == pytest.approx(0.0448)
    assert est < 0.08


def test_budget_refused_before_any_network(capsys):
    rc = run.main(["--session-id", "x", "--work-dir", "/nonexistent", "--max-cost-usd", "0.001"])
    assert rc == 2
    assert "估算花費超過上限" in capsys.readouterr().err


def test_pair_order_alternates():
    assert run.pair_order(0) == ("direct", "mcp")
    assert run.pair_order(1) == ("mcp", "direct")


def test_write_safe_redacts_key(tmp_path):
    p = tmp_path / "a.json"
    assert run.write_safe(p, f'{{"x": "{FAKE_KEY}"}}', FAKE_KEY) is True
    assert FAKE_KEY not in p.read_text()
    # 金鑰沒給，但內容像 OpenRouter 的金鑰也擋
    assert run.write_safe(p, f"Bearer {KEY_LOOKALIKE}", None) is True
    assert run.write_safe(p, '{"ok": true}', FAKE_KEY) is False


def test_entry_numbers():
    entry = {
        "status": 200,
        "response": {
            "usage": {"input_tokens": 1234, "cost": 0.0001},
            "provider": "Google AI Studio",
            "model": "google/gemini-decision-1-20261111",
        },
    }
    assert run.entry_numbers(entry) == {
        "http_status": 200,
        "input_tokens": 1234,
        "cost_usd": 0.0001,
        "provider": "Google AI Studio",
        "served_model": "google/gemini-decision-1-20261111",
    }
    assert run.entry_numbers(None)["cost_usd"] is None


# ---------- 和規則比 ----------


def _rule_checks(trunk_flagged: bool) -> list[dict]:
    def rc(rule, feature, status, value, threshold, op=">"):
        return {
            "rule_id": rule,
            "status": status,
            "reason": "view_not_supported" if status == "unobservable" else None,
            "feature": feature,
            "op": op,
            "threshold": threshold,
            "value": value,
            "triggered_by": "primary" if status == "flagged" else None,
        }

    return [
        rc("upper_arm_swing", "upper_arm_range_deg", "ok", 10.0, 35.0),
        rc("trunk_swing", "trunk_swing_deg", "flagged" if trunk_flagged else "ok", 3.0, 10.0),
        rc("elbow_flare", "elbow_hip_dx_norm_max", "unobservable", None, 0.35),
        rc("eccentric_fast", "eccentric_sec", "flagged", 0.5, 0.8, "<"),
    ]


def _session(reps: tuple[int, ...] = (1, 2)) -> dict:
    rows = []
    for r in reps:
        flagged = r == 1
        rows.append(
            {
                "rep": r,
                "exercise": "bicep_curl",
                "side": "right",
                "t_start": float(r),
                "t_end": float(r) + 2.0,
                "counted": True,
                "view": "34",
                "trunk_swing_deg": 3.0,
                "upper_arm_range_deg": 10.0,
                "eccentric_sec": 0.5,
                "flags": ["trunk_swing", "eccentric_fast"] if flagged else ["eccentric_fast"],
                "rule_checks": _rule_checks(flagged),
            }
        )
    keyframes = [
        {
            "id": f"rep{r}_{role}",
            "rep": r,
            "role": role,
            "frame_idx": 0,
            "t_sec": 0.0,
            "ref": f"keyframes/{SID}/rep{r}_{role}.jpg",
            "w": 768,
            "h": 432,
            "sha256": "0" * 64,
        }
        for r in reps
        for role in ("bottom", "mid", "top")
    ]
    return {
        "session_id": SID,
        "exercise": "bicep_curl",
        "summary": {
            "reps_counted": len(reps),
            "reps_rejected": 0,
            "duration_sec": 5.0,
            "dominant_view": "34",
            "mean_keypoint_conf": 0.9,
        },
        "model": {"pose": "mediapipe_full"},
        "reps": rows,
        "keyframes": keyframes,
    }


def _row(rep, qid, choice, probs, kind="form"):
    return {
        "rep": rep,
        "question_id": qid,
        "kind": kind,
        "choice": choice,
        "probabilities": probs,
        "verdict": choice,
        "judgeable": True,
        "reason": None,
    }


def test_compare_counts_agree_and_disagree():
    session = _session((1,))
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    none = {"none": 0.9, "slight": 0.05, "large": 0.03, "cannot_tell": 0.02}
    rows = [
        _row(1, "arm_visible", "true", {"true": 0.95, "false": 0.05}, kind="visibility"),
        _row(1, "upper_arm_swing", "none", none),  # 規則沒旗標、模型說沒有 ⇒ 一致
        _row(1, "torso_swing", "none", none),  # 規則有旗標、模型說沒有 ⇒ 不一致
    ]
    mapped = {"upper_arm_swing": "upper_arm_swing", "trunk_swing": "torso_swing"}
    per_rule, cases = run.compare(session, rules, {1: rows}, mapped)
    assert per_rule["upper_arm_swing"]["agree"] == 1
    assert per_rule["trunk_swing"]["disagree"] == 1
    assert per_rule["eccentric_fast"]["no_model_result"] == 1  # 沒有對應的題目
    a = run.agreement_numbers(cases, mapped)
    assert (a["comparable"], a["agree"], a["disagree"]) == (2, 1, 1)
    assert a["strict"] == 0.5 and a["decided"] == 0.5
    assert a["not_agree"][0]["rule"] == "trunk_swing"


def test_compare_failed_call_is_no_model_result():
    session = _session((1,))
    rules = load_exercise("bicep_curl", EXERCISES_DIR)
    mapped = {"upper_arm_swing": "upper_arm_swing", "trunk_swing": "torso_swing"}
    _, cases = run.compare(session, rules, {1: None}, mapped)
    a = run.agreement_numbers(cases, mapped)
    assert a["comparable"] == 2 and a["no_model_result"] == 2 and a["strict"] == 0.0


# ---------- 端到端（假的 HTTP） ----------


def _answers(questions: dict) -> dict:
    out = {}
    for qid, q in questions.items():
        if q["type"] == "noul":
            out[qid] = {"type": "noul", "noul": 0.9, "confidence": 0.9}
        else:
            opts = list(q["criteria"])
            rest = round(0.15 / (len(opts) - 1), 6)
            probs = {o: (0.85 if i == 0 else rest) for i, o in enumerate(opts)}
            out[qid] = {"type": "choice", "choice": opts[0], "probabilities": probs}
    return out


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """暫存的 runs（session＋關鍵幀）、假金鑰、假的 HTTP；環境變數與 MODELS 測完還原。"""
    work = tmp_path / "work"
    runs = work / "runs"
    session = _session()
    for kf in session["keyframes"]:
        p = runs / kf["ref"]
        p.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(p), np.full((432, 768, 3), 90 + kf["rep"], np.uint8))
    (runs / "sessions").mkdir(parents=True)
    (runs / "sessions" / f"{SID}.json").write_text(json.dumps(session), "utf-8")

    for name in TOUCHED:
        monkeypatch.setenv(name, "placeholder")
        monkeypatch.delenv(name)
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setattr(openrouter, "MODELS", dict(openrouter.MODELS))

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"auth": request.headers.get("authorization"), "body": body})
        n_images = sum(isinstance(p, dict) for p in body["state"])
        resp = {
            "id": "gen-dec-test",
            "model": body["model"],
            "provider": "Prov A",
            "answers": _answers(body["questions"]),
            "usage": {"input_tokens": 1000 + 1500 * n_images, "cost": 0.0001},
        }
        return httpx.Response(200, json=resp)

    mock = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient

    class MockClient(real_client):  # 經 MCP 那條路自己建 OpenRouterJudge，只能從這裡換掉傳輸
        def __init__(self, *a, **kw):
            kw["transport"] = mock
            super().__init__(*a, **kw)

    monkeypatch.setattr(httpx, "AsyncClient", MockClient)
    return {"tmp": tmp_path, "work": work, "runs": runs, "seen": seen}


def test_end_to_end_offline(ws, capsys):
    raw = ws["tmp"] / "raw"
    argv = [
        "--session-id",
        SID,
        "--work-dir",
        str(ws["work"]),
        "--models",
        "jev,gpt",
        "--frames",
        "1,3",
        "--max-reps",
        "2",
        "--fake-n",
        "2",
        "--verifier-iters",
        "1",
        "--tls-n",
        "0",
        "--raw-dir",
        str(raw),
    ]
    rc = run.main(argv)
    out = capsys.readouterr().out
    assert rc == 0, out

    (run_dir,) = list(raw.iterdir())
    calls = [json.loads(x) for x in (run_dir / "calls.jsonl").read_text().splitlines()]
    assert len(calls) == 2 * 2 * 2 * 2  # 下 × 張數 × 家 × 條路
    assert all(c["ok"] and c["http_status"] == 200 for c in calls)
    assert {c["path"] for c in calls} == {"direct", "mcp"}
    assert all(c["response_file"] and (run_dir / c["response_file"]).is_file() for c in calls)
    assert {c["frames"]: c["input_tokens"] for c in calls} == {1: 2500, 3: 5500}

    # 每次都真的送出 HTTP（快取 refresh），帶金鑰；gpt 用的是 OpenAI 的決策模型；不備援、張數對
    seen = ws["seen"]
    assert len(seen) == len(calls) + 2  # 每家暖身 1 次（不進統計）
    warm = (run_dir / "warmup.jsonl").read_text().splitlines()
    assert [json.loads(w)["model"] for w in warm] == ["jev", "gpt"]
    assert all(s["auth"] == f"Bearer {FAKE_KEY}" for s in seen)
    assert {s["body"]["model"] for s in seen} == {run.MODELS["jev"], run.MODELS["gpt"]}
    assert sorted({sum(isinstance(p, dict) for p in s["body"]["state"]) for s in seen}) == [1, 3]
    # 兩條路問的題目一樣（角度 34 不問只適用正面的 elbow_flare）
    qsets = {tuple(sorted(s["body"]["questions"])) for s in seen}
    assert qsets == {
        ("arm_visible", "top_range", "torso_swing", "upper_arm_swing", "whole_body_in_frame")
    }

    # 稽核看得到經 MCP 的呼叫，帶 job_id
    audit = [json.loads(x) for x in (run_dir / "mcp_audit.jsonl").read_text().splitlines()]
    judge_rows = [a for a in audit if a["name"] == "judge_ask_rep"]
    mcp_calls = [c for c in calls if c["path"] == "mcp"]
    real_rows = [a for a in judge_rows if a["job_id"] and a["job_id"].count("-") == 1]
    assert len(real_rows) == len(mcp_calls)
    assert any(a["name"] == "verifier_check_claim" for a in audit)

    timing = json.loads((run_dir / "timing.json").read_text())
    assert len(timing["fake"]["mcp_ms"]) == 2 and len(timing["fake"]["service_ms"]) == 2
    assert len(timing["verifier"]["check_claim_mcp_ms"]) == 2
    assert timing["verifier"]["check_claim_errors"] == {}

    agree = json.loads((run_dir / "agreement.json").read_text())
    assert agree["mapped_rules"] == {
        "upper_arm_swing": "upper_arm_swing",
        "trunk_swing": "torso_swing",
    }
    # 假模型都答 none：第 1 下 trunk_swing 有旗標 ⇒ 不一致，其他 3 列一致
    a = agree["summary"]["mcp|jev|3"]
    assert (a["comparable"], a["agree"], a["disagree"]) == (4, 3, 1)

    # 金鑰沒有出現在任何寫出的檔和輸出
    for p in run_dir.rglob("*"):
        if p.is_file():
            assert FAKE_KEY not in p.read_text("utf-8"), p.name
    assert FAKE_KEY not in out
    assert "X18: 16/16 calls ok" in out
    assert os.environ.get("GC_JUDGE_CACHE") == "refresh"  # 量測時的設定（測完由 monkeypatch 還原）
