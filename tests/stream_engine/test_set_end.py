"""ROY-627 驗收 4：不該存檔的輸入不存；正常做完一組才存。另含一組結束的各種觸發。"""

from __future__ import annotations

import asyncio

import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream.engine.set_end import (
    DISCARD_NO_REPS,
    DISCARD_TOO_FEW,
    SetEndTimer,
    discard_reason,
)
from tests.stream_engine.helpers import FakeReports, make_engine, run_live, saved_sessions
from tests.stream_engine.synth import curl_frames, empty_frames

END_SET = {"type": "end_set"}


def _quick_reps(n: int, fps: float = 30, still_sec: float = 0.3):
    return curl_frames(n, fps, rep_sec=1.0, lead_sec=0.5, tail_sec=still_sec)


# ---------------------------------------------------------------- 已知會被擋的輸入


def test_nobody_in_frame_then_end_set_is_discarded_not_saved(runs_dir):
    reports = FakeReports()
    engine = make_engine(runs_dir, reports=reports)
    ctx = asyncio.run(
        run_live(
            engine,
            [("frames", (empty_frames(15, 2.0), 15)), ("control", END_SET), ("wait", 0.4)],
        )
    )
    assert ctx.of_type("rep_counted") == []
    discarded = ctx.of_type("set_discarded")
    assert len(discarded) == 1, ctx.types()
    assert discarded[0]["reason"] == DISCARD_NO_REPS
    assert discarded[0]["trigger"] == "end_set"
    assert ctx.of_type("set_end") == [] and ctx.of_type("report_ready") == []
    assert reports.calls == []
    assert saved_sessions(runs_dir) == []


def test_nobody_in_frame_then_connection_closed_is_discarded(runs_dir):
    engine = make_engine(runs_dir)
    ctx = asyncio.run(run_live(engine, [("frames", (empty_frames(15, 1.5), 15))]))
    discarded = ctx.of_type("set_discarded")
    assert [(d["reason"], d["trigger"]) for d in discarded] == [(DISCARD_NO_REPS, "closed")]
    assert saved_sessions(runs_dir) == []


def test_end_set_twice_saves_only_one_session(runs_dir):
    reports = FakeReports()
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)
    ctx = asyncio.run(
        run_live(
            engine,
            [
                ("frames", (_quick_reps(3), 30)),
                ("control", END_SET),
                ("control", END_SET),
                ("wait", 0.4),
            ],
        )
    )
    assert len(ctx.of_type("rep_counted")) == 3
    assert [e["reason"] for e in ctx.of_type("set_end")] == ["end_set"]
    assert len(ctx.of_type("report_ready")) == 1
    assert ctx.of_type("set_discarded") == []
    assert len(saved_sessions(runs_dir)) == 1
    assert len(reports.calls) == 1


def test_end_set_again_after_more_still_frames_saves_only_one_session(runs_dir):
    """第二次 end_set 隔了幾幀才到（使用者休息時又按一次）：下一組還沒開始，不存也不丟事件。"""
    engine = make_engine(runs_dir, set_end_sec=60)
    still = curl_frames(0, 30, lead_sec=0.5)
    ctx = asyncio.run(
        run_live(
            engine,
            [
                ("frames", (_quick_reps(3), 30)),
                ("control", END_SET),
                ("frames", (still, 30)),
                ("control", END_SET),
                ("wait", 0.4),
            ],
        )
    )
    assert len(ctx.of_type("set_end")) == 1
    assert ctx.of_type("set_discarded") == []
    assert len(saved_sessions(runs_dir)) == 1


def test_fewer_reps_than_min_reps_is_discarded(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60, min_reps=3)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_quick_reps(2), 30)), ("control", END_SET), ("wait", 0.4)])
    )
    assert len(ctx.of_type("rep_counted")) == 2
    discarded = ctx.of_type("set_discarded")
    assert [(d["reason"], d["reps"]) for d in discarded] == [(DISCARD_TOO_FEW, 2)]
    assert saved_sessions(runs_dir) == []


# ---------------------------------------------------------------- 正常做完一組才存


def test_connection_closed_after_reps_saves_and_reports(runs_dir):
    reports = FakeReports()
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)
    ctx = asyncio.run(run_live(engine, [("frames", (_quick_reps(3), 30))]))
    ends = ctx.of_type("set_end")
    assert [(e["reason"], e["reps"]) for e in ends] == [("closed", 3)]
    # 連線關了，引擎還是等報告做完才結束
    assert [e["session_id"] for e in ctx.of_type("report_ready")] == [ends[0]["session_id"]]
    assert len(saved_sessions(runs_dir)) == 1


def test_two_sets_in_one_live_session_are_saved_separately(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=1.5)
    set_frames = curl_frames(2, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=2.0)
    ctx = asyncio.run(
        run_live(engine, [("frames", (set_frames, 30)), ("frames", (set_frames, 30))])
    )
    ends = ctx.of_type("set_end")
    assert [(e["set"], e["reps"], e["reason"]) for e in ends] == [(1, 2, "timer"), (2, 2, "timer")]
    assert ends[0]["session_id"] != ends[1]["session_id"]
    assert [e["count"] for e in ctx.of_type("rep_counted")] == [1, 2, 1, 2]
    assert len(saved_sessions(runs_dir)) == 2


def test_set_end_timer_also_runs_when_frames_stop(runs_dir):
    """手機停止送幀（斷供）：沒有新的一幀，計時也照走，時間到就結束這一組。"""
    engine = make_engine(runs_dir, set_end_sec=1.3)
    frames = _quick_reps(2, still_sec=0.0)  # 最後一下之後只剩約 0.5 秒的影格，接著就斷供
    ctx = asyncio.run(run_live(engine, [("frames", (frames, 30)), ("wait", 2.0)]))
    assert [e["reason"] for e in ctx.of_type("set_end")] == ["timer"]


def test_report_failure_keeps_the_session_and_says_so(runs_dir):
    reports = FakeReports(ok=False)
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)
    ctx = asyncio.run(
        run_live(engine, [("frames", (_quick_reps(2), 30)), ("control", END_SET), ("wait", 0.3)])
    )
    assert len(ctx.of_type("set_end")) == 1
    assert ctx.of_type("report_ready") == []
    errors = ctx.of_type("error")
    assert [e["code"] for e in errors] == ["report_failed"]
    assert errors[0]["session_id"] == ctx.of_type("set_end")[0]["session_id"]
    assert len(saved_sessions(runs_dir)) == 1


# ---------------------------------------------------------------- 判定本身


def test_timer_needs_a_rep_first():
    t = SetEndTimer(2.0)
    assert not t.due(100.0)
    assert t.remaining(100.0) is None
    t.on_rep(10.0)
    assert not t.due(11.9)
    assert t.remaining(11.0) == pytest.approx(1.0)
    assert t.due(12.0)
    t.on_rep(12.5)  # 新的一下重新計時
    assert not t.due(13.0)


def test_timer_rejects_non_positive_seconds():
    with pytest.raises(GCError):
        SetEndTimer(0)


@pytest.mark.parametrize(
    ("counted", "min_reps", "want"),
    [(0, 1, DISCARD_NO_REPS), (1, 1, None), (2, 3, DISCARD_TOO_FEW), (3, 3, None)],
)
def test_discard_reason(counted, min_reps, want):
    assert discard_reason(counted, min_reps) == want
