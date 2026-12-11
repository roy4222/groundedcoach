"""ROY-627 的插槽與設定：提示插槽（D14b 用）、timing、設定檔、取標準、報告接不上時的退路。"""

from __future__ import annotations

import asyncio
import sys
import time
import types

import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream import engine as engine_mod
from groundedcoach.stream.engine import (
    CUE_POLICY_MODULE,
    CueContext,
    LiveCountEngine,
    NullCuePolicy,
    create_engine,
    load_cue_policy,
    mcp_set_context,
)
from groundedcoach.stream.engine.finalize import ReportUnavailable, pipeline_report
from groundedcoach.stream.engine.settings import LiveEngineSettings, load_engine_settings
from tests.stream_engine.helpers import make_engine, run_live, saved_sessions
from tests.stream_engine.synth import curl_frames

END_SET = {"type": "end_set"}


def _reps(n: int):
    return curl_frames(n, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=0.3)


# ---------------------------------------------------------------- 提示插槽（D14b）


class _RecordingPolicy:
    instances: list[_RecordingPolicy] = []

    def __init__(self, ctx: CueContext):
        self.ctx = ctx
        self.rows = []
        self.nows: list[float] = []
        _RecordingPolicy.instances.append(self)

    def on_rep(self, row, now):
        self.rows.append(row)
        self.nows.append(now)
        if len(self.rows) == 2:
            return [{"rule_id": "trunk_swing", "severity": "major", "n_in_set": 1}]
        return []

    def on_set_end(self) -> dict:
        return {"cues_suppressed": [{"rule_id": "upper_arm_swing", "reason": "below_min_hits"}]}


@pytest.fixture
def fake_cue_module(monkeypatch):
    mod = types.ModuleType(CUE_POLICY_MODULE)
    mod.create = _RecordingPolicy
    _RecordingPolicy.instances = []
    monkeypatch.setitem(sys.modules, CUE_POLICY_MODULE, mod)
    return mod


def test_cue_policy_module_is_loaded_and_called_per_rep(runs_dir, fake_cue_module):
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(3), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    order = ctx.types()
    cues = ctx.of_type("cue")
    assert cues == [
        {"type": "cue", "set": 1, "rule_id": "trunk_swing", "severity": "major", "n_in_set": 1}
    ]
    # 第二下的 rep_counted 之後、第三下之前送出
    assert order.index("cue") == [i for i, t in enumerate(order) if t == "rep_counted"][1] + 1
    (policy,) = _RecordingPolicy.instances
    assert [r.rep for r in policy.rows] == [1, 2, 3]
    assert policy.ctx.exercise == "bicep_curl" and policy.ctx.rules.exercise == "bicep_curl"
    # 一組結束時，插槽可以在 set_end 加欄位（D14b 的 cues_suppressed）
    (end,) = ctx.of_type("set_end")
    assert end["cues_suppressed"] == [{"rule_id": "upper_arm_swing", "reason": "below_min_hits"}]


class _SharedCounter:
    """另一種插槽寫法：每組都回同一個物件，跨組的狀態只靠 on_set_end 清掉。"""

    def __init__(self):
        self.ctxs: list[CueContext] = []
        self.n = 0
        self.set_ends: list[int] = []

    def create(self, ctx: CueContext):
        self.ctxs.append(ctx)
        return self

    def on_rep(self, row, now):
        self.n += 1
        return [{"rule_id": "trunk_swing", "n_in_set": self.n}]

    def on_set_end(self) -> dict:
        self.set_ends.append(self.n)
        out = {"cues_suppressed": [], "cues_in_set": self.n}
        self.n = 0
        return out


