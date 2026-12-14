"""ROY-796：POST /api/live/reps 分兩段送，讓模型在使用者放下時就開始判斷。

- phase peak（動作到位就送）：帶關鍵幀，後端只經 MCP 問模型（judge_ask_live_rep），結果暫存在記憶體。
- phase final（這一下結算才送）：只帶 meta（最終的 rules，不帶圖），後端拿暫存的模型結果（peak 還在跑就等，
  最多等 GC_LIVE_JUDGE_TIMEOUT_S），再經 MCP 查核（verifier_check_rep），回完整的 LiveRepResult。
- 不給 phase：和以前一樣（test_live_reps.py 整份照舊）。

和 test_live_reps.py 一樣全部經真的開埠的 server 打，模型是假模型（GC_JUDGE_PROVIDER=fake，不連網）。
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

from groundedcoach.api.routes import live_reps
from tests.api import test_live_reps as base
from tests.api.conftest import contract_errors, needs_zod, zod_errors
from tests.api.test_live_reps import PATH, RULES, assert_error, files, meta, post

# 同一個 fixture：假模型、GC_LIVE_JUDGE=on、runs 在這個測試的暫存資料夾、每個測試前後重建主 server
live = base.live

RESULT_KEYS = {"set_key", "rep", "status", "n_issues", "checks", "model", "timing", "rule_source"}
NO_PEAK = {"model": None, "judgeable": False, "reason": "no_peak", "latency_ms": None}


def peak_of(m: dict, *, rules: bool = False, **over) -> dict:
    """同一下的 peak meta：預設不帶 rules（peak 用不到）。"""
    out = {**m, "phase": "peak", **over}
    if not rules:
        out.pop("rules", None)
    return out


def final_of(m: dict, **over) -> dict:
    return {**m, "phase": "final", **over}


def meta_only(m: dict) -> list:
    """只有 meta 一個 part 的 multipart（final 不帶圖）。"""
    return [("meta", (None, json.dumps(m)))]


def post_final(url: str, m: dict, **kw) -> httpx.Response:
    return httpx.post(url + PATH, files=meta_only(m), timeout=15, **kw)


def frame_written(live, m: dict) -> bool:
    return (live.runs / "keyframes" / f"web-{m['set_key']}" / f"rep{m['rep']}_bottom.jpg").exists()


async def wait_for_frame(live, m: dict) -> None:
    """peak 的圖寫好了＝暫存已經登記（同一段同步程式碼）；再送 final 才不會搶在 peak 前面。"""
    deadline = time.monotonic() + 10
    while not frame_written(live, m):
        assert time.monotonic() < deadline, "peak 的關鍵幀一直沒寫"
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


def audit_names(live) -> list[tuple[str, str]]:
    return [(a["name"], a["job_id"]) for a in live.audit()]


# ---- peak → final -------------------------------------------------------------------------


def test_peak_then_final_uses_the_peak_model_result_and_writes_one_audit_row_each(live):
    m = meta()
    sid = f"web-{m['set_key']}"
    with live.serve() as srv:
        peak = post(srv.url, peak_of(m), files("bottom", "mid", "top"))
        after_peak = audit_names(live)
        final = post_final(srv.url, final_of(m))
    assert peak.status_code == 200, peak.text
    assert peak.headers["cache-control"] == "no-store"
    pb = peak.json()
    print("peak =", json.dumps(pb, ensure_ascii=False))
    assert set(pb) == {"set_key", "rep", "phase", "model", "timing"}  # 沒有 checks
    assert (pb["set_key"], pb["rep"], pb["phase"]) == (m["set_key"], 3, "peak")
    assert pb["model"] == {"model": "fake/judge-v0", "judgeable": True, "reason": None,
                           "latency_ms": pb["model"]["latency_ms"]}  # fmt: skip
    assert pb["timing"]["total_ms"] >= pb["timing"]["model_ms"] > 0
    assert contract_errors("LiveRepPeak", pb) == []
    assert after_peak == [("judge_ask_live_rep", sid)]  # peak 只問模型

    assert final.status_code == 200, final.text
    fb = final.json()
    print("final =", json.dumps(fb, ensure_ascii=False)[:600])
    assert set(fb) == RESULT_KEYS
    assert contract_errors("live_rep", fb) == []
    assert fb["model"] == pb["model"]  # 模型摘要就是 peak 那次的
    rows = {c["rule_id"]: c for c in fb["checks"]}
    assert rows["upper_arm_swing"]["model"]["verdict"] == "no"  # peak 的模型結果用上了
    assert rows["upper_arm_swing"]["cross_check"]["status"] == "agree"
    assert rows["eccentric_fast"]["cross_check"]["status"] == "no_model_result"
    assert (fb["status"], fb["n_issues"]) == ("fix", 1)
    for c in fb["checks"]:
        assert c["keyframes"] == ["rep3_bottom", "rep3_mid", "rep3_top"]  # peak 送的圖
    t = fb["timing"]
    assert t["model_ms"] < 200  # peak 早就問完了：final 不用等模型
    assert t["total_ms"] >= t["model_ms"] + t["verifier_ms"]

    # 稽核：peak 一列 judge、final 一列 verifier，job_id 都是 web-<set_key>（log 頁照舊每一下兩列）
    rows = live.audit()
    assert [(a["name"], a["ok"], a["job_id"]) for a in rows] == [
        ("judge_ask_live_rep", True, sid),
        ("verifier_check_rep", True, sid),
    ]
    assert rows[1]["args"]["rep_row"]["rep"] == 3
    assert len(live.judge_calls()) == 1  # 模型只問了一次


def test_peak_rules_may_be_left_out_or_partial(live):
    """peak 的 rules 用不到：不給、空陣列、送目前知道的幾條都收；判定只看 final 的 rules。"""
    with live.serve() as srv:
        got = [
            post(srv.url, peak_of(meta()), files("bottom")),
            post(srv.url, peak_of(meta(rules=[]), rules=True), files("bottom")),
            post(srv.url, peak_of(meta(rules=RULES[:1]), rules=True), files("bottom", "mid")),
        ]
    assert [r.status_code for r in got] == [200, 200, 200], [r.text for r in got]
    assert [a["name"] for a in live.audit()] == ["judge_ask_live_rep"] * 3


@needs_zod
def test_peak_and_final_pass_the_zod_contract(live, tmp_path):
    m = meta()
    with live.serve() as srv:
        pb = post(srv.url, peak_of(m), files("bottom")).json()
        fb = post_final(srv.url, final_of(m)).json()
        nb = post_final(srv.url, final_of(meta())).json()
    assert zod_errors("LiveRepPeak", pb, tmp_path / "zod") == []
    assert zod_errors("LiveRepResult", fb, tmp_path / "zod") == []
    assert zod_errors("LiveRepResult", nb, tmp_path / "zod") == []


# ---- final 時 peak 還在跑 ------------------------------------------------------------------


def _peak_and_final(live, url: str, m: dict):
    """peak 先送（不等它回），它的圖寫好就送 final；回 (peak, final, final 花了幾秒)。"""

    async def go():
        async with httpx.AsyncClient(timeout=15) as c:

            async def peak():
                return await c.post(url + PATH, data={"meta": json.dumps(peak_of(m))},
                                    files=files("bottom"))  # fmt: skip

            async def final():
                await wait_for_frame(live, m)
                t0 = time.perf_counter()
                r = await c.post(url + PATH, files=meta_only(final_of(m)))
                return r, time.perf_counter() - t0

            p, (f, secs) = await asyncio.gather(peak(), final())
            return p, f, secs

    return asyncio.run(go())


def test_final_waits_for_a_peak_that_is_still_running(live):
    live.script({"delay_s": 1.2})
    m = meta()
    with live.serve() as srv:
        peak, final, secs = _peak_and_final(live, srv.url, m)
    assert peak.status_code == 200 and final.status_code == 200, (peak.text, final.text)
    fb = final.json()
    print(f"final 等了 {secs:.2f} s；timing =", fb["timing"])
    assert secs >= 0.6  # 等到 peak 問完
    assert fb["model"] == peak.json()["model"] and fb["model"]["judgeable"] is True
    assert fb["timing"]["model_ms"] >= 600  # final 的 model_ms＝這次請求等 peak 的時間
    rows = {c["rule_id"]: c for c in fb["checks"]}
    assert rows["upper_arm_swing"]["cross_check"]["status"] == "agree"
    assert [a["name"] for a in live.audit()] == ["judge_ask_live_rep", "verifier_check_rep"]


def test_final_stops_waiting_after_the_live_timeout_and_goes_rules_only(live):
    """peak 卡住比 GC_LIVE_JUDGE_TIMEOUT_S 還久（例：第一次建主 server 很慢）：final 最多等這麼久，
    之後當成沒有模型結果。這裡只把 peak 那段拖慢（前面多睡 2 秒，之後照常經 MCP 問假模型），
    final 怎麼等、等多久完全是真的。"""
    live.monkeypatch.setenv("GC_LIVE_JUDGE_TIMEOUT_S", "0.5")
    real = live_reps._judge_once

    async def slow(*a, **kw):
        await asyncio.sleep(2.0)
        return await real(*a, **kw)

    live.monkeypatch.setattr(live_reps, "_judge_once", slow)
    m = meta()
    with live.serve() as srv:
        peak, final, secs = _peak_and_final(live, srv.url, m)
    assert final.status_code == 200, final.text
    fb = final.json()
    print(f"final 等了 {secs:.2f} s；model =", fb["model"])
    assert 0.45 <= secs < 1.5
    assert fb["model"] == {"model": None, "judgeable": False, "reason": "timeout",
                           "latency_ms": None}  # fmt: skip
    assert {c["cross_check"]["status"] for c in fb["checks"]} == {"no_model_result"}
    assert 450 <= fb["timing"]["model_ms"] < 1500
    assert contract_errors("live_rep", fb) == []
    # peak 自己照樣問完回 200；稽核：final 的 verifier 先寫，peak 的 judge 後寫
    assert peak.status_code == 200 and peak.json()["model"]["judgeable"] is True, peak.text
    assert [a["name"] for a in live.audit()] == ["verifier_check_rep", "judge_ask_live_rep"]


def test_peak_keeps_going_when_its_connection_is_dropped(live):
    """瀏覽器放棄 peak 的連線（逾時、換頁）：模型已經在問，照樣問完、暫存，final 拿得到；同時名額問完才放。"""
    live.monkeypatch.setenv("GC_LIVE_JUDGE_CONCURRENCY", "1")
    live.script({"delay_s": 1.0})
    m = meta()
    with live.serve() as srv:
        with pytest.raises(httpx.ReadTimeout):
            httpx.post(srv.url + PATH, data={"meta": json.dumps(peak_of(m))},
                       files=files("bottom"), timeout=0.4)  # fmt: skip
        busy = post(srv.url, peak_of(meta()), files("bottom"))  # 模型還在問：名額還佔著
        final = post_final(srv.url, final_of(m))  # 等 peak 問完
        after = post(srv.url, peak_of(meta()), files("bottom"))  # 問完就放
    assert_error(busy, 503, "busy")
    assert final.status_code == 200, final.text
    assert final.json()["model"]["judgeable"] is True
    assert after.status_code == 200, after.text


# ---- 沒有 peak ----------------------------------------------------------------------------


def test_final_without_a_peak_is_rules_only(live):
    m = meta()
    with live.serve() as srv:
        r = post_final(srv.url, final_of(m))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == RESULT_KEYS
    assert body["model"] == NO_PEAK
    assert {c["cross_check"]["status"] for c in body["checks"]} == {"no_model_result"}
    assert all(c["model"] is None and c["keyframes"] == [] for c in body["checks"])
    assert (body["status"], body["n_issues"]) == ("fix", 1)  # 照規則：eccentric_fast 有旗標
    assert body["timing"]["model_ms"] == 0
    assert contract_errors("live_rep", body) == []
    assert audit_names(live) == [("verifier_check_rep", f"web-{m['set_key']}")]
    assert live.judge_calls() == [] and not (live.runs / "keyframes").exists()


def test_failed_peak_means_no_model_result_with_the_reason(live):
    live.script({"error": "upstream exploded"})
    m = meta()
    with live.serve() as srv:
        peak = post(srv.url, peak_of(m), files("bottom"))
        final = post_final(srv.url, final_of(m))
    assert peak.status_code == 200, peak.text
    assert peak.json()["model"]["reason"] == "provider_error"
    fb = final.json()
    assert fb["model"]["reason"] == "provider_error"
    assert {c["cross_check"]["status"] for c in fb["checks"]} == {"no_model_result"}


# ---- 暫存：過期、數量上限、不拿錯 ------------------------------------------------------------


def test_peak_result_expires(live):
    live.monkeypatch.setattr(live_reps, "PEAK_TTL_S", 0.3)
    m = meta()
    with live.serve() as srv:
        assert post(srv.url, peak_of(m), files("bottom")).status_code == 200
        time.sleep(0.5)
        final = post_final(srv.url, final_of(m))
    assert final.status_code == 200, final.text
    assert final.json()["model"] == NO_PEAK


def test_peak_cache_drops_the_oldest_when_full(live):
    live.monkeypatch.setattr(live_reps, "PEAK_MAX", 2)
    m = meta()
    with live.serve() as srv:
        for rep in (1, 2, 3):
            assert post(srv.url, peak_of(m, rep=rep), files("bottom")).status_code == 200
        finals = {rep: post_final(srv.url, final_of(m, rep=rep)).json() for rep in (1, 2, 3)}
    assert finals[1]["model"] == NO_PEAK  # 最舊的被擠掉
    assert finals[2]["model"]["judgeable"] is True
    assert finals[3]["model"]["judgeable"] is True
    assert finals[3]["checks"][0]["keyframes"] == ["rep3_bottom"]


def test_peak_is_matched_by_set_key_rep_and_exercise(live):
    m = meta()
    lateral = [{"rule_id": "shrug", "value": None, "flagged": False}]
    with live.serve() as srv:
        assert post(srv.url, peak_of(m), files("bottom")).status_code == 200
        other_set = post_final(srv.url, final_of(meta(rep=3)))
        other_rep = post_final(srv.url, final_of(m, rep=4))
        other_ex = post_final(srv.url, final_of(m, exercise="lateral_raise", rules=lateral))
        same = post_final(srv.url, final_of(m))
    for r in (other_set, other_rep, other_ex):
        assert r.status_code == 200, r.text
        assert r.json()["model"] == NO_PEAK
    assert same.json()["model"]["judgeable"] is True
    assert same.json()["checks"][0]["keyframes"] == ["rep3_bottom"]


def test_a_second_peak_for_the_same_rep_replaces_the_first(live):
    m = meta()
    with live.serve() as srv:
        post(srv.url, peak_of(m), files("bottom"))
        post(srv.url, peak_of(m), files("bottom", "mid"))  # 重送：後到的算
        final = post_final(srv.url, final_of(m))
    assert final.json()["checks"][0]["keyframes"] == ["rep3_bottom", "rep3_mid"]


def test_final_can_be_sent_again_and_still_gets_the_model_result(live):
    """final 的回應掉了、重送：暫存不因 final 用過就刪（到期才清），兩次結果一樣。"""
    m = meta()
    with live.serve() as srv:
        post(srv.url, peak_of(m), files("bottom"))
        first = post_final(srv.url, final_of(m)).json()
        again = post_final(srv.url, final_of(m)).json()
    assert first["model"]["judgeable"] is True
    assert (again["model"], again["checks"]) == (first["model"], first["checks"])


# ---- 上限 ---------------------------------------------------------------------------------


def test_peak_counts_toward_the_set_cap_but_final_does_not(live):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_MAX_REPS", "1")
    m = meta()
    with live.serve() as srv:
        peak = post(srv.url, peak_of(m), files("bottom"))
        final = post_final(srv.url, final_of(m))  # 不算進每組：不會被擋
        final_again = post_final(srv.url, final_of(m))
        peak2 = post(srv.url, peak_of(m, rep=4), files("bottom"))
        whole = post(srv.url, meta(set_key=m["set_key"], rep=5))  # 不給 phase 也算同一個每組
    assert (peak.status_code, final.status_code, final_again.status_code) == (200, 200, 200)
    assert_error(peak2, 429, "set_cap")
    assert_error(whole, 429, "set_cap")


def test_peak_shares_the_per_minute_window_with_whole_reps_and_final_has_its_own(live):
    live.monkeypatch.setenv("GC_RATE_LIVE_REPS_PER_MIN", "2")
    m = meta()
    with live.serve() as srv:
        whole = post(srv.url, meta())  # 不給 phase：算進模型的窗
        peak = post(srv.url, peak_of(m), files("bottom"))
        peak_over = post(srv.url, peak_of(meta()), files("bottom"))
        finals = [post_final(srv.url, final_of(m)) for _ in range(3)]  # final 自己一個窗，同樣 2 次
    assert (whole.status_code, peak.status_code) == (200, 200)
    assert_error(peak_over, 429, "rate_limited", "limit is 2 per minute")
    assert [r.status_code for r in finals[:2]] == [200, 200]
    assert_error(finals[2], 429, "rate_limited", "final")
    assert 1 <= int(finals[2].headers["retry-after"]) <= 60
    # 被擋的請求沒經 MCP：whole 兩列＋peak 一列＋final 兩列
    assert len(live.audit()) == 5


def test_peak_takes_a_concurrency_slot_and_final_does_not(live):
    live.monkeypatch.setenv("GC_LIVE_JUDGE_CONCURRENCY", "1")
    live.script({"delay_s": 1.0})
    m = meta()

    async def go(url: str):
        async with httpx.AsyncClient(timeout=15) as c:

            async def slow_peak():
                return await c.post(url + PATH, data={"meta": json.dumps(peak_of(m))},
                                    files=files("bottom"))  # fmt: skip

            async def other_peak():
                await wait_for_frame(live, m)
                return await c.post(url + PATH, data={"meta": json.dumps(peak_of(meta()))},
                                    files=files("bottom"))  # fmt: skip

            async def other_final():  # 另一組沒有 peak 的 final：同時名額滿了也照樣回
                await wait_for_frame(live, m)
                t0 = time.perf_counter()
                r = await c.post(url + PATH, files=meta_only(final_of(meta())))
                return r, time.perf_counter() - t0

            return await asyncio.gather(slow_peak(), other_peak(), other_final())

    with live.serve() as srv:
        slow, busy, (final, secs) = asyncio.run(go(srv.url))
    assert slow.status_code == 200, slow.text
    assert_error(busy, 503, "busy")
    assert final.status_code == 200 and final.json()["model"] == NO_PEAK, final.text
    assert secs < 0.5  # 沒有 peak 要等，也不佔同時名額


# ---- 壞請求 -------------------------------------------------------------------------------


def _bad():
    m = meta()
    return {
        "unknown_phase": (
            peak_of(m, phase="middle"),
            files("bottom"),
            "phase must be peak or final",
        ),
        "phase_null": (peak_of(m, phase=None), files("bottom"), "phase must be peak or final"),
        "peak_no_bottom": (peak_of(m), files("mid"), "missing part bottom"),
        "peak_no_images": (peak_of(m), [], "missing part bottom"),
        "final_with_images": (final_of(m), files("bottom"), "phase final takes no images"),
        "final_with_mid": (final_of(m), files("mid"), "phase final takes no images"),
        "final_no_rules": (peak_of(m, phase="final"), [], "meta is missing ['rules']"),
        "final_empty_rules": (final_of(m, rules=[]), [], "rules must be a list of 1 to 16"),
        "peak_bad_rule": (  # peak 的 rules 用不到，但送了就照樣驗
            peak_of(
                meta(rules=[{"rule_id": "knee_cave", "value": 1, "flagged": False}]), rules=True
            ),
            files("bottom"),
            "rule_id must be one of",
        ),
        "whole_no_rules": (
            {k: v for k, v in m.items() if k != "rules"},
            files("bottom"),
            "missing",
        ),
    }


@pytest.mark.parametrize("case", list(_bad()))
def test_bad_phase_requests_are_400(live, case):
    m, parts, needle = _bad()[case]
    with live.serve() as srv:
        if parts:
            r = post(srv.url, m, parts)
        else:
            r = post_final(srv.url, m)
    assert_error(r, 400, "bad_request", needle)
    assert live.audit() == [] and not (live.runs / "keyframes").exists()
