"""Verifier 子 server（ROY-683 D6b4 步驟 2）：經 MCP 逐句查核，查核項和直接呼叫的一樣。

掛載後（命名表 contracts/mcp/verifier.json）：
  tool   verifier_check_claim   唯讀；期中 check_claim 的回傳鍵都在，多 status、reason_code
  prompt verifier_rewrite       查核不過時改寫一次的提示詞（D6b3 經 MCP 取）

期中 mcp_server/server.py:89-96 把 rule_id、joint 寫死成 None，所以經 MCP 時「視角看不到」
（C3）和「自編規則」（C4）永遠不會觸發。這裡把它們當參數收下。

- required_view：給「沒有 rule_id、但宣稱需要某個視角」的句子用。rule_id 對得到規則檔時，
  以規則檔的 required_view 為準（C3），這個參數不看。
- session 與規則在同一個程序裡用 Python 函式讀（GC_RUNS_DIR/sessions/<id>.json、
  GC_EXERCISES_DIR），不繞一圈 MCP。門檻依 session.model.pose 換成那個姿勢後端的
  （calibration.json 的 by_backend，ROY-714），和 60 Verify、計次的旗標同一組。
- section、check_ids、judge_results（ROY-788）：上傳分析的 60 Verifier 經這個工具逐句查核，
  帶這句的段落（C7、C8 看方向）、引用的檢查（can_say 守門，ROY-759）和決策模型的結果（C5 的
  judge.<題號>、C8），裁定和程序內直接呼叫 rules_verifier.check_claim 的一樣。三個都不給時和
  之前一樣：C8 只靠規則（docs/verifier/arbitration.md「還沒定的」）。
- 稽核：工具 meta 帶 audit=redact_args，稽核只記參數鍵名（judge_results 是整組的模型結果，
  10 下約 24 KB，原樣記就每一句都記一份；log 頁本來就只顯示鍵名）。

check_rep（ROY-781）→ verifier_check_rep：即時每一下用，session 檔還不存在。收這一下的數據列和
模型結果，回報告 reps[] 的一項（D6b5 的檢查清單，C8 的 cross_check 和報告同一條規則）。
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field, WithJsonSchema

from groundedcoach.config import load_settings
from groundedcoach.counting.calibration import rules_for_session
from groundedcoach.counting.rules import exercise_rules_path, load_exercise
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.verifier.checks import Check, CheckContext
from groundedcoach.verifier.outcome import REASON_CODES, to_status
from groundedcoach.verifier.rep_checks import build_one_rep
from groundedcoach.verifier.rules_verifier import CHECKS
from groundedcoach.verifier.rules_verifier import check_claim as check_one

NAMESPACE = "verifier"
server = FastMCP("verifier")

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")

# evidence 的 schema 照命名表（array of object）；型別錯時自己回一行錯誤，不丟 pydantic 的多行訊息
_EVIDENCE_SCHEMA = {
    "anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}],
    "default": None,
    "description": "這句引用的證據：[{rep, field, value}]",
}
_IDS_SCHEMA = {
    "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}],
    "default": None,
    "description": "這句引用的檢查（r<第幾下>:<規則代號>）；有一條不能講（can_say=false）就不算過",
}
_JUDGE_SCHEMA = {
    "anyOf": [{"type": "array", "items": {"type": "object"}}, {"type": "null"}],
    "default": None,
    "description": "決策模型的 judge_result[]（每列帶 rep）；不給＝只靠規則",
}
CHECK_META = {"audit": "redact_args"}  # 稽核只記參數鍵名（judge_results 很大）
_VIEW_SCHEMA = {
    "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}, {"type": "null"}],
    "default": None,
    "description": '沒有 rule_id 時，這句宣稱需要的視角（例 ["front"]）',
}


def _load_session(session_id: str) -> dict:
    if not _SESSION_ID_RE.match(session_id):
        raise ToolError(f"session not found: {session_id}")
    path = load_settings().runs_dir / "sessions" / f"{session_id}.json"
    if not path.is_file():
        raise ToolError(f"session not found: {session_id}")
    try:  # 錯誤訊息不帶伺服器上的路徑
        session = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise ToolError(f"session {session_id} is not valid JSON") from None
    if not isinstance(session, dict) or not {"exercise", "summary"} <= set(session):
        raise ToolError(f"session {session_id} has no exercise or summary")
    try:
        assert_no_image(session)
    except GCError as e:
        raise ToolError(str(e)) from None
    return session


def _views(required_view: Any) -> list[str]:
    if required_view is None:
        return []
    if isinstance(required_view, str):
        return [required_view]
    if isinstance(required_view, list) and all(isinstance(v, str) for v in required_view):
        return list(required_view)
    raise ToolError(
        f"required_view must be a string or a list of strings, got {type(required_view).__name__}"
    )


def _claim_view_check(view_check: Check) -> Check:
    """C3 的補充：句子沒有 rule_id、但宣稱需要某個視角 ⇒ 用句子的 required_view 比。

    有 rule_id 時不看：對得到規則檔就以規則檔為準（C3），對不到是自編規則（交給 C4）。
    """

    def run(claim: dict, ctx: CheckContext):
        if claim.get("rule_id") is not None:
            return None
        required = claim.get("required_view") or []
        got = ctx.session["summary"].get("dominant_view")
        if required and got not in required:
            return "unobservable", f"claim: required {'/'.join(required)}, got {got}"
        return None

    return replace(view_check, run=run)


def _checks() -> tuple[Check, ...]:
    out: list[Check] = []
    for c in CHECKS:
        out.append(c)
        if c.id == "view":
            out.append(_claim_view_check(c))
    return tuple(out)


def _objects(name: str, value: Any) -> None:
    if value is not None and not (
        isinstance(value, list) and all(isinstance(e, dict) for e in value)
    ):
        raise ToolError(f"{name} must be a list of objects, got {type(value).__name__}")


@server.tool(name="check_claim", annotations={"readOnlyHint": True}, meta=dict(CHECK_META))
def check_claim(
    session_id: str,
    claim_text: str,
    claim_type: str = "form",
    evidence: Annotated[Any, WithJsonSchema(_EVIDENCE_SCHEMA)] = None,
    rule_id: str | None = None,
    joint: str | None = None,
    required_view: Annotated[Any, WithJsonSchema(_VIEW_SCHEMA)] = None,
    section: str | None = None,
    check_ids: Annotated[Any, WithJsonSchema(_IDS_SCHEMA)] = None,
    judge_results: Annotated[Any, WithJsonSchema(_JUDGE_SCHEMA)] = None,
) -> dict:
    """Check one coach claim against a session with every rule-based check in verifier/checks
    (count, view, rule_exists, evidence, threshold, cross_model, ...). Read-only.

    section, check_ids and judge_results are what the report's 60 Verifier sends: with them the
    verdict is the same as calling rules_verifier.check_claim in process.

    Returns claim_id, verdict, check, detail, reason, checks (the midterm keys) plus
    reason_code and status (verified / needs_action).
    """
    _objects("evidence", evidence)
    _objects("judge_results", judge_results)
    if check_ids is not None and not (
        isinstance(check_ids, list) and all(isinstance(c, str) for c in check_ids)
    ):
        raise ToolError(f"check_ids must be a list of strings, got {type(check_ids).__name__}")
    views = _views(required_view)
    session = _load_session(session_id)
    exercises_dir = load_settings().exercises_dir
    try:
        # ROY-714：門檻換成這份 session 的姿勢後端那組，和 60 Verify、計次的旗標同一組
        rules = rules_for_session(
            load_exercise(session["exercise"], exercises_dir), session, exercises_dir
        )
    except GCError as e:
        raise ToolError(f"cannot load rules for session {session_id}: {e}") from None
    claim = {
        "id": "mcp",
        "text": claim_text,
        "type": claim_type,
        "evidence": evidence or [],
        "rule_id": rule_id,
        "joint": joint,
        "required_view": views or None,
        "section": section,
        "check_ids": check_ids or [],
    }
    v = check_one(claim, session, rules, judge_results, checks=_checks())
    s = to_status(v)
    return {
        "claim_id": v.claim_id,
        "verdict": v.verdict,
        "check": v.check,
        "detail": v.detail,
        "reason_code": s.reason_code,
        "reason": v.detail,
        "checks": [v.check],
        "status": s.status,
    }


_EXERCISE_RE = re.compile(r"^[a-z][a-z0-9_]*$")
REP_ROW_MAX_BYTES = 8192  # 一下的數據列（規則逐條判定＋特徵值）；不含影像


@server.tool(name="check_rep", annotations={"readOnlyHint": True})
def check_rep(
    exercise: Annotated[str, Field(description="動作 id，用來找規則檔")],
    rep_row: Annotated[
        dict[str, Any],
        Field(
            description="C1 的一下數據列：rep、view、rule_checks、flags 和特徵值（≤ 8 KB，不含影像）"
        ),
    ],
    judge_results: Annotated[
        list[dict[str, Any]] | None,
        Field(
            description="這一下的 judge_result[]（judge_ask_live_rep 的回傳）；空的或不給＝只靠規則"
        ),
    ] = None,
    pose_backend: Annotated[
        str | None,
        Field(description="姿勢後端（同 session.model.pose），換門檻用；不給＝rules.json 的門檻"),
    ] = None,
) -> dict:
    """Live mode (ROY-781): the D6b5 checklist for one rep, before the session file exists.

    Cross-checks every rule of the rep row against this rep's model answers with the same C8
    table as the report. Returns one item of the report's reps[]: {rep, status, n_issues,
    checks: CheckRow[]}. When rep_row has rule_checks, only those rules are listed. Read-only.
    """
    exercises_dir = load_settings().exercises_dir
    if (
        not isinstance(exercise, str)
        or not _EXERCISE_RE.match(exercise)
        or not exercise_rules_path(exercise, exercises_dir).is_file()
    ):  # 錯誤訊息不帶伺服器上的路徑
        raise ToolError(f"unknown exercise: {exercise!r}")
    try:
        size = len(json.dumps(rep_row, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        raise ToolError("rep_row must be a JSON object") from None
    if size > REP_ROW_MAX_BYTES:
        raise ToolError(f"rep_row is {size} bytes; the limit is {REP_ROW_MAX_BYTES}")
    try:
        rules = load_exercise(exercise, exercises_dir)
        return build_one_rep(
            rep_row, rules, judge_results or [], pose_backend, exercises_dir=exercises_dir
        )
    except GCError as e:
        raise ToolError(str(e)) from None


REWRITE_PROMPT = """\
You are the verifier of a fitness coach. One sentence of the coach's report did not pass the check.
Rewrite it once so that every number, rep and rule in it comes from the allowed facts below.
Do not add any number, rule or body part that is not in the allowed facts.
If the allowed facts cannot support the point, reply with exactly: CANNOT_JUDGE

Sentence: {claim_text}
Reason code: {reason_code} ({reason_text})
Allowed facts:
{allowed_facts}
{session_line}
Reply with the rewritten sentence only."""


@server.prompt(name="rewrite")
def rewrite(
    claim_text: str,
    reason_code: str,
    allowed_facts: str = "",
    session_id: str | None = None,
) -> str:
    """Prompt to rewrite a claim that failed verification, using only the allowed facts.

    allowed_facts is plain text or a JSON list (one fact per item). session_id is optional
    and only quoted for traceability.
    """
    facts = allowed_facts.strip()
    try:
        parsed = json.loads(facts) if facts.startswith("[") else None
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, list):
        facts = "\n".join(
            f"- {f if isinstance(f, str) else json.dumps(f, ensure_ascii=False)}" for f in parsed
        )
    return REWRITE_PROMPT.format(
        claim_text=claim_text,
        reason_code=reason_code,
        reason_text=REASON_CODES.get(reason_code, "see the check detail"),
        allowed_facts=facts or "(none)",
        session_line=f"Session: {session_id}\n" if session_id else "",
    )
