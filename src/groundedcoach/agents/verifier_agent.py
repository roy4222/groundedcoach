"""Verifier agent（D6b3）：Coach 草稿的每一句都查；不過就請語言模型改寫一次，再不過就換成固定句。

    verified    查核全過，原樣留著。
    rewritten   改寫一次後再查是 supported，且沒有事實外的數字；verifier.original_text 留原句。
    undecidable 改寫還不過（或沒有語言模型、逾時）：
                - 一般句：整句移到 report.removed（text 不改，留原句備查），從 sections 拿掉，
                  cannot_judge（看不到的那一欄）加一列 {topic, 固定句}。
                - 概況句（sections.overview 指到的那句，合約必填）：原句一樣移到 removed、固定句進
                  cannot_judge；概況段改指一句新 id（<原 id>_undecidable）的固定句，evidence 清空。

裁定永遠是規則式的（verifier/rules_verifier.verify_claim、outcome.to_status，D6b1）；語言模型只在
改寫時被叫，每句最多一次，多句改寫用 asyncio 同時跑。每句的 verifier 欄照合約 C1 步驟 2：
status、inner_verdict（第一次查核的四值裁定）、check、reason、reason_code、original_text。

標 verified（或 rewritten）之前，句子引用的每條檢查（check_ids，`r<第幾下>:<規則>`）都要能講
（D6b4 裁定表的 can_say）：有一條不能講就不算過，改文字也救不了，直接換固定句（ROY-759）。
這和合約 Report 的規則是同一條（contracts/src/report.ts：verified 的句子不能拿 can_say=false 的列當根據）。
固定句、改寫的句子都照報告的 lang；中文報告的改寫帶英文字就不收（ROY-759）。
"""

from __future__ import annotations

import asyncio
import copy
import math
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.errors import GCError
from groundedcoach.verifier.arbitration import combine, cross_check
from groundedcoach.verifier.checks import form_check
from groundedcoach.verifier.outcome import reason_code, to_status
from groundedcoach.verifier.rewrite import RewriteAttempt, build_facts, unknown_numbers
from groundedcoach.verifier.rules_verifier import ClaimVerdict, verify_claim
from groundedcoach.verifier.templates import latin_words, template_for, topic_id

FinalStatus = Literal["verified", "rewritten", "undecidable"]
RewriteFn = Callable[[dict, ClaimVerdict, dict], Awaitable[RewriteAttempt]]

VERIFIED_BY = "verifier"
# 語言模型只能改句子（規則代號、證據、視角由程式填），改寫後再查只換 text。所以只有「錯在文字本身」
# 的查核項改寫得好：C1 次數、C2 講到看不到的項目、C6 稱讚。其他（C3 視角、C4 規則存在、C5 證據、
# C7 門檻、D6b4 交叉查核）改文字也會得到同樣的裁定，不叫語言模型，直接換固定句。
TEXT_FIXABLE_CHECKS = ("count", "unobservable_topic", "praise")
DEFAULT_REWRITE_TIMEOUT_S = 20.0
# 引用的檢查不能講時，verifier.check 寫這個（和 C8 同一張裁定表，原因代碼也同一套）
CITED_CHECK = "cross_model"
_CHECK_ID = re.compile(r"^r(\d+):(.+)$")  # 合約 CheckId：r<第幾下>:<規則代號>


@dataclass(frozen=True)
class VerifierSettings:
    """env.d/D6b3.env。rewrite=False：不叫語言模型，查不過的句子直接換固定句。"""

    rewrite: bool = True
    rewrite_timeout_s: float = DEFAULT_REWRITE_TIMEOUT_S


class VerifierSettingsError(GCError):
    """GC_VERIFIER_* 的值不合法（站把它包成固定說明的 StationError，值不進事件）。"""


def _rewrite_switch(raw: str | None) -> bool:
    value = (raw or "").strip().lower()
    if not value:
        return True
    if value not in ("on", "off"):
        raise VerifierSettingsError(f"GC_VERIFIER_REWRITE 只能是 on 或 off，收到 {raw!r}")
    return value == "on"


