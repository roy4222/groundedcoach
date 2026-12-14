"""ROY-790（併入 ROY-773）：Coach、60 Verifier、62 逐下檢查用同一份校正後的規則。

calibration.json 的 by_backend 和 rules.json 的提案值不同時（測試用動作資料夾的複本，repo 的校正值不動），
三處的門檻、value_status 都要是這份 session 姿勢後端那組；能不能講（can_say）、每列的結果也要一致。
12/13 側面片（tests/fixtures/coach/side_curl_1213.json，mediapipe_full）：身體擺動第 4、9 下是「或」條件
（shoulder_shift_norm）觸發，檢查列與句子的 basis.rule 記主條件，門檻就是規則的主門檻。

報告走真的 50 Coach → 60 Verify → 62 逐下檢查三站（test_report_1213.run_report）。
"""

from __future__ import annotations

import json
import shutil

import pytest

from groundedcoach.agents import coach as coach_module
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.verifier import rep_checks
from groundedcoach.verifier.arbitration import cross_check
from tests.agents.test_report_1213 import fx, run_report
from tests.agents.test_verifier_agent import capture_verify_report

CALIBRATED = 12  # trunk_swing 在 mediapipe 的門檻（測試用）；rules.json 的提案值是 10


@pytest.fixture
def calibrated_exercises(tmp_path, monkeypatch):
    """動作資料夾的複本：bicep_curl 的 trunk_swing 在 mediapipe 換成 12、calibrated。"""
    root = tmp_path / "exercises"
    shutil.copytree(EXERCISES_DIR, root, ignore=shutil.ignore_patterns("__pycache__"))
    path = root / "bicep_curl" / "calibration.json"
    cal = json.loads(path.read_text(encoding="utf-8"))
    rec = next(r for r in cal["rules"] if r["rule_id"] == "trunk_swing")
    rec["by_backend"]["mediapipe"].update(
        value=CALIBRATED, value_status="calibrated", evidence="ROY-790 test copy", n=20
    )
    path.write_text(json.dumps(cal), encoding="utf-8")
    monkeypatch.setenv("GC_EXERCISES_DIR", str(root))
    return root


def spy_rep_checks(monkeypatch) -> list[tuple]:
    """記下每次 build_rep_checks 收到的規則與回的檢查列（Coach 的 _check_outcomes、62 站）。"""
    calls: list[tuple] = []
    real = rep_checks.build_rep_checks

    def spy(session, rules, judge_results, *, questions=None):
        rows = real(session, rules, judge_results, questions=questions)
        calls.append((rep_checks.normalize_rules(rules)[0], rows))
        return rows

    monkeypatch.setattr(rep_checks, "build_rep_checks", spy)  # 62 站從檔案載入時 import 這個
    monkeypatch.setattr(coach_module, "build_rep_checks", spy)  # 已經 import 的 Coach
    return calls


def thresholds(rules) -> dict[str, tuple]:
    """規則代號 → (主門檻, 「或」條件的門檻, value_status)。"""
    return {
        fc["id"]: (fc["value"], [a["value"] for a in fc.get("or") or []], fc.get("value_status"))
        for fc in rules.form_checks
    }


def says(rows: list[dict]) -> dict[str, tuple]:
    return {
        c["check_id"]: (c["cross_check"]["can_say"], c["outcome"])
        for r in rows
        for c in r["checks"]
    }


@pytest.mark.parametrize("lang", ["zh", "en"])
def test_coach_verify_and_rep_checks_use_the_same_calibrated_rules(
    calibrated_exercises, tmp_path, monkeypatch, lang
):
    verify_calls = capture_verify_report(monkeypatch)
    rep_calls = spy_rep_checks(monkeypatch)
    f = fx()
    report = run_report(tmp_path, monkeypatch, f, lang, f["coach_reply"] if lang == "zh" else None)

    ((_, session, rules60, kw, _),) = verify_calls
    assert thresholds(rules60)["trunk_swing"] == (CALIBRATED, [0.1], "calibrated")
    (coach_rules, coach_rows), (rc_rules, rc_rows) = rep_calls  # 50 Coach 先、62 後
    want = (CALIBRATED, [0.1], "calibrated")
    used = {
        "coach": thresholds(coach_rules)["trunk_swing"],
        "62": thresholds(rc_rules)["trunk_swing"],
    }
    assert used == {"coach": want, "62": want}
    assert thresholds(coach_rules) == thresholds(rc_rules) == thresholds(rules60)

    # 能不能講、每列的結果：Coach 挑句子用的、62 寫進報告的、60 擋引用的（cross_check）一樣
    assert says(coach_rows) == says(rc_rows) == says(report["reps"])
    by_id = {fc["id"]: fc for fc in rules60.form_checks}
    for r in report["reps"]:
        for c in r["checks"]:
            cc = cross_check(r["rep"], by_id[c["rule_id"]], session, rules60, kw["judge_results"])
            assert cc.can_say == c["cross_check"]["can_say"], c["check_id"]

    # 報告看得到：「或」條件觸發的檢查列記主條件，門檻是校正後的主門檻
    rows = {c["check_id"]: c for r in report["reps"] for c in r["checks"]}
    for rep in (4, 9):
        rule = rows[f"r{rep}:trunk_swing"]["rule"]
        top = next(x for x in session["reps"] if x["rep"] == rep)["trunk_swing_deg"]
        assert (rule["feature"], rule["value"], rule["triggered_by"]) == (
            "trunk_swing_deg",
            top,
            "or:shoulder_shift_norm",
        )
        assert (rule["threshold"], rule["value_status"]) == (CALIBRATED, "calibrated")
    bases = [
        c["basis"]["rule"]
        for c in report["claims"] + report["removed"]
        if (c.get("basis") or {}).get("rule") and c["basis"]["rule"]["rule_id"] == "trunk_swing"
    ]
    assert bases
    assert {(b["threshold"], b["value_status"]) for b in bases} == {(CALIBRATED, "calibrated")}
