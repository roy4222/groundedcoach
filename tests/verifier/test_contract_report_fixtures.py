"""ROY-618 步驟 2b：合約的報告範例，標成查核通過的句子要真的過規則查核（D6b1）。

Coach、Verifier 都照 contracts/fixtures/report/ 的範例寫。範例裡 verifier.status 是 verified 或
rewritten 的句子，拿同一個 session_id 的 session 範例跑 verify_claim（C1–C7，含 C5 evidence）要是
supported。沒有對應 session 範例的報告查不了值，至少 evidence 的欄位要是 C5 認得的頂層欄位：合約的
數據列頂層純量欄位就是期中 18 欄（README「evidence[].field 只用數據列頂層的欄位」）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR, REPO_ROOT
from groundedcoach.counting.rules import load_exercise
from groundedcoach.schema import REP_ROW_FIELDS
from groundedcoach.verifier.rules_verifier import verify_claim

FIXTURES = REPO_ROOT / "contracts" / "fixtures"
REPORTS = sorted((FIXTURES / "report").glob("*.json"))  # 不含 invalid/
PASSED = ("verified", "rewritten")


def _load(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


SESSIONS = {s["session_id"]: s for s in map(_load, (FIXTURES / "session").glob("*.json"))}


def _passed_claims(report: dict) -> list[dict]:
    return [c for c in report["claims"] if c["verifier"]["status"] in PASSED]


def test_all_verified_has_a_session_fixture():
    # 下面的查核要有 session 才跑得到值；主範例對不到 session 時這裡先紅，不讓測試空過
    report = _load(FIXTURES / "report" / "all_verified.json")
    assert report["session_id"] in SESSIONS


@pytest.mark.parametrize("path", REPORTS, ids=lambda p: p.name)
def test_passed_sentences_pass_rules_verifier(path: Path):
    report = _load(path)
    claims = _passed_claims(report)
    assert claims, f"{path.name} 沒有 verified／rewritten 的句子"
    session = SESSIONS.get(report["session_id"])
    if session is None:
        bad = [
            (c["id"], ev["field"])
            for c in claims
            for ev in c["evidence"]
            if ev["field"] not in REP_ROW_FIELDS
        ]
        assert not bad, f"{path.name}：evidence 用了不是頂層的欄位 {bad}"
        return
    rules = load_exercise(report["exercise"], EXERCISES_DIR)
    failed = []
    for c in claims:
        v = verify_claim(c, session, rules)
        if v.verdict != "supported":
            failed.append((c["id"], v.verdict, v.check, v.detail))
    assert not failed, f"{path.name}：標成查核通過、規則查核卻不過 {failed}"