def _rewrite_timeout(raw: str | None) -> float:
    if raw is None or not raw.strip():
        return DEFAULT_REWRITE_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        raise VerifierSettingsError(f"GC_VERIFIER_REWRITE_TIMEOUT 要是秒數，收到 {raw!r}") from None
    if not (math.isfinite(value) and value > 0):
        raise VerifierSettingsError(
            f"GC_VERIFIER_REWRITE_TIMEOUT 要是大於 0 的有限秒數，收到 {raw!r}"
        )
    return value


def load_verifier_settings(env: Mapping[str, str] | None = None) -> VerifierSettings:
    """讀 env.d/D6b3.env 的兩個變數；沒設用預設，值不合法丟 VerifierSettingsError（不默默用預設）。"""
    env = os.environ if env is None else env
    return VerifierSettings(
        rewrite=_rewrite_switch(env.get("GC_VERIFIER_REWRITE")),
        rewrite_timeout_s=_rewrite_timeout(env.get("GC_VERIFIER_REWRITE_TIMEOUT")),
    )


@dataclass
class SentenceOutcome:
    """一句的查核經過；查核紀錄（verification log）照這個寫。"""

    sentence_id: str
    status: FinalStatus
    original_text: str
    final_text: str  # 使用者看到的句子（改寫後的句子或固定句）
    section: str | None
    verdict: ClaimVerdict  # 第一次查核
    recheck: ClaimVerdict | None = None  # 改寫後再查
    problem: str | None = None  # undecidable 的原因：llm_timeout、numbers_not_in_facts、<查核項>…
    llm_calls: int = 0

    @property
    def reason_code(self) -> str | None:
        return to_status(self.verdict).reason_code


@dataclass
class VerifyResult:
    report: dict[str, Any]
    outcomes: list[SentenceOutcome]


def _verifier_field(o: SentenceOutcome) -> dict[str, Any]:
    v = o.verdict
    if o.status == "verified":
        return {
            "status": "verified",
            "inner_verdict": v.verdict,
            "check": v.check,
            "reason": None,
            "reason_code": None,
            "original_text": None,
        }
    reason = v.detail if o.problem is None else f"{v.detail}; rewrite failed: {o.problem}"
    return {
        "status": o.status,
        "inner_verdict": v.verdict,
        "check": v.check,
        "reason": reason,
        "reason_code": reason_code(v),
        "original_text": o.original_text if o.status == "rewritten" else None,
    }


def _fixable_by_text(verdict: ClaimVerdict) -> bool:
    """改寫只換 text：C2 命中的是 joint 欄（程式填的）時，改文字永遠過不了。
    C2 先看 joint 再看 text，detail 以命中的欄位開頭（checks/c2_unobservable.py）。"""
    if verdict.check not in TEXT_FIXABLE_CHECKS:
        return False
    return not (verdict.check == "unobservable_topic" and verdict.detail.startswith("joint "))


def _cited_checks(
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
    claim: dict, session: dict, rules: ExerciseRules, judge_results: Any = None
) -> ClaimVerdict:
    """一句的裁定：規則式查核（C1–Cn），過了再看引用的檢查能不能講。"""
    verdict = verify_claim(claim, session, rules, judge_results=judge_results)
    return _cited_checks(claim, verdict, session, rules, judge_results)


