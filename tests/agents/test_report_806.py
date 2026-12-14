"""ROY-806：ROY-790（#135）審查留下的兩個 P2。

1. 校正紀錄不合格時，報告不能悄悄換成範例報告：Coach 報 coach_input_invalid（輸入錯誤，重跑也一樣）
   時，65 報告保底站不補合約範例，工作失敗。Coach 因為其他原因失敗（例：沒有 MCP）照舊補範例。
2. report_rules 冪等：已經換過門檻的規則再傳進去，原樣回傳（不再換、不報錯）；
   ctx 放的是換過門檻的 ExerciseRules 時，62 和 60 一樣原樣用。校正紀錄不合格照樣報錯。

測試用動作資料夾的複本（GC_EXERCISES_DIR 指過去），repo 的校正值不動。
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from groundedcoach.agents import JobContext, job_state, run_stations
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.errors import GCError
from groundedcoach.verifier.rep_checks import report_rules
from tests.agents.coach_data import RULES, load
from tests.agents.test_report_773 import CALIBRATED, thresholds
from tests.agents.test_report_1213 import (
    JOB,
    QUESTIONS,
    REPORT_STATIONS,
    STATIONS,
    fx,
    judge_by_rep,
    run_job,
)

WITH_FALLBACK = (*REPORT_STATIONS, "65_report_fallback.py")


def copy_exercises(tmp_path: Path, monkeypatch, edit: Callable[[dict], None]) -> Path:
    """動作資料夾複本；bicep_curl 的 calibration.json 交給 edit 改。回複本的根目錄。"""
    root = tmp_path / "exercises"
    shutil.copytree(EXERCISES_DIR, root, ignore=shutil.ignore_patterns("__pycache__"))
    path = root / "bicep_curl" / "calibration.json"
    cal = json.loads(path.read_text(encoding="utf-8"))
    edit(cal)
    path.write_text(json.dumps(cal), encoding="utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(root))
    return root


def _calibrate_trunk(cal: dict) -> None:
    """trunk_swing 在 mediapipe 換成 12、calibrated（rules.json 的提案值是 10）。"""
    rec = next(r for r in cal["rules"] if r["rule_id"] == "trunk_swing")
    rec["by_backend"]["mediapipe"].update(
        value=CALIBRATED, value_status="calibrated", evidence="ROY-806 test copy", n=20
    )


def _stale_version(cal: dict) -> None:
    cal["rules_version"] = "9.9.9"


# ---- 1. 校正紀錄不合格：工作失敗，不出範例報告 -----------------------------------------------


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_bad_calibration_fails_the_job_instead_of_an_example_report(tmp_path, monkeypatch, lang):
    """審查者的重現法：rules_version 改成 9.9.9，跑 50→60→62→65。"""
    copy_exercises(tmp_path, monkeypatch, _stale_version)
    f = fx()
    reply = f["coach_reply"] if lang == "zh" else None
    ctx, records = run_job(tmp_path, monkeypatch, f, lang, reply, names=WITH_FALLBACK)

    status = {r.name: (r.status, r.error_code) for r in records}
    assert status["coach"] == ("failed", "coach_input_invalid")
    assert status["report_fallback"] == ("failed", "coach_input_invalid")
    assert job_state(records) == "failed"
    assert ctx.report == {}  # 沒有範例報告（meta.source=fixture）


def _fake_coach(tmp_path: Path, code: str) -> Path:
    """只有一個會失敗的 Coach（非必要站，丟 StationError(code)）＋真的 65 報告保底。"""
    d = tmp_path / f"st_{code}"
    d.mkdir()
    (d / "50_coach.py").write_text(
        "from groundedcoach.agents.base import StationError\n"
        "class S:\n"
        "    name = 'coach'\n    display_name = 'Coach'\n    required = False\n"
        "    async def run(self, ctx):\n"
        f"        raise StationError({code!r}, 'test')\n"
        "station = S()\n",
        encoding="utf-8",
    )
    shutil.copy(STATIONS / "65_report_fallback.py", d / "65_report_fallback.py")
    return d


@pytest.mark.parametrize(
    ("code", "fallback", "job"),
    [
        ("coach_input_invalid", ("failed", "coach_input_invalid"), "failed"),
        ("no_mcp", ("done", None), "done"),  # 不是輸入錯誤：照舊補範例報告
        ("coach_input_missing", ("done", None), "done"),
    ],
)
def test_fallback_skips_the_example_only_when_coach_inputs_are_invalid(
    tmp_path, code, fallback, job
):
    d = _fake_coach(tmp_path, code)

    async def main():
        ctx = JobContext(job_id=JOB, user_id="u", session_id="s", exercise="bicep_curl")
        return ctx, await run_stations(ctx, stations_dir=d, mode="sequential")

    ctx, records = asyncio.run(main())
    rec = {r.name: r for r in records}
    assert (rec["coach"].status, rec["coach"].error_code) == ("failed", code)
    assert (rec["report_fallback"].status, rec["report_fallback"].error_code) == fallback
    assert job_state(records) == job
    if job == "done":
        assert ctx.report["meta"]["source"] == "fixture"
    else:
        assert ctx.report == {}


# ---- 2. report_rules 冪等 ---------------------------------------------------------------


def test_report_rules_twice_gives_the_same_rules(tmp_path, monkeypatch):
    copy_exercises(tmp_path, monkeypatch, _calibrate_trunk)
    session = fx()["session"]  # mediapipe_full
    once = report_rules(load(RULES), session)
    assert thresholds(once)["trunk_swing"] == (CALIBRATED, [0.1], "calibrated")
    assert report_rules(once, session) == once
    assert report_rules(report_rules(once, session), session) == once


def test_report_rules_twice_without_a_backend_swap_is_also_the_same(tmp_path, monkeypatch):
    """repo 的校正紀錄（by_backend 的值＝提案值）：本來就不會報錯，換兩次也一樣。"""
    monkeypatch.setenv("GC_EXERCISES_DIR", str(EXERCISES_DIR))
    session = fx()["session"]
    once = report_rules(load(RULES), session)
    assert report_rules(once, session) == once


def test_report_rules_on_switched_rules_still_rejects_a_bad_calibration(tmp_path, monkeypatch):
    root = copy_exercises(tmp_path, monkeypatch, _calibrate_trunk)
    session = fx()["session"]
    once = report_rules(load(RULES), session)
    path = root / "bicep_curl" / "calibration.json"
    cal = json.loads(path.read_text(encoding="utf-8"))
    _stale_version(cal)
    path.write_text(json.dumps(cal), encoding="utf-8")
    with pytest.raises(GCError, match="rules_version"):
        report_rules(once, session)


def test_report_rules_rejects_thresholds_that_are_neither_proposed_nor_calibrated(
    tmp_path, monkeypatch
):
    """門檻不是提案值、也不是這個後端的校正值（例：有人改了 rules.json 沒改校正紀錄）⇒ 照樣報錯。"""
    copy_exercises(tmp_path, monkeypatch, _calibrate_trunk)
    session = fx()["session"]
    rules = load(RULES)
    next(fc for fc in rules["form_checks"] if fc["id"] == "trunk_swing")["value"] = 11
    with pytest.raises(GCError, match="proposed_value"):
        report_rules(rules, session)
    once = report_rules(load(RULES), session)
    edited = next(fc for fc in once.form_checks if fc["id"] == "trunk_swing")
    edited["or"][0]["value"] = 0.2  # 主門檻是校正值，「或」條件的門檻卻不是
    with pytest.raises(GCError, match="proposed_value"):
        report_rules(once, session)


def _run_62(tmp_path: Path, rules) -> tuple[JobContext, list]:
    f = fx()
    d = tmp_path / "st62"
    d.mkdir(parents=True)
    shutil.copy(STATIONS / "62_rep_checks.py", d / "62_rep_checks.py")

    async def main():
        ctx = JobContext(
            job_id=JOB,
            user_id=f["session"]["user_id"],
            session_id=f["session"]["session_id"],
            exercise="bicep_curl",
            report={"summary": "coach draft"},  # 62 只在有報告時跑
            data={
                "session": f["session"],
                "rules": rules,
                "questions": load(QUESTIONS),
                "judge_results": judge_by_rep(f),
            },
        )
        return ctx, await run_stations(ctx, stations_dir=d, mode="sequential")

    return asyncio.run(main())


def test_rep_checks_uses_switched_exercise_rules_as_is_like_verify(tmp_path, monkeypatch):
    """ctx 放已經換過門檻的 ExerciseRules：60 原樣用（_rules），62 也要原樣用，不是報 bad_input。"""
    copy_exercises(tmp_path, monkeypatch, _calibrate_trunk)
    once = report_rules(load(RULES), fx()["session"])

    ctx, records = _run_62(tmp_path, once)
    assert [(r.name, r.status, r.error_code) for r in records] == [("rep_checks", "done", None)]
    trunk = [
        c["rule"] for r in ctx.report["reps"] for c in r["checks"] if c["rule_id"] == "trunk_swing"
    ]
    assert trunk and {r["value_status"] for r in trunk} == {"calibrated"}
    # 「或」條件觸發的列記規則的主門檻（沒觸發的列門檻照 session 的 rule_checks）
    assert {r["threshold"] for r in trunk if r["triggered_by"]} == {CALIBRATED}

    raw_ctx, _ = _run_62(tmp_path / "raw", load(RULES))  # 放規則檔（正式流程）：結果一樣
    assert raw_ctx.report["reps"] == ctx.report["reps"]
