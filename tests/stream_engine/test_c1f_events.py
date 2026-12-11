"""ROY-627：引擎送的事件照 C1f（contracts/src/live.ts，ROY-623 定案）。

#56 上的核對留言列的每一條各一組測試：set_end、set_discarded、report_ready、rep_counted 的欄位，
error 的 code，stats 由總機送，timing 從 ctx.t0 起算，被取消（總機結束這一場）時也送 set_end（closed）。
"""

from __future__ import annotations

import asyncio
import logging
import threading

import pytest

from groundedcoach.errors import GCError
from groundedcoach.stream import engine as engine_mod
from groundedcoach.stream.engine import LiveCountEngine
from groundedcoach.stream.engine import session as session_mod
from groundedcoach.stream.engine.finalize import ReportUnavailable
from groundedcoach.stream.engine.session import LiveSet
from tests.stream_engine.c1f import assert_c1f, event_problems
from tests.stream_engine.fakes import FakeLiveContext, feed, stop
from tests.stream_engine.helpers import FakeReports, make_engine, run_live, saved_sessions
from tests.stream_engine.synth import curl_frames, empty_frames

END_SET = {"type": "end_set"}


def _reps(n: int, tail_sec: float = 0.3):
    return curl_frames(n, 30, rep_sec=1.0, lead_sec=0.5, tail_sec=tail_sec)


def _only(ctx, kind: str) -> dict:
    got = ctx.of_type(kind)
    assert len(got) == 1, ctx.types()
    return got[0]


# ---------------------------------------------------------------- set_end


def test_set_end_by_idle_has_c1f_fields(runs_dir):
    """reason 用 idle（不是 timer）；有 count、cues_suppressed；沒有 reps。"""
    engine = make_engine(runs_dir, set_end_sec=1.5)  # 要比一下的時間（1 秒）長
    steps = [("frames", (_reps(2, tail_sec=2.0), 30))]
    ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    end = _only(ctx, "set_end")
    assert end["reason"] == "idle"
    assert end["count"] == 2 and end["cues_suppressed"] == []
    assert event_problems(end) == []


def test_set_end_by_end_set_has_c1f_fields(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    steps = [("frames", (_reps(3), 30)), ("control", END_SET), ("until", ("report_ready", 2))]
    ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    end = _only(ctx, "set_end")
    assert (end["reason"], end["count"]) == ("end_set", 3)
    assert event_problems(end) == []


# ---------------------------------------------------------------- set_discarded


@pytest.mark.parametrize(
    ("min_reps", "frames", "want"),
    [(1, empty_frames(15, 1.5), (0, "no_reps")), (3, _reps(2), (2, "too_few_reps"))],
    ids=["no_reps", "too_few_reps"],
)
def test_set_discarded_has_c1f_fields(runs_dir, min_reps, frames, want):
    """set、count、reason，沒有 trigger、reps。"""
    engine = make_engine(runs_dir, set_end_sec=60, min_reps=min_reps)
    steps = [("frames", (frames, 15 if want[0] == 0 else 30)), ("control", END_SET), ("wait", 0.4)]
    ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    d = _only(ctx, "set_discarded")
    assert (d["count"], d["reason"]) == want
    assert event_problems(d) == []


# ---------------------------------------------------------------- report_ready、rep_counted


def test_report_ready_has_only_set_and_session_id(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("until", ("report_ready", 2))]
    ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    ready = _only(ctx, "report_ready")
    assert set(ready) == {"type", "seq", "t", "set", "session_id"}
    assert ready["session_id"] == _only(ctx, "set_end")["session_id"]


def test_rep_counted_has_set_count_and_null_timing_when_timing_is_off(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(run_live(engine, [("frames", (_reps(2), 30))], check_c1f=False))
    reps = ctx.of_type("rep_counted")
    assert [set(e) for e in reps] == [{"type", "seq", "t", "set", "count", "timing"}] * 2
    assert [e["timing"] for e in reps] == [None, None]


# ---------------------------------------------------------------- timing


def test_timing_is_counted_from_ctx_t0_like_the_event_t(runs_dir):
    """C1f：timing 和事件的 t 同一條時間軸（從建立場次起算），不是 monotonic 的原值。"""
    engine = make_engine(runs_dir, set_end_sec=60, timing=True)
    ctx = asyncio.run(run_live(engine, [("frames", (_reps(2), 30))], check_c1f=False))
    reps = ctx.of_type("rep_counted")
    assert len(reps) == 2
    for e in reps:
        tm = e["timing"]
        assert 0 <= tm["t_recv"] <= tm["t_pose_done"] <= tm["t_emit"], tm
        assert abs(tm["t_emit"] - e["t"]) < 0.05, (tm, e["t"])
    # t_recv 就是那一幀收到的時間減掉 t0
    recv = {round(f.t_recv - ctx.t0, 4) for f in ctx.taken}
    assert all(round(e["timing"]["t_recv"], 4) in recv for e in reps)


# ---------------------------------------------------------------- stats、error


def test_engine_leaves_stats_to_the_hub(runs_dir):
    """stats 是總機送的（C1f 的 received、dropped、fps，每 5 秒）；引擎不再送多了欄位的 stats。"""
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(run_live(engine, [("frames", (_reps(1), 30))], check_c1f=False))
    assert ctx.of_type("stats") == []


def test_report_failure_is_logged_not_sent_as_an_unknown_error_code(runs_dir, caplog):
    """C1f 的 error 只有 bad_frame、bad_message、engine_error：報告失敗只記 log（session 已存）。"""
    engine = make_engine(runs_dir, set_end_sec=60, reports=FakeReports(ok=False))
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("wait", 0.3)]
    with caplog.at_level(logging.WARNING, logger=engine_mod.__name__):
        ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    assert ctx.of_type("error") == [] and ctx.of_type("report_ready") == []
    assert len(ctx.of_type("set_end")) == 1 and len(saved_sessions(runs_dir)) == 1
    assert "report" in caplog.text and "boom" in caplog.text


def test_report_unavailable_is_logged_not_sent(runs_dir, caplog):
    async def unavailable(**kw):
        raise ReportUnavailable("pipeline not installed")

    engine = make_engine(runs_dir, set_end_sec=60, reports=unavailable)
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("wait", 0.3)]
    with caplog.at_level(logging.WARNING, logger=engine_mod.__name__):
        ctx = asyncio.run(run_live(engine, steps, check_c1f=False))
    assert ctx.of_type("error") == [] and len(ctx.of_type("set_end")) == 1
    assert "pipeline not installed" in caplog.text