def test_cue_state_resets_after_each_set_for_all_three_end_triggers(runs_dir, monkeypatch):
    """PM 12/11（ROY-621）：timer、end_set、closed 三種結束都呼叫 on_set_end，下一組的計數從 1 起。"""
    shared = _SharedCounter()
    mod = types.ModuleType(CUE_POLICY_MODULE)
    mod.create = shared.create
    monkeypatch.setitem(sys.modules, CUE_POLICY_MODULE, mod)
    engine = make_engine(runs_dir, set_end_sec=1.5)
    by_timer = curl_frames(2, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=2.0)
    ctx = asyncio.run(
        run_live(
            engine,
            [
                ("frames", (by_timer, 30)),  # 第 1 組：靜止逾時
                ("frames", (_reps(2), 30)),
                ("control", END_SET),  # 第 2 組：手機送 end_set
                ("wait", 0.3),
                ("frames", (_reps(2), 30)),  # 第 3 組：連線被關
            ],
        )
    )
    ends = ctx.of_type("set_end")
    assert [e["reason"] for e in ends] == ["timer", "end_set", "closed"]
    assert [e["cues_in_set"] for e in ends] == [2, 2, 2]
    assert all(e["cues_suppressed"] == [] for e in ends)
    assert [(c["set"], c["n_in_set"]) for c in ctx.of_type("cue")] == [
        (1, 1), (1, 2), (2, 1), (2, 2), (3, 1), (3, 2),
    ]  # fmt: skip
    assert shared.set_ends == [2, 2, 2]
    assert [c.set_index for c in shared.ctxs] == [1, 2, 3]  # 每組 create 一次


def test_cue_policy_gets_detection_time_as_now(runs_dir, fake_cue_module):
    """now＝偵測到這一下的時間（姿勢＋計次做完），和 t_recv 同一個時鐘。"""
    engine = make_engine(runs_dir, set_end_sec=60, timing=True)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(3), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    (policy,) = _RecordingPolicy.instances
    reps = ctx.of_type("rep_counted")
    assert policy.nows == [e["timing"]["t_pose_done"] for e in reps]
    for now, e in zip(policy.nows, reps, strict=True):
        assert e["timing"]["t_recv"] <= now <= e["timing"]["t_emit"]


def test_cue_policy_errors_do_not_stop_counting(runs_dir, monkeypatch):
    class Broken:
        def on_rep(self, row, now):
            raise RuntimeError("boom")

        def on_set_end(self):
            raise RuntimeError("boom")

    mod = types.ModuleType(CUE_POLICY_MODULE)
    mod.create = lambda ctx: Broken()
    monkeypatch.setitem(sys.modules, CUE_POLICY_MODULE, mod)
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(2), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    assert [e["count"] for e in ctx.of_type("rep_counted")] == [1, 2]
    assert len(ctx.of_type("set_end")) == 1 and ctx.of_type("cue") == []


def test_missing_cue_module_falls_back_to_no_cues(fake_cue_module):
    ctx = CueContext(exercise="bicep_curl", rules=None, standards=None, profile=None)
    policy = load_cue_policy(ctx, module="groundedcoach.stream.engine._no_such_policy")
    assert isinstance(policy, NullCuePolicy)
    assert policy.on_rep(object(), now=1.0) == [] and policy.on_set_end() == {}


def test_broken_cue_module_is_an_error(monkeypatch):
    mod = types.ModuleType(CUE_POLICY_MODULE)  # 模組在、但沒有 create
    monkeypatch.setitem(sys.modules, CUE_POLICY_MODULE, mod)
    ctx = CueContext(exercise="bicep_curl", rules=None, standards=None, profile=None)
    with pytest.raises(GCError, match="create"):
        load_cue_policy(ctx)


# ---------------------------------------------------------------- timing（X7c 用）


def test_timing_fields_only_when_enabled(runs_dir, tmp_path):
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("wait", 0.3)]
    on = asyncio.run(run_live(make_engine(runs_dir, set_end_sec=60, timing=True), steps))
    for e in on.of_type("rep_counted"):
        t = e["timing"]
        assert t["t_recv"] <= t["t_pose_done"] <= t["t_emit"]
        assert t["t_emit"] - t["t_recv"] < 1.0, t  # 同一個時鐘：差的是處理時間，不是兩種時鐘的差
    off = asyncio.run(run_live(make_engine(tmp_path / "off", set_end_sec=60), steps))
    assert all("timing" not in e for e in off.events)


# ---------------------------------------------------------------- 傳 JPEG 的路（WebSocket 備援）


def test_jpeg_frames_are_decoded_and_counted(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(3), 30, "jpeg")), ("control", END_SET), ("wait", 0.3)])
    )
    assert [e["count"] for e in ctx.of_type("rep_counted")] == [1, 2, 3]


def test_backend_is_closed_when_the_live_session_ends(runs_dir):
    backends: list = []
    engine = make_engine(runs_dir, backends=backends)
    asyncio.run(run_live(engine, [("frames", (_reps(1), 30))]))
    assert len(backends) == 1 and backends[0].closed


