"""ROY-809：ROY-806（#150）審查的 P2。

applied_for_session 以前把傳進來的規則用提案值「還原」，再拿還原的規則自己驗自己。
calibration.json 的 proposed_value 和 rules.json 對不上（打錯），而這個後端的 by_backend
剛好等於 rules.json 時，沒換過的規則會被當成「已經換過」：report_rules 不報錯，50 Coach 報 done。
改成拿真正的 rules.json 照這份 session 換一次來比，這種校正紀錄照樣 GCError、工作失敗。

測試用動作資料夾的複本（GC_EXERCISES_DIR 指過去），repo 的校正值不動。
"""

from __future__ import annotations

import pytest

from groundedcoach.agents import job_state
from groundedcoach.counting.calibration import (
    applied_for_session,
    load_calibration,
    rules_for_session,
)
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.verifier.rep_checks import report_rules
from tests.agents.coach_data import RULES, load
from tests.agents.test_report_806 import WITH_FALLBACK, copy_exercises
from tests.agents.test_report_1213 import fx, run_job


def _mistyped_proposed(cal: dict) -> None:
    """trunk_swing 的 proposed_value 打成 11（rules.json 是 10）；by_backend.mediapipe 照舊 10／proposed。"""
    rec = next(r for r in cal["rules"] if r["rule_id"] == "trunk_swing")
    assert (rec["by_backend"]["mediapipe"]["value"], rec["proposed_value"]) == (10, 10)
    assert rec["by_backend"]["mediapipe"]["value_status"] == "proposed"
    rec["proposed_value"] = 11


def test_report_rules_rejects_a_mistyped_proposed_value(tmp_path, monkeypatch):
    root = copy_exercises(tmp_path, monkeypatch, _mistyped_proposed)
    session = fx()["session"]  # mediapipe_full
    real = load_exercise("bicep_curl", root)
    # MCP 查核工具、計次用的這兩個本來就報錯，行為不變
    with pytest.raises(GCError, match="proposed_value"):
        load_calibration(real, root)
    with pytest.raises(GCError, match="proposed_value"):
        rules_for_session(real, session, root)
    assert applied_for_session(real, session, root) is False
    with pytest.raises(GCError, match="proposed_value"):
        report_rules(load(RULES), session)
    with pytest.raises(GCError, match="proposed_value"):
        report_rules(real, session, root)


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_mistyped_proposed_value_fails_the_job_at_the_coach(tmp_path, monkeypatch, lang):
    """審查者的重現：跑 50→60→62→65。以前 coach done、verify failed tool_error、job failed。"""
    copy_exercises(tmp_path, monkeypatch, _mistyped_proposed)
    f = fx()
    reply = f["coach_reply"] if lang == "zh" else None
    ctx, records = run_job(tmp_path, monkeypatch, f, lang, reply, names=WITH_FALLBACK)

    status = {r.name: (r.status, r.error_code) for r in records}
    assert status["coach"] == ("failed", "coach_input_invalid")
    assert status["report_fallback"] == ("failed", "coach_input_invalid")
    assert job_state(records) == "failed"
    assert ctx.report == {}  # 沒有範例報告