def test_save_failure_ends_the_engine_so_the_hub_sends_engine_error(runs_dir, monkeypatch):
    """存檔失敗：C1f 沒有不停場的錯誤代碼 ⇒ 引擎丟例外，總機送 error（engine_error）再 closed（error）。
    引擎自己不送 error、也不送沒存成的 set_end；那一組的關鍵幀清掉。"""
    discarded: list[str] = []
    monkeypatch.setattr(
        LiveSet, "save", lambda self, user_id: (_ for _ in ()).throw(OSError("disk full"))
    )
    monkeypatch.setattr(LiveSet, "discard", lambda self: discarded.append(self.session_id))
    engine = make_engine(runs_dir, set_end_sec=60)

    async def go():
        ctx = FakeLiveContext()
        task = asyncio.create_task(engine.run(ctx))
        await feed(ctx, _reps(2), 30)
        ctx.control(END_SET)
        done, _ = await asyncio.wait([task], timeout=5)
        assert task in done, "存檔失敗後引擎沒有結束"
        return ctx, task.exception()

    ctx, err = asyncio.run(go())
    assert isinstance(err, GCError) and "disk full" in str(err)
    assert ctx.of_type("error") == [] and ctx.of_type("set_end") == []
    assert len(discarded) == 1
    assert saved_sessions(runs_dir) == []


# ---------------------------------------------------------------- 被取消（總機結束這一場）


def test_stop_after_reps_sends_set_end_closed_before_closed(runs_dir):
    reports = FakeReports()
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)
    ctx = asyncio.run(run_live(engine, [("frames", (_reps(3), 30))], check_c1f=False))
    assert ctx.types()[-2:] == ["set_end", "closed"], ctx.types()
    end = _only(ctx, "set_end")
    assert (end["reason"], end["count"]) == ("closed", 3)
    assert event_problems(end) == []
    (path,) = saved_sessions(runs_dir)
    assert path.stem == end["session_id"]
    # 報告照產（在背景，不隨引擎取消）；report_ready 在 closed 之後，總機丟掉
    assert reports.finished == [end["session_id"]]
    assert [e["type"] for e in ctx.after_close] == ["report_ready"]


def test_stop_with_nobody_in_frame_sends_set_discarded_before_closed(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    ctx = asyncio.run(run_live(engine, [("frames", (empty_frames(15, 1.0), 15))], check_c1f=False))
    assert ctx.types()[-2:] == ["set_discarded", "closed"], ctx.types()
    d = _only(ctx, "set_discarded")
    assert (d["count"], d["reason"]) == (0, "no_reps")
    assert saved_sessions(runs_dir) == []


def test_stop_between_sets_sends_nothing_for_the_unstarted_set(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=60)
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("until", ("report_ready", 2)),
             ("frames", (_reps(0), 30))]  # fmt: skip
    ctx = asyncio.run(run_live(engine, steps))
    assert ctx.types()[-3:] == ["set_end", "report_ready", "closed"], ctx.types()