# ---------------------------------------------------------------- 一組開始時經 MCP 取標準


def test_default_context_loader_reads_standards_via_mcp(runs_dir, fake_cue_module):
    # 場次一開始先取標準；冷啟動要 import MCP 套件（實測 1.7 秒以上），這段時間的影格會被丟掉。
    # 這條測的是「經 MCP 取得標準」，所以先暖機一次，再站 2 秒才開始做
    asyncio.run(mcp_set_context("bicep_curl", None))
    engine = make_engine(runs_dir, set_end_sec=60, context_loader=None)
    frames = curl_frames(1, 30, rep_sec=1.0, lead_sec=2.0, tail_sec=0.3)
    ctx = asyncio.run(
        run_live(engine, [("frames", (frames, 30)), ("control", END_SET), ("wait", 0.3)])
    )
    assert len(ctx.of_type("rep_counted")) == 1, ctx.types()
    (policy,) = _RecordingPolicy.instances
    rules = policy.ctx.standards["rules"]
    assert {r["rule_id"] for r in rules} >= {"upper_arm_swing", "trunk_swing"}


# ---------------------------------------------------------------- 報告接不上時的退路


def test_report_unavailable_keeps_session_and_tells_phone(runs_dir):
    async def unavailable(**kw):
        raise ReportUnavailable("pipeline not installed")

    engine = make_engine(runs_dir, set_end_sec=60, reports=unavailable)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(2), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    (end,) = ctx.of_type("set_end")
    assert ctx.of_type("report_ready") == []
    (err,) = ctx.of_type("error")
    assert err["code"] == "report_unavailable" and err["session_id"] == end["session_id"]
    assert len(saved_sessions(runs_dir)) == 1


def test_pipeline_report_without_job_runner_is_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "groundedcoach.api.jobs", None)  # import 會失敗
    with pytest.raises(ReportUnavailable):
        asyncio.run(
            pipeline_report(session_id="live-x", user_id="demo", exercise="bicep_curl", lang="en")
        )


# ---------------------------------------------------------------- 設定


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("GC_LIVE_SET_END_SEC", "4.5")
    monkeypatch.setenv("GC_LIVE_MIN_REPS", "2")
    monkeypatch.setenv("GC_LIVE_TIMING", "1")
    assert load_engine_settings() == LiveEngineSettings(set_end_sec=4.5, min_reps=2, timing=True)


def test_settings_defaults(monkeypatch):
    for k in ("GC_LIVE_SET_END_SEC", "GC_LIVE_MIN_REPS", "GC_LIVE_TIMING"):
        monkeypatch.delenv(k, raising=False)
    s = load_engine_settings()
    assert (s.set_end_sec, s.min_reps, s.timing) == (8.0, 1, False)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GC_LIVE_SET_END_SEC", "0"),
        ("GC_LIVE_SET_END_SEC", "abc"),
        ("GC_LIVE_SET_END_SEC", "inf"),
        ("GC_LIVE_MIN_REPS", "0"),
        ("GC_LIVE_MIN_REPS", "1.5"),
        ("GC_LIVE_TIMING", "yes"),
    ],
)
def test_bad_settings_are_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(GCError, match=name):
        load_engine_settings()


def test_engine_clock_is_monotonic_like_the_transport():
    """PM 12/11（ROY-664）：傳輸用 time.monotonic 蓋 t_recv，引擎的時鐘要同一個。
    用 time.time 的話，兩者相減差約 17 億秒：計時一到第一下就結束、timing 全錯。"""
    assert LiveCountEngine().clock is time.monotonic


def test_reps_keep_going_into_one_set_with_monotonic_frames(runs_dir):
    """影格用 monotonic 蓋時間、引擎用預設時鐘：3 下都在同一組，計時沒有一開始就到期。"""
    engine = make_engine(runs_dir, set_end_sec=5)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_reps(3), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    assert [e["count"] for e in ctx.of_type("rep_counted")] == [1, 2, 3]
    assert [(e["reason"], e["reps"]) for e in ctx.of_type("set_end")] == [("end_set", 3)]


def test_engine_entry_point_for_gc_live_engine():
    """GC_LIVE_ENGINE 指到這個模組時，總機用 create_engine() 拿一個引擎。"""
    assert isinstance(create_engine(), LiveCountEngine)
    assert engine_mod.create_engine is create_engine