async def _settle(
    claim: dict,
    verdict: ClaimVerdict,
    session: dict,
    rules: ExerciseRules,
    rewriter: RewriteFn | None,
    judge_results: Any,
    lang: str = "en",
) -> SentenceOutcome:
    sid = str(claim.get("id") or "")
    original = str(claim.get("text") or "")
    base: dict[str, Any] = {
        "sentence_id": sid,
        "original_text": original,
        "section": claim.get("section"),
        "verdict": verdict,
    }
    if to_status(verdict).status == "verified":
        return SentenceOutcome(status="verified", final_text=original, **base)
    facts: dict[str, Any] = {}
    if not _fixable_by_text(verdict):
        attempt = RewriteAttempt(None, "not_fixable_by_text", 0)
    elif rewriter is None:
        attempt = RewriteAttempt(None, "rewrite_off", 0)
    else:
        facts = build_facts(claim, session, rules)
        attempt = await rewriter(claim, verdict, facts)
    problem: str | None = attempt.problem
    recheck: ClaimVerdict | None = None
    if attempt.text is not None:
        bad = unknown_numbers(attempt.text, facts)
        foreign = latin_words(attempt.text) if lang == "zh" else []
        if bad:
            problem = f"numbers_not_in_facts {', '.join(bad)}"
        elif foreign:
            problem = f"not_in_report_language {foreign[0]}"
        else:
            recheck = check_claim({**claim, "text": attempt.text}, session, rules, judge_results)
            if recheck.verdict != "supported":
                problem = f"recheck {recheck.check} {recheck.verdict}"
    if attempt.text is not None and problem is None:
        return SentenceOutcome(
            status="rewritten",
            final_text=attempt.text,
            recheck=recheck,
            llm_calls=attempt.llm_calls,
            **base,
        )
    topic = topic_id(claim, reason_code(verdict))
    view = (session.get("summary") or {}).get("dominant_view")
    return SentenceOutcome(
        status="undecidable",
        final_text=template_for(reason_code(verdict), topic=topic, view=view, lang=lang),
        recheck=recheck,
        problem=problem,
        llm_calls=attempt.llm_calls,
        **base,
    )


def _fixed_overview(claim: dict[str, Any], text: str, *, taken: set[str]) -> dict[str, Any]:
    """概況句改不好時，概況段要指的新句：原句的欄位、新 id、固定句，證據清空。"""
    base = f"{claim.get('id') or 'overview'}_undecidable"
    new_id, n = base, 2
    while new_id in taken:
        new_id, n = f"{base}_{n}", n + 1
    fixed = copy.deepcopy(claim)
    fixed.update(id=new_id, text=text, evidence=[], check_ids=[], keyframes=[])
    return fixed


def _drop_refs(report: dict[str, Any], sections: dict[str, Any], sid: str, template: str) -> None:
    """句子拿掉後，sections 不再指到它；下一組建議被拿掉時，next_set_tip 換成固定句。"""
    if isinstance(sections.get("to_fix"), list):
        sections["to_fix"] = [x for x in sections["to_fix"] if x != sid]
    if sections.get("did_well") == sid:
        sections["did_well"] = None
    nxt = sections.get("next_set")
    if isinstance(nxt, dict) and nxt.get("sentence_id") == sid:
        nxt["sentence_id"] = None
        nxt["focus_rule_id"] = None
        if "next_set_tip" in report:
            report["next_set_tip"] = template


