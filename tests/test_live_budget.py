"""scripts/live_budget.py（X7c）：從事件算即時模式各段延遲。

事件照 C1f 的形狀造（hello、pong、rep_counted／cue 帶 timing、set_end、report_ready）；
後端的時鐘故意和手機差 THETA 秒，回程要靠 ping/pong 對時才算得對。
最後一個測試起一個假的 C1f WebSocket 後端，讓程式當手機整輪跑一次。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import sys
import threading
import time

import cv2
import numpy as np
import pytest

from groundedcoach.config import REPO_ROOT

SCRIPT = REPO_ROOT / "scripts" / "live_budget.py"
_spec = importlib.util.spec_from_file_location("live_budget", SCRIPT)
lb = importlib.util.module_from_spec(_spec)
sys.modules["live_budget"] = lb
_spec.loader.exec_module(lb)

THETA = 100.0  # 後端的 t ≈ 手機時間 + THETA


def _approx(x: float, want: float, tol: float = 0.5) -> bool:
    return abs(x - want) <= tol


def make_run(
    *,
    n_reps: int = 6,
    pings: bool = True,
    timing: bool = True,
    pose_start: bool = False,
    down_ms: float = 30.0,
) -> dict:
    """每一下 2.6 秒；等待＋姿勢 80 ms、送出 2 ms、回程 down_ms；第 5 下觸發提示（reps 4、5）。"""
    ev: list[dict] = [{"type": "hello", "seq": 1, "t": 0.4, "t_client_recv": 0.4 - THETA + 0.01}]
    if pings:
        # 一次對稱的（來回 10 ms）、一次不對稱又慢的（來回 300 ms）：要挑來回最短的那次
        for c0, up, dn in ((1.0, 0.005, 0.005), (2.0, 0.250, 0.050)):
            ev.append(
                {
                    "type": "pong",
                    "seq": len(ev) + 1,
                    "t": c0 + up + THETA,
                    "t_client": round(c0 * 1000),
                    "t_client_recv": c0 + up + dn,
                }
            )
    t_recv4 = None
    for k in range(1, n_reps + 1):
        tr = 3.0 + 2.6 * k
        tm = {"t_recv": tr, "t_pose_done": tr + 0.080, "t_emit": tr + 0.082}
        if pose_start:
            tm["t_pose_start"] = tr + 0.020
        ev.append(
            {
                "type": "rep_counted",
                "seq": len(ev) + 1,
                "t": tm["t_emit"],
                "set": 1,
                "count": k,
                "timing": tm if timing else None,
                "t_client_recv": tm["t_emit"] - THETA + down_ms / 1000,
            }
        )
        if k == 4:
            t_recv4 = tr
        if k == 5:
            ct = {"t_recv": tr, "t_pose_done": tr + 0.080, "t_emit": tr + 0.090}
            ev.append(
                {
                    "type": "cue",
                    "seq": len(ev) + 1,
                    "t": ct["t_emit"],
                    "set": 1,
                    "reps": [4, 5],
                    "rep": 5,
                    "n_in_set": 1,
                    "rule_id": "trunk_swing",
                    "timing": ct if timing else None,
                    "t_client_recv": ct["t_emit"] - THETA + 0.040,
                }
            )
    assert t_recv4 is not None or n_reps < 4
    end_at = 3.0 + 2.6 * n_reps + 4
    ev.append(
        {
            "type": "set_end",
            "seq": len(ev) + 1,
            "t": end_at,
            "set": 1,
            "session_id": "s1",
            "reason": "end_set",
            "t_client_recv": end_at - THETA + 0.03,
        }
    )
    ev.append(
        {
            "type": "report_ready",
            "seq": len(ev) + 1,
            "t": end_at + 45,
            "set": 1,
            "session_id": "s1",
            "job_id": "j1",
            "t_client_recv": end_at - THETA + 0.03 + 45.0,
        }
    )
    steps = [
        {"phase": "end", "step_id": "judge", "step_name": "Form Judge", "ms": 1200},
        {"phase": "end", "step_id": "coach", "step_name": "Coach", "ms": 30000},
        {"phase": "end", "step_id": "verify", "step_name": "Verifier", "ms": 900},
        {"phase": "start", "step_id": "verify", "step_name": "Verifier", "ms": None},
    ]
    return {"format": lb.FORMAT, "events": ev, "report_steps": steps}


def rows(budget) -> dict:
    return {r.label: r for r in budget.loop + budget.report}


def test_clock_offset_picks_shortest_round_trip():
    pings = lb.pings_from_events(make_run()["events"])
    theta, eps = lb.clock_offset(pings)
    assert _approx(theta, THETA, 1e-9) and _approx(eps, 0.005, 1e-9)
    assert lb.clock_offset([]) is None
    assert lb.clock_offset([{"t_client_send": 2.0, "t_client_recv": 1.0, "t_server": 5}]) is None


def test_segments_from_c1f_shaped_events():
    run = {**make_run(), "uplink_ms": [20.0] * 9 + [60.0]}
    b = lb.analyze(run)
    r = rows(b)
    p50 = {k: v.stats()[0] for k, v in r.items() if v.stats() is not None}
    assert b.gaps == [] and b.n_reps == 6
    assert _approx(p50["wait + pose & count"], 80)
    assert _approx(p50["cue decision"], 10)
    assert _approx(p50["downlink (Pi → phone, estimated)"], 30)
    assert _approx(p50["downlink of cues (estimated)"], 40)
    assert _approx(p50["rep done → count on phone, without uplink"], 82 + 30)
    assert _approx(p50["**rep done → count on phone**"], 82 + 30 + 20)
    assert _approx(p50["2nd faulty rep → cue on phone, without uplink"], 90 + 40)
    # 「等第二下」是規則（一下 2.6 秒），另列，不算進系統延遲
    assert _approx(p50["rule: wait for the 2nd faulty rep (not system delay)"], 2600)
    assert _approx(p50["set end → report ready (phone clock)"], 45000)
    assert p50["report step: Coach"] == 30000 and p50["report step: Verifier"] == 900
    # D14a 沒有 t_pose_start：等待與姿勢分不開，寫 TBD 加原因
    assert "t_pose_start" in r["wait in queue"].tbd and "t_pose_start" in r["pose & count"].tbd
    assert any("±5.0 ms" in n for n in b.notes)


def test_c1f_example_timeline():
    """合約 C1f 的範例時間軸（contracts/fixtures/live_event/bicep_curl_10reps.json）直接吃得下。

    範例是後端送出的樣子，沒有手機收到的時間：後端同一個時鐘的段有數字，回程寫 TBD。
    """
    path = REPO_ROOT / "contracts" / "fixtures" / "live_event" / "bicep_curl_10reps.json"
    b = lb.analyze(lb.load_run(path))
    r = rows(b)
    assert b.gaps == [] and b.n_reps == 10
    assert _approx(r["wait + pose & count"].stats()[0], 80)
    assert _approx(r["cue decision"].stats()[0], 40)
    # 提示 reps [4,5]：第 5 下的 t_recv 14.13 − 第 4 下的 11.48
    assert _approx(r["rule: wait for the 2nd faulty rep (not system delay)"].stats()[0], 2650)
    assert "ping/pong" in r["downlink (Pi → phone, estimated)"].tbd


def test_report_stages_from_c1_report_trace():
    report = {"trace": {"job_id": "j", "total_ms": 3, "stages": [
        {"id": "judge", "name": {"en": "Form Judge", "zh": "判斷"}, "state": "done", "ms": 3},
        {"id": "verify", "name": {"en": "Verify", "zh": "查核"}, "state": "skipped", "ms": None},
    ]}}  # fmt: skip
    steps = lb.report_stages(report)
    assert [(s["step_name"], s["ms"]) for s in steps] == [("Form Judge", 3)]
    assert lb.report_stages({}) == [] and lb.report_stages({"trace": {"stages": "x"}}) == []


def test_pose_start_splits_wait_and_pose():
    r = rows(lb.analyze(make_run(pose_start=True)))
    assert _approx(r["wait in queue"].stats()[0], 20)
    assert _approx(r["pose & count"].stats()[0], 60)


def test_without_pings_or_uplink_the_estimates_are_tbd():
    b = lb.analyze(make_run(pings=False))
    r = rows(b)
    assert "ping/pong" in r["downlink (Pi → phone, estimated)"].tbd
    assert r["**rep done → count on phone**"].stats() is None
    assert r["uplink (phone → Pi, X6a timecode)"].tbd.startswith("no X6a")
    # 後端同一台時鐘相減的段照樣有
    assert _approx(r["wait + pose & count"].stats()[0], 80)
    text = lb.render([("loop", b)])
    assert "TBD (no ping/pong samples for the clock offset)" in text
    assert "| wait + pose & count | 80 / 80 (n=6) |" in text


def _write(tmp_path, name: str, run) -> str:
    p = tmp_path / name
    p.write_text(json.dumps(run), encoding="utf-8")
    return str(p)


def test_cli_missing_timing_exits_3(tmp_path, capsys):
    f = _write(tmp_path, "no_timing.json", make_run(timing=False))
    assert lb.main(["--from-events", f]) == 3
    err = capsys.readouterr().err
    assert "GC_LIVE_TIMING=1" in err


def test_two_sets_pair_each_report_with_its_own_set_end():
    """兩組：每則 report_ready 配同一個 session_id、收到順序在前的 set_end，不配到後一組。"""
    ev = [
        {"type": "set_end", "session_id": "s1", "t_client_recv": 10.0},
        {"type": "set_end", "session_id": "s2", "t_client_recv": 50.0},
        {"type": "report_ready", "session_id": "s1", "t_client_recv": 40.0},
        {"type": "report_ready", "session_id": "s2", "t_client_recv": 70.0},
        {"type": "report_ready", "session_id": None, "t_client_recv": 99.0},
    ]
    total = lb._report_rows(ev, [])[0]
    assert total.values == [30000.0, 20000.0]


def test_rule_wait_needs_the_same_set():
    rep = {"type": "rep_counted", "count": 4, "timing": {"t_recv": 1.0}}
    cue = {"type": "cue", "reps": [4, 5], "timing": {"t_recv": 3.0}}
    assert lb._rule_wait([rep], [cue]) == []  # 沒有 set：不跨組亂配
    assert lb._rule_wait([{**rep, "set": 1}], [{**cue, "set": 1}]) == [2000.0]


def test_mixed_clocks_are_a_gap_not_a_number(tmp_path, capsys):
    """傳輸用 time.monotonic() 蓋 t_recv、引擎用 time.time()：差好幾億秒，要擋下來，不能印成延遲。"""
    run = make_run()
    for e in run["events"]:
        if e.get("timing"):
            e["timing"]["t_recv"] -= 1.7e9
    b = lb.analyze(run)
    assert b.n_reps == 0 and len(b.gaps) == 7 and "clocks differ" in b.gaps[0]
    assert lb.main(["--from-events", _write(tmp_path, "mixed.json", run)]) == 3
    assert "one clock" in capsys.readouterr().err


def test_cli_before_after_columns_and_bare_list(tmp_path, capsys):
    before = _write(tmp_path, "before.json", make_run())
    after = _write(tmp_path, "after.json", make_run(down_ms=10.0)["events"])  # 只有事件陣列
    up = _write(tmp_path, "up.json", {"uplink_ms": [15, 25]})
    assert lb.main(["--from-events", before, after, "--uplink", up]) == 0
    out = capsys.readouterr().out
    assert "| segment (ms, p50 / p95) | before | after |" in out
    line = next(x for x in out.splitlines() if x.startswith("| downlink (Pi → phone"))
    assert "30 / 30 (n=6)" in line and "10 / 10 (n=6)" in line


def test_cli_bad_input_exits_2(tmp_path, capsys):
    assert lb.main(["--from-events", _write(tmp_path, "bad.json", {"x": 1})]) == 2
    assert lb.main(["--from-events", str(tmp_path / "missing.json")]) == 2
    up = _write(tmp_path, "up.json", {"uplink_ms": ["fast"]})
    assert lb.main(["--from-events", _write(tmp_path, "ok.json", make_run()), "--uplink", up]) == 2


# ---------------------------------------------------------------- 程式當手機（假後端）


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _fake_backend(seen: dict):
    """照 C1f 的 WebSocket 路徑：建場次、hello、ping→pong、每 5 幀一下、end_set→set_end→report_ready，
    報告用 GET /api/sessions/{session_id}/report 拿。手機送來的、後端送出的，都用合約的 schema 驗。"""
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route, WebSocketRoute

    from groundedcoach.contracts import validate

    t0 = time.time()
    seen["contract_errors"] = []

    def check(schema: str, obj) -> None:
        seen["contract_errors"] += [
            f"{schema} {obj.get('type', '')}: {e}" for e in validate(schema, obj)
        ]

    def srv() -> float:  # 後端的時鐘：從建場次起算的秒數，和手機的 time.time() 差 THETA
        return time.time() - t0 + THETA

    async def create(request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = await request.json()
        check("live_session_create", seen["body"])
        return JSONResponse({"live_id": "a" * 32, "state": "waiting"}, status_code=201)

    async def delete(request):
        seen["deleted"] = request.path_params["live_id"]
        return JSONResponse({"live_id": request.path_params["live_id"], "state": "closed"})

    async def report(request):
        seen["report_auth"] = request.headers.get("authorization")
        stage = {"id": "coach", "name": {"en": "Write report", "zh": "寫報告"}, "state": "done"}
        trace = {"job_id": "job-1", "total_ms": 7, "stages": [{**stage, "ms": 7}]}
        return JSONResponse({"session_id": request.path_params["session_id"], "trace": trace})

    async def ws(sock):
        await sock.accept()
        seq = 0

        async def send(ev: dict) -> None:
            nonlocal seq
            seq += 1
            ev = {**ev, "seq": seq, "t": srv()}
            check("live_event", ev)
            await sock.send_text(json.dumps(ev))

        hello = {"type": "hello", "live_id": sock.query_params["live_id"], "exercise": "bicep_curl"}
        hello |= {
            "transport": "ws",
            "resumed": False,
            "set": 1,
            "count": 0,
            "schema_version": "1.0",
        }
        await send(hello)
        frames = reps = 0
        while True:
            msg = await sock.receive()
            if msg["type"] == "websocket.disconnect":
                return
            if msg.get("bytes") is not None:
                assert msg["bytes"][:2] == b"\xff\xd8"
                frames += 1
                t_recv = srv()
                if frames % 5 == 0:
                    reps += 1
                    await asyncio.sleep(0.01)  # 假裝跑姿勢
                    tm = {"t_recv": t_recv, "t_pose_done": srv(), "t_emit": srv()}
                    await send({"type": "rep_counted", "set": 1, "count": reps, "timing": tm})
                continue
            ctl = json.loads(msg["text"])
            check("live_control", ctl)
            if ctl["type"] == "ping":
                await send({"type": "pong", "t_client": ctl["t_client"]})
            elif ctl["type"] == "end_set":
                seen["frames"] = frames
                end = {"type": "set_end", "set": 1, "count": reps, "session_id": "s1"}
                await send({**end, "reason": "end_set", "cues_suppressed": []})
                await asyncio.sleep(0.05)
                await send({"type": "report_ready", "set": 1, "session_id": "s1"})

    return Starlette(
        routes=[
            Route("/api/live/sessions", create, methods=["POST"]),
            Route("/api/live/sessions/{live_id}", delete, methods=["DELETE"]),
            Route("/api/sessions/{session_id}/report", report),
            WebSocketRoute("/api/live/ws", ws),
        ]
    )


@pytest.fixture
def fake_server():
    import uvicorn

    seen: dict = {}
    port = _free_port()
    cfg = uvicorn.Config(_fake_backend(seen), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    assert server.started, "fake backend did not start"
    yield f"http://127.0.0.1:{port}", seen
    server.should_exit = True
    th.join(timeout=10)


@pytest.fixture
def tiny_clip(tmp_path):
    """1 秒、30 fps 的合成片（MJPG），當鏡頭；不進 repo。"""
    path = tmp_path / "clip.avi"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 30.0, (320, 240))
    assert w.isOpened()
    for i in range(30):
        img = np.full((240, 320, 3), (i * 8) % 255, np.uint8)
        w.write(img)
    w.release()
    return path


def test_program_as_phone_ws_loop(fake_server, tiny_clip, tmp_path, monkeypatch, capsys):
    url, seen = fake_server
    monkeypatch.setenv("GC_DEMO_CODE", "test-demo-code")
    out = tmp_path / "raw.json"
    args = ["--url", url, "--transport", "ws", "--video", str(tiny_clip), "--fps", "15"]
    args += ["--out", str(out), "--alias", "tiny", "--ping-every", "0.2", "--report-timeout", "5"]
    assert lb.main(args) == 0, capsys.readouterr().err
    printed = capsys.readouterr().out
    assert seen["auth"] == "Bearer test-demo-code"
    assert seen["body"] == {"exercise": "bicep_curl", "user_id": "x7c_bench"}
    assert seen["deleted"] == "a" * 32
    assert 13 <= seen["frames"] <= 16  # 1 秒的片、每秒 15 幀
    raw = json.loads(out.read_text())
    assert raw["format"] == lb.FORMAT and raw["meta"]["frames_sent"] == seen["frames"]
    assert raw["meta"]["video_alias"] == "tiny" and len(raw["meta"]["video_sha256"]) == 64
    assert "test-demo-code" not in out.read_text() and "test-demo-code" not in printed
    assert str(tiny_clip) not in out.read_text()  # 只記代稱與雜湊，不記路徑
    assert all(isinstance(e["t_client_recv"], float) for e in raw["events"])
    assert seen["contract_errors"] == []  # 手機送的、假後端送的都合 C1f
    assert seen["report_auth"] == "Bearer test-demo-code"
    step = {"phase": "end", "step_id": "coach", "step_name": "Write report", "state": "done"}
    assert raw["report_steps"] == [{**step, "ms": 7, "job_id": "job-1"}]
    r = rows(lb.analyze(raw))
    # 同一台機器：真正的回程只有幾毫秒；對時誤差在 ±（最短來回 ÷ 2）內
    down = r["downlink (Pi → phone, estimated)"].stats()
    assert down is not None and -50 < down[0] < 200
    assert 5 <= r["wait + pose & count"].stats()[0] < 500
    assert r["set end → report ready (phone clock)"].stats()[0] >= 40
    assert "| report step: Write report | 7 / 7 (n=1) |" in printed
