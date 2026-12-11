"""D14b 驗收 3（引擎替身版）：一段身體晃動的彎舉影格，一幀一幀經過逐幀核心（ROY-684 的
FrameProcessor：姿勢 → 特徵 → 計次 → 視角 → 每下資料），收到 1–3 則提示，
每則都在連續第二下結束後 GC_LIVE_CUE_MAX_LAG_SEC 秒內送出。

姿勢是合成的（期中假姿勢的彎舉站姿，每秒 15 幀、真實時間間隔），從第 3 下起每一下上半身繞髖部
往後仰再回來（甩啞鈴的樣子）；
旗標由規則檔算，不是寫死的。D14a（ROY-627）合併後改送進真引擎，並補真影片（fixed_clip、ccby_curl_1）。
"""

from __future__ import annotations

import math

import numpy as np

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.schema import KP, FramePose
from groundedcoach.standards.loader import load_standards
from groundedcoach.stream.engine.cue_policy import CuePolicy, CueSettings
from groundedcoach.vision._synth import curl_sequence
from groundedcoach.vision.fake_pose import curl_keypoints
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS
from tests.stream_cues.stub_engine import StubEngine

FPS, REPS, REP_SEC, LEAD = 15.0, 6, 2.5, 1.0
SWAY_DEG = 16.0  # 每一下上半身從直立仰到 16 度再回來：軀幹擺幅約 16 度＞門檻 10 度
UPPER = ("nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder",
         "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist")  # fmt: skip
SEQ = curl_sequence(REPS, FPS, 40.0, 165.0, REP_SEC, lead_sec=LEAD)
TIMES = [t for t, _ in SEQ]


class SwayCurlBackend:
    """測試用姿勢後端：第 i 幀回彎舉站姿；sway_from_rep 起每一下上半身繞髖部中點轉 0→SWAY_DEG→0。

    軀幹角度取的是對垂直的絕對值，前後對稱地擺只會得到一半的擺幅，所以用單向後仰。
    """

    name = "test_sway_curl"
    view_thresholds = DEFAULT_VIEW_THRESHOLDS
    conf_min = 0.3

    def __init__(self, sway_from_rep: int | None, *, symmetric: bool = False) -> None:
        self.sway_from_rep = sway_from_rep
        self.symmetric = symmetric  # True：前後各擺 SWAY_DEG／2（軀幹擺幅只算到一半）

    def _tilt(self, t: float) -> float:
        k = math.floor((t - LEAD) / REP_SEC) + 1  # 第幾下（前後停在頂端時 <1 或 >REPS）
        if self.sway_from_rep is None or not (self.sway_from_rep <= k <= REPS):
            return 0.0
        phase = 2 * math.pi * (t - LEAD) / REP_SEC
        if self.symmetric:
            return SWAY_DEG / 2 * math.sin(phase)
        return SWAY_DEG * (1 - math.cos(phase)) / 2

    def process(self, rgb_frame, frame_idx: int, t_sec: float) -> FramePose:
        kp = curl_keypoints(SEQ[frame_idx][1]).copy()
        hy = (kp[KP["left_hip"], 0] + kp[KP["right_hip"], 0]) / 2
        hx = (kp[KP["left_hip"], 1] + kp[KP["right_hip"], 1]) / 2
        th = math.radians(self._tilt(t_sec))
        for name in UPPER:
            dy, dx = kp[KP[name], 0] - hy, kp[KP[name], 1] - hx
            kp[KP[name], 0] = hy + dy * math.cos(th) + dx * math.sin(th)
            kp[KP[name], 1] = hx - dy * math.sin(th) + dx * math.cos(th)
        return FramePose(frame_idx, t_sec, kp.astype(np.float32), frame_w=192, frame_h=192)

    def meta(self) -> dict:
        return {"pose": self.name, "onnx": None, "threads": 1}

    def close(self) -> None:
        pass


def run(sway_from_rep: int | None, settings: CueSettings, *, symmetric=False) -> StubEngine:
    doc = load_standards("bicep_curl", EXERCISES_DIR).rules_doc()
    policy = CuePolicy("bicep_curl", doc, settings=settings)
    backend = SwayCurlBackend(sway_from_rep, symmetric=symmetric)
    return StubEngine(policy).run_frames(backend, TIMES, exercise="bicep_curl")


def test_body_sway_curl_gets_one_to_three_timely_cues():
    s = CueSettings()
    eng = run(sway_from_rep=3, settings=s)
    reps = {e["rep"]: e for e in eng.events if e["type"] == "rep_counted"}
    assert len(reps) == REPS
    cues = eng.cues()
    assert 1 <= len(cues) <= 3
    assert [c["rule_id"] for c in cues] == ["trunk_swing"]
    cue = cues[0]
    assert cue["rep"] == 4 and cue["reps"] == [3, 4]  # 連續第二下才報
    got = (cue["feature"], cue["op"], cue["threshold"], cue["unit"])
    assert got == ("trunk_swing_deg", ">", 10, "deg")
    assert cue["value"] > 10
    t_end = reps[cue["rep"]]["t_end"]
    assert 0 <= cue["t_emit"] - t_end <= s.max_lag_sec
    sup = {(x["rule_id"], x["reason"]) for x in eng.suppressed()}
    assert ("trunk_swing", "duplicate") in sup


def test_steady_curl_gets_no_cue():
    eng = run(sway_from_rep=None, settings=CueSettings())
    assert len([e for e in eng.events if e["type"] == "rep_counted"]) == REPS
    assert eng.cues() == []
    assert all(x["rule_id"] != "trunk_swing" for x in eng.suppressed())


def test_sway_flagged_only_by_shoulder_shift_is_no_value_until_rule_checks():
    """已知限制：前後對稱地擺，軀幹擺幅約 8 度（沒過 10），是 or 條件 shoulder_shift_norm 觸發；
    期中的每下資料沒有這個值，所以不說（no_value）。D2d（ROY-687）的 rule_checks 帶值後就會報。"""
    eng = run(sway_from_rep=3, settings=CueSettings(), symmetric=True)
    assert eng.cues() == []
    assert ("trunk_swing", "no_value") in {(x["rule_id"], x["reason"]) for x in eng.suppressed()}
