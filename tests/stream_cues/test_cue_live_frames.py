"""D14b 驗收 3（引擎替身版）：一段身體晃動的彎舉影格，一幀一幀經過計次狀態機與每下資料，收到 1–3 則提示，
每則都在連續第二下結束後 GC_LIVE_CUE_MAX_LAG_SEC 秒內送出。

影格是合成的每幀特徵（每秒 15 幀、真實時間間隔），走期中的 RepCounter 與 build_rep_row，
旗標由規則檔算，不是寫死的。D14a（ROY-627）合併後改送進真引擎，並補真影片（fixed_clip、ccby_curl_1）。
"""

from __future__ import annotations

import math

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.standards.loader import load_standards
from groundedcoach.stream.engine.cue_policy import CuePolicy, CueSettings
from groundedcoach.vision._synth import curl_sequence
from tests.stream_cues.stub_engine import StubEngine

FPS, REPS, REP_SEC, LEAD = 15.0, 6, 2.5, 1.0
JOINTS = ("shoulder", "elbow", "wrist", "hip")


def curl_frames(*, sway_from_rep: int | None) -> list[tuple[float, dict]]:
    """右手彎舉 6 下；sway_from_rep 起每一下身體前後擺 ±8 度（擺幅 16 度＞門檻 10 度）。"""
    frames = []
    for t, elbow in curl_sequence(REPS, FPS, 40.0, 165.0, REP_SEC, lead_sec=LEAD):
        k = math.floor((t - LEAD) / REP_SEC) + 1  # 第幾下（前後停在頂端時 <1 或 >REPS）
        tilt = 5.0
        if sway_from_rep is not None and sway_from_rep <= k <= REPS:
            tilt += 8.0 * math.sin(2 * math.pi * (t - LEAD) / REP_SEC)
        f = {
            "elbow_angle_right": elbow,
            "elbow_angle_left": None,
            "upper_arm_angle_right": 15.0,
            "upper_arm_angle_left": None,
            "shoulder_mid_x_norm": 0.5,
            "shoulder_mid_y_norm": 0.3,
            "elbow_hip_dx_norm_right": 0.1,
            "elbow_hip_dx_norm_left": None,
            "trunk_tilt": tilt,
            "torso_len": 200.0,
            "conf_mean": 0.9,
            "side_conf_right": 0.9,
            "side_conf_left": 0.9,
        }
        f.update({f"conf_{s}_{j}": 0.9 for s in ("left", "right") for j in JOINTS})
        frames.append((t, f))
    return frames


def run(frames, settings: CueSettings) -> StubEngine:
    doc = load_standards("bicep_curl", EXERCISES_DIR).rules_doc()
    policy = CuePolicy("bicep_curl", doc, settings=settings)
    return StubEngine(policy).run_frames(frames, exercise="bicep_curl", view="side", view_conf=0.9)


def test_body_sway_curl_gets_one_to_three_timely_cues():
    s = CueSettings()
    eng = run(curl_frames(sway_from_rep=3), s)
    reps = {e["rep"]: e for e in eng.events if e["type"] == "rep_counted"}
    assert len(reps) == REPS
    cues = eng.cues()
    assert 1 <= len(cues) <= 3
    assert [c["rule_id"] for c in cues] == ["trunk_swing"]
    cue = cues[0]
    assert cue["rep"] == 4 and cue["reps"] == [3, 4]  # 連續第二下才報
    assert (cue["feature"], cue["op"], cue["threshold"], cue["unit"]) == (
        "trunk_swing_deg",
        ">",
        10,
        "deg",
    )
    assert cue["value"] > 10
    t_end = reps[cue["rep"]]["t_end"]
    assert 0 <= cue["t_emit"] - t_end <= s.max_lag_sec
    sup = {(x["rule_id"], x["reason"]) for x in eng.suppressed()}
    assert ("trunk_swing", "duplicate") in sup


def test_steady_curl_gets_no_cue():
    eng = run(curl_frames(sway_from_rep=None), CueSettings())
    assert len([e for e in eng.events if e["type"] == "rep_counted"]) == REPS
    assert eng.cues() == []
    assert all(x["rule_id"] != "trunk_swing" for x in eng.suppressed())
