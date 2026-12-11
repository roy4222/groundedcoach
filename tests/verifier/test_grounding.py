"""D6b3 步驟 2：建議根據率（指令的紅綠、分母定義、出站不是 100% 時工作失敗）。"""

from __future__ import annotations

import copy
import json
import subprocess
import sys

from groundedcoach.verifier.grounding import grounding
from tests.fixtures.verifier import d6b3


def _verified(report: dict) -> dict:
    for c in report["claims"]:
        c["verifier"] = {
            "status": "verified",
            "inner_verdict": "supported",
            "check": "all",
            "reason": None,
            "reason_code": None,
            "original_text": None,
        }
    return report


def _good_report() -> dict:
    r = d6b3.draft()
    r["claims"] = [c for c in r["claims"] if c["id"] in ("s2", "s5")]
    r["sections"]["to_fix"] = ["s2"]
    r["sections"]["did_well"] = None
    return _verified(r)


def _cli(tmp_path, report: dict) -> subprocess.CompletedProcess:
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-m", "groundedcoach.verifier.grounding", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_denominator_is_form_and_tempo_in_to_fix_and_did_well():
    r = d6b3.draft()
    # s1 count／overview、s4 encouragement、s5 next_set 都不算；s2、s3 是 to_fix 的 form
    g = grounding(r)
    # s3 的 rule_id 是自編的，但根據率只看欄位有沒有；對不對由查核項（C4）管
    assert (g.n_grounded, g.n_total, g.ungrounded) == (2, 2, [])
    r["claims"][2]["rule_id"] = None
    g = grounding(r)
    assert (g.n_grounded, g.n_total, g.ungrounded) == (1, 2, ["s3"])
    r["claims"][2]["basis"]["model"] = {"probabilities": {"true": 0.9, "false": 0.1}}
    assert grounding(r).ok  # 帶模型機率也算


def test_cli_green_on_grounded_report(tmp_path):
    p = _cli(tmp_path, _good_report())
    assert (p.returncode, p.stdout.strip()) == (0, "grounding 1/1 = 100.0%")


def test_cli_red_when_evidence_is_missing(tmp_path):
    """驗收 9（紅）：故意漏證據的報告 ⇒ 不是 100%，結束碼非 0。"""
    r = _good_report()
    r["claims"][0]["evidence"] = []
    p = _cli(tmp_path, r)
    assert p.returncode == 1
    assert p.stdout.splitlines() == ["grounding 0/1 = 0.0%", "ungrounded: s2"]


def test_cli_bad_file_exit_2(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    p = subprocess.run(
        [sys.executable, "-m", "groundedcoach.verifier.grounding", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert p.returncode == 2


def test_removed_and_cannot_judge_are_not_counted():
    r = _good_report()
    bad = copy.deepcopy(r["claims"][0])
    bad.update(id="s9", evidence=[], rule_id=None)
    r["removed"] = [bad]
    assert grounding(r).ok
