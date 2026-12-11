"""D13：rep row 多了第 19 欄 metrics（dict）之後，evidence 怎麼對。

拿 metrics 整欄當證據要正常判不通過，不能讓查核當掉；期中的 session 沒有 metrics 這一欄也一樣。
metrics.<名> 由 C5 對那一下的 metrics[名]（D6b4 驗收 5）：值對得上就過，對不上 contradicted。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.rules_verifier import verify_claim

FIX = Path(__file__).parent.parent / "fixtures"


@pytest.fixture
def midterm_session():
    """期中的範例 session：每一下只有 18 欄，沒有 metrics。"""
    return json.loads((FIX / "session_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def d13_session(midterm_session):
    s = copy.deepcopy(midterm_session)
    for r in s["reps"]:
        r["metrics"] = {"rom_deg": 120.9, "tempo_eccentric_sec": None}
    return s


@pytest.fixture(scope="module")
def curl_rules():
    return load_exercise("bicep_curl", EXERCISES_DIR)


def _claim(field: str, value) -> dict:
    return {
        "id": "t",
        "text": "",
        "type": "form",
        "evidence": [{"rep": 1, "field": field, "value": value}],
        "rule_id": None,
        "joint": None,
    }


@pytest.mark.parametrize(
    ("session_name", "field", "value"),
    [
        ("d13_session", "metrics", 120.9),
        ("d13_session", "metrics", {"rom_deg": 120.9, "tempo_eccentric_sec": None}),
        ("midterm_session", "metrics", 120.9),  # 期中的 session 沒有這一欄
    ],
)
def test_metrics_as_evidence_is_contradicted_not_a_crash(
    request, curl_rules, session_name, field, value
):
    session = request.getfixturevalue(session_name)
    v = verify_claim(_claim(field, value), session, curl_rules)
    print(f"{session_name} field={field!r} value={value!r} -> {v.verdict} ({v.detail})")
    assert (v.verdict, v.check) == ("contradicted", "evidence")
    assert f"unknown field {field!r}" in v.detail


def test_metric_by_name_is_compared_with_the_table(d13_session, midterm_session, curl_rules):
    ok = verify_claim(_claim("metrics.rom_deg", 120.9), d13_session, curl_rules)
    assert ok.verdict == "supported", ok.detail
    bad = verify_claim(_claim("metrics.rom_deg", 90), d13_session, curl_rules)
    assert (bad.verdict, bad.check) == ("contradicted", "evidence")
    assert "claimed 90, table 120.9" in bad.detail
    # 期中的 session 沒有 metrics：照樣判不通過、不當掉
    old = verify_claim(_claim("metrics.rom_deg", 120.9), midterm_session, curl_rules)
    assert (old.verdict, old.check) == ("contradicted", "evidence")
    assert "unknown field 'metrics.rom_deg'" in old.detail


def test_midterm_field_still_checked_with_metrics_present(d13_session, curl_rules):
    real = d13_session["reps"][0]["min_elbow"]
    ok = verify_claim(_claim("min_elbow", real), d13_session, curl_rules)
    assert ok.verdict == "supported", ok.detail
    bad = verify_claim(_claim("min_elbow", real + 30), d13_session, curl_rules)
    assert (bad.verdict, bad.check) == ("contradicted", "evidence")