def test_report_keeps_going_after_the_live_session_is_stopped(runs_dir):
    """做完一組馬上按停止：報告還在做時引擎被取消，報告照樣做完（手機之後用 session_id 拿）。"""
    reports = FakeReports(delay=0.8)
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)
    steps = [("frames", (_reps(2), 30)), ("control", END_SET), ("until", ("set_end", 2))]
    ctx = asyncio.run(run_live(engine, steps))
    end = _only(ctx, "set_end")
    assert ctx.of_type("report_ready") == []
    assert reports.finished == [end["session_id"]]


def test_stop_while_a_rep_is_being_counted_still_announces_it(runs_dir, monkeypatch):
    """取消時工作執行緒正好算完一下：那一下照樣送 rep_counted，set_end 的 count 對得上。"""
    reached, release = threading.Event(), threading.Event()
    real = LiveSet._push

    def gated(self, frame):
        out = real(self, frame)
        if self.counted == 3 and not reached.is_set():
            reached.set()
            release.wait(5)
        return out

    monkeypatch.setattr(LiveSet, "_push", gated)
    engine = make_engine(runs_dir, set_end_sec=60)

    async def go():
        ctx = FakeLiveContext()
        task = asyncio.create_task(engine.run(ctx))
        feeder = asyncio.create_task(feed(ctx, _reps(3), 30))
        assert await asyncio.to_thread(reached.wait, 20)
        feeder.cancel()
        threading.Timer(0.2, release.set).start()
        await stop(ctx, task)
        return ctx

    ctx = asyncio.run(go())
    assert [e["count"] for e in ctx.of_type("rep_counted")] == [1, 2, 3]
    end = _only(ctx, "set_end")
    assert (end["reason"], end["count"]) == ("closed", 3)
    assert_c1f(ctx.events)


def test_stop_while_saving_still_sends_set_end_once(runs_dir, monkeypatch):
    """end_set 之後正在存檔時被取消：存好的那一組照樣送 set_end（reason 是原本的 end_set），只存一次。"""
    reached, release = threading.Event(), threading.Event()
    saves: list[str] = []
    real = session_mod.write_session

    def slow_write(session, runs_dir):  # 在工作執行緒裡寫檔時卡住，這時候取消引擎
        out = real(session, runs_dir)
        saves.append(session["session_id"])
        reached.set()
        release.wait(5)
        return out

    monkeypatch.setattr(session_mod, "write_session", slow_write)
    reports = FakeReports()
    engine = make_engine(runs_dir, set_end_sec=60, reports=reports)

    async def go():
        ctx = FakeLiveContext()
        task = asyncio.create_task(engine.run(ctx))
        await feed(ctx, _reps(2), 30)
        ctx.control(END_SET)
        assert await asyncio.to_thread(reached.wait, 10)
        threading.Timer(0.2, release.set).start()
        await stop(ctx, task)
        await reports.wait_idle(5)
        return ctx

    ctx = asyncio.run(go())
    end = _only(ctx, "set_end")
    assert (end["reason"], end["count"]) == ("end_set", 2)
    assert saves == [end["session_id"]] and len(saved_sessions(runs_dir)) == 1
    assert reports.finished == [end["session_id"]]
    assert_c1f(ctx.events)


# ---------------------------------------------------------------- 整段時間軸、入口


def test_three_sets_ended_by_idle_end_set_and_stop_follow_the_c1f_timeline(runs_dir):
    engine = make_engine(runs_dir, set_end_sec=1.5, timing=True)
    steps = [
        ("frames", (_reps(2, tail_sec=2.0), 30)),  # 第 1 組：靜止逾時
        ("until", ("report_ready", 2)),
        ("frames", (_reps(2), 30)),
        ("control", END_SET),  # 第 2 組：手機送 end_set
        ("wait", 0.3),
        ("frames", (_reps(1), 30)),  # 第 3 組：按停止
    ]
    ctx = asyncio.run(run_live(engine, steps))  # run_live 會照 C1f 檢查整段
    ends = [(e["set"], e["count"], e["reason"]) for e in ctx.of_type("set_end")]
    assert ends == [(1, 2, "idle"), (2, 2, "end_set"), (3, 1, "closed")]


def test_gc_live_engine_entry_point_is_make_engine():
    """D7b1 的 resolve_engine 找 make_engine()（每一場新建一個引擎）。"""
    assert isinstance(engine_mod.make_engine(), LiveCountEngine)
    assert engine_mod.make_engine() is not engine_mod.make_engine()
