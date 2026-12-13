"""規則式 verifier：依編號跑查核項 C1→Cn，第一個不是 supported 的就定案（docs/spec.md §6.6）。

查核項一條一個檔，在 verifier/checks/ 底下；加一項只要加一個檔（見 checks/__init__.py）。
不呼叫 LLM。每個判斷只看 claim、session JSON、規則檔（與選填的決策模型結果）。

check_claim＝報告一句的完整裁定：查核項 C1–Cn 過了，再看句子引用的檢查（check_ids）都能講
（D6b4 裁定表的 can_say，ROY-759）。60 Verifier 經 MCP 的 verifier_check_claim 叫它（ROY-788），
直接呼叫的 verify_report 也叫它，兩條路同一個函式。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.schema import Verdict
from groundedcoach.verifier.arbitration import combine, cross_check
from groundedcoach.verifier.checks import Check, CheckContext, form_check, list_checks
from groundedcoach.verifier.checks.c2_unobservable import UNOBSERVABLE_KEYWORDS
from groundedcoach.verifier.checks.c5_evidence import ANGLE_FIELDS, NEEDS_EVIDENCE
from groundedcoach.verifier.checks.c6_praise import PRAISE_WORDS

__all__ = [
    "ANGLE_FIELDS",
    "NEEDS_EVIDENCE",
    "PRAISE_WORDS",
    "UNOBSERVABLE_KEYWORDS",
    "CHECKS",
    "CITED_CHECK",
    "ClaimVerdict",
    "check_claim",
    "cited_checks",
    "run_checks",
    "unsupported_rate",
    "verify_claim",
    "verify_claims",
]

# 啟動時就載入：查核項檔有問題（編號重複、缺名稱）在 import 這裡時就報錯。
CHECKS: tuple[Check, ...] = list_checks()
# 引用的檢查不能講時，verifier.check 寫這個（和 C8 同一張裁定表，原因代碼也同一套）
CITED_CHECK = "cross_model"
_CHECK_ID = re.compile(r"^r(\d+):(.+)$")  # 合約 CheckId：r<第幾下>:<規則代號>


@dataclass
class ClaimVerdict:
    claim_id: str
    verdict: Verdict
    check: str
    detail: str
    # 原因代碼：查核項給的細代碼，否則「查核項名_裁定」；supported 是 None
    reason_code: str | None = None


def run_checks(claim: dict, ctx: CheckContext, checks: Sequence[Check]) -> ClaimVerdict:
    """照 checks 的順序跑；適用這句類型的才跑。第一個不是 supported 的就定案。"""
    cid = str(claim.get("id") or "")
    ctype = claim.get("type")
    for chk in checks:
        if not chk.applies(ctype):
            continue
        r = chk.run(claim, ctx)
        if r is None or r[0] == "supported":
            continue
        verdict, detail, *code = r
        return ClaimVerdict(
            cid, verdict, chk.id, detail, code[0] if code else f"{chk.id}_{verdict}"
        )
    span = f"C{checks[0].num}-C{checks[-1].num}" if checks else "no checks"
    return ClaimVerdict(cid, "supported", "all", f"passed {span}")


def verify_claim(
    claim: dict,
    session: dict,
    rules: ExerciseRules,
    *,
    judge_results: Any = None,
    tol_deg: float = 5.0,
    tol_rel: float = 0.1,
) -> ClaimVerdict:
    """rules 的門檻要和產生這個 session 旗標的一樣（C7 拿它判）：用
    counting.calibration.rules_for_session(rules, session, exercises_dir)
    換成那個姿勢後端的門檻（ROY-714）。"""
    ctx = CheckContext(
        session=session,
        rules=rules,
        judge_results=judge_results,
        tol_deg=tol_deg,
        tol_rel=tol_rel,
    )
    return run_checks(claim, ctx, CHECKS)


def cited_checks(
    claim: dict, verdict: ClaimVerdict, session: dict, rules: ExerciseRules, judge_results: Any
) -> ClaimVerdict:
    """查核過了（supported）還要看：check_ids 引用的每條檢查都能講（can_say）。

    每條照 D6b4 的 cross_check 判（和 62 站寫報告 reps[] 的檢查列同一個函式）；有不能講的 ⇒
    換成最嚴重那條的裁定與原因代碼（combine_order）。規則不在規則檔、格式不對的 check_id 不在這裡管
    （C4 與合約各自會擋）。句子的方向（做得好、要改）交給 C7、C8，這裡只看能不能講。
    """
    if verdict.verdict != "supported":
        return verdict
    blocked = []
    for cid in claim.get("check_ids") or []:
        m = _CHECK_ID.match(str(cid))
        fc = form_check(rules, m.group(2)) if m else None
        if m is None or fc is None:
            continue
        cc = cross_check(int(m.group(1)), fc, session, rules, judge_results)
        if not cc.can_say:
            blocked.append((cid, cc))
    worst = combine([cc for _, cc in blocked])
    if worst is None:
        return verdict
    cid = next(c for c, cc in blocked if cc is worst)
    return ClaimVerdict(
        verdict.claim_id,
        worst.verdict,
        CITED_CHECK,
        f"cites {cid} that cannot be said: {worst.detail}",
        worst.reason_code,
    )


def check_claim(
    claim: dict,
    session: dict,
    rules: ExerciseRules,
    judge_results: Any = None,
    *,
    checks: Sequence[Check] = CHECKS,
) -> ClaimVerdict:
    """報告一句的裁定：規則式查核（checks，預設 C1–Cn），過了再看引用的檢查能不能講。"""
    ctx = CheckContext(session=session, rules=rules, judge_results=judge_results)
    return cited_checks(claim, run_checks(claim, ctx, checks), session, rules, judge_results)


def verify_claims(coach_output: dict, session: dict, rules: ExerciseRules) -> list[ClaimVerdict]:
    return [verify_claim(c, session, rules) for c in coach_output.get("claims", [])]


def unsupported_rate(verdicts) -> float:
    """(unsupported+contradicted+unobservable) / 全部；KPI 4。空清單回 0.0。"""
    vs = [v.verdict if isinstance(v, ClaimVerdict) else v for v in verdicts]
    if not vs:
        return 0.0
    return sum(v != "supported" for v in vs) / len(vs)