async def verify_report(
    report: dict[str, Any],
    session: dict,
    rules: ExerciseRules,
    *,
    rewriter: RewriteFn | None,
    judge_results: Any = None,
) -> VerifyResult:
    """回一份新的報告（不改傳進來的 report）與每句的經過。"""
    out = copy.deepcopy(report)
    lang = "zh" if out.get("lang") == "zh" else "en"  # 固定句照報告的語言
    claims: list[dict] = list(out.get("claims") or [])
    verdicts = [check_claim(c, session, rules, judge_results) for c in claims]
    outcomes = list(
        await asyncio.gather(
            *(
                _settle(c, v, session, rules, rewriter, judge_results, lang)
                for c, v in zip(claims, verdicts, strict=True)
            )
        )
    )
    raw_sections = out.get("sections")
    sections: dict[str, Any] = raw_sections if isinstance(raw_sections, dict) else {}
    overview_id = (sections.get("overview") or {}).get("sentence_id")
    kept: list[dict] = []
    removed: list[dict] = list(out.get("removed") or [])
    all_ids = {str(c.get("id")) for c in claims + removed}
    cannot_judge: list[dict] = list(out.get("cannot_judge") or [])
    for claim, o in zip(claims, outcomes, strict=True):
        claim["verifier"] = _verifier_field(o)
        if o.status != "undecidable":
            claim["text"] = o.final_text
            kept.append(claim)
            continue
        removed.append(claim)  # 原句整句留在 removed（text 不改），不顯示
        entry = {"topic": topic_id(claim, o.reason_code or ""), "reason": o.final_text}
        if entry not in cannot_judge:
            cannot_judge.append(entry)
        if o.sentence_id == overview_id:
            # 概況段合約必填：改指一句新 id 的固定句（removed 與 claims 的 id 不能重複）
            fixed = _fixed_overview(claim, o.final_text, taken=all_ids)
            all_ids.add(fixed["id"])
            kept.append(fixed)
            sections["overview"]["sentence_id"] = fixed["id"]
            continue
        _drop_refs(out, sections, o.sentence_id, o.final_text)
    out["claims"] = kept
    out["removed"] = removed
    out["cannot_judge"] = cannot_judge
    # 合約（contracts/src/report.ts）：summary、next_set_tip 照抄查核過的概況句、下一組句。
    # Coach 草稿照抄的是還沒查核的原句，這裡跟著換成最後的句子（改寫後的句子或固定句）。
    final_text = {c.get("id"): c.get("text") for c in kept}
    overview_now = (sections.get("overview") or {}).get("sentence_id")
    if overview_now in final_text:
        out["summary"] = final_text[overview_now]
    next_now = (sections.get("next_set") or {}).get("sentence_id")
    if next_now in final_text:
        out["next_set_tip"] = final_text[next_now]
    raw_meta = out.get("meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    meta["verified_by"] = VERIFIED_BY
    out["meta"] = meta
    return VerifyResult(report=out, outcomes=outcomes)


# ---- 查核紀錄（runs/verification_log.csv，19 欄沿用期中）----

ERROR_TYPE_OF_CODE = {
    "count_contradicted": "counting_error",
    "evidence_below_threshold": "logic_error",
    "evidence_crosses_threshold": "logic_error",
    "praise_contradicted": "logic_error",
    "rule_model_disagree": "logic_error",
}
SEVERITY_OF_VERDICT = {"contradicted": "high", "unsupported": "medium", "unobservable": "low"}


def vlog_rows(
    outcomes: list[SentenceOutcome],
    *,
    job_id: str,
    session_id: str | None,
    exercise: str | None,
    view: str | None,
    system_version: str,
    prompt_ref: str,
    evidence_file: str,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """不是 verified 的句子各一列；verified 的不寫。"""
    day = (today or date.today()).isoformat()
    rows = []
    for o in outcomes:
        if o.status == "verified":
            continue
        code = o.reason_code or f"{o.verdict.check}_{o.verdict.verdict}"
        fix = "rewrite_once" if o.status == "rewritten" else f"template:{code}"
        rows.append(
            {
                "log_id": f"{job_id}-{o.sentence_id}",
                "date": day,
                "system_version": system_version,
                "mode": "system2",
                "test_case": job_id,
                "input_source": session_id or "unknown",
                "exercise": exercise or "unknown",
                "view": view or "unknown",
                "prompt_ref": prompt_ref,
                "llm_output_verbatim": o.original_text,
                "claim": o.final_text,
                "ground_truth": o.verdict.detail,
                "verdict": o.verdict.verdict,
                "error_type": ERROR_TYPE_OF_CODE.get(code, "hallucination"),
                "severity": SEVERITY_OF_VERDICT.get(o.verdict.verdict, "medium"),
                "root_cause": code if o.problem is None else f"{code}; {o.problem}",
                "planned_fix": fix,
                "status_after_fix": o.status,
                "evidence_file": evidence_file,
            }
        )
    return rows
