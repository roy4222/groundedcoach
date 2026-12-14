"""60 Verifier（D6b3）：Coach 草稿（ctx.report）逐句查核，不過就改寫一次，再不過就寫「無法判斷」。

- 輸入：ctx.report（50 Coach 寫的草稿，合約 C1 步驟 2 的 Report 形狀）；session 優先用
  ctx.data["session"]，沒有就經唯讀 MCP 呼叫 `session_get_session`；規則用 ctx.data["rules"]，
  沒有就讀動作外掛資料夾的 rules.json（GC_EXERCISES_DIR），門檻換成 session.model.pose 那個後端的
  （calibration.json 的 by_backend，ROY-714；verifier.rep_checks.report_rules，和 50 Coach、62 逐下
  檢查同一個函式，ROY-790／773）。決策模型結果放 ctx.data["judge_results"]。
- 查核（ROY-788）：每一句（含改寫後再查）經 ctx.mcp_readonly 呼叫 `verifier_check_claim`，帶這句的
  欄位、段落、引用的檢查和決策模型的結果（judge_rows 攤平），session 用 session 檔的代號
  （session.session_id；即時模式和這個工作的代號不同）。裁定和程序內直接呼叫 check_claim 的一樣。
  MCP 呼叫失敗（逾時、工具錯誤、沒連上）⇒ 站失敗、工作失敗，和取 session 失敗一樣；不會有沒查過
  的句子出去。回來的裁定不是四值之一 ⇒ StationError(bad_verdict)。
- 裁定以 session 檔為準（ROY-790）：工具自己讀 runs/sessions/<代號>.json、自己算規則，站內改寫的
  事實、查核紀錄用上面那份 session、規則。查第一句前先比：整份 session 內容不同（同代號、值或欄位
  不同也算）⇒ StationError(session_mismatch)；規則不同（例：ctx 放了別的 ExerciseRules、工作的動作
  和 session 的不同）⇒ StationError(rules_mismatch)。讀不到檔交給工具報（tool_error）。
- 改寫：提示詞經 ctx.mcp_readonly 取 `verifier_rewrite`；語言模型 client 用 ctx.data["llm_client"]
  （測試放假的；放 None＝沒有語言模型），沒放就建預設的（X16 的 achat_json，金鑰由程式自己載入）。
- 輸出：ctx.report 換成查核後的報告（meta.verified_by＝verifier）；ctx.data["verifier_outcomes"]、
  ctx.data["grounding"]；不是 verified 的句子各寫一列 runs/verification_log.csv（mode＝system2）。
- 守門：出站時建議根據率不是 100% ⇒ StationError(grounding_below_100)，這個工作失敗。
- ctx.report 是空的（沒有 Coach 草稿）⇒ 跳過；有報告卻沒有 claims 清單 ⇒ StationError(no_draft)。
- 逾時：`session_get_session` 帶 timeout＝MCP_TIMEOUT_S（逾時記 timeout，站失敗）；改寫一句（取提示詞＋
  語言模型）共用 GC_VERIFIER_REWRITE_TIMEOUT。取提示詞的 McpCaller.get_prompt 沒有 timeout 參數（D1d），
  逾時是 Rewriter 自己用 wait_for 截斷的，mcp_call 事件會記成 cancelled，那句改用固定句。
- 錯誤訊息不帶路徑與設定值：設定不合法、找不到動作規則、查核紀錄寫不進去，各包成固定說明的
  StationError，細節只進本機 log。
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from groundedcoach.agents.base import JobContext, ReadOnlyMcpCaller, Station, StationError
from groundedcoach.agents.runner import tool_data
from groundedcoach.agents.verifier_agent import (
    CheckFn,
    VerifierSettingsError,
    load_verifier_settings,
    verify_report,
    vlog_rows,
)
from groundedcoach.config import load_settings
from groundedcoach.counting.calibration import rules_for_session
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.session import read_session
from groundedcoach.errors import GCError
from groundedcoach.verifier.grounding import grounding
from groundedcoach.verifier.judge_results import judge_rows
from groundedcoach.verifier.outcome import STATUS_OF_VERDICT
from groundedcoach.verifier.rep_checks import report_rules
from groundedcoach.verifier.rewrite import REWRITE_PROMPT, Rewriter
from groundedcoach.verifier.rules_verifier import ClaimVerdict
from groundedcoach.verifier.vlog import append_row

logger = logging.getLogger(__name__)

VLOG_NAME = "verification_log.csv"
MCP_TIMEOUT_S = 10.0  # 唯讀 MCP 工具（session_get_session、verifier_check_claim）一次最多等幾秒
CHECK_TOOL = "verifier_check_claim"
_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_\-]+$")  # 同 mcp/servers/verifier.py：工具只讀這種代號的檔


def _structured(result: Any) -> Any:
    sc = getattr(result, "structured_content", None)
    if isinstance(sc, dict):
        return sc["result"] if set(sc) == {"result"} else sc
    return getattr(result, "data", None)


async def _session(ctx: JobContext) -> dict:
    session = ctx.data.get("session")
    if isinstance(session, dict):
        return session
    if ctx.mcp_readonly is None or not ctx.session_id:
        raise StationError("no_session", "no session in ctx.data and no MCP session_id to fetch it")
    res = await ctx.mcp_readonly.call_tool(
        "session_get_session", {"session_id": ctx.session_id}, timeout=MCP_TIMEOUT_S
    )
    session = _structured(res)
    if not isinstance(session, dict) or "summary" not in session:
        raise StationError("bad_session", "session_get_session did not return a session")
    return session


def _rules(ctx: JobContext, session: dict) -> ExerciseRules:
    rules = ctx.data.get("rules")
    if isinstance(rules, ExerciseRules):
        return rules
    exercise = ctx.exercise or session.get("exercise")
    if not exercise:
        raise StationError("no_exercise", "job has no exercise")
    exercises_dir = load_settings().exercises_dir
    try:
        # ROY-714：門檻換成這份 session 的姿勢後端那組（calibration.json 的 by_backend）；
        # 和 50 Coach、62 逐下檢查同一個函式（ROY-790／773）
        return report_rules(load_exercise(str(exercise), exercises_dir), session, exercises_dir)
    except GCError as exc:
        # 訊息帶規則資料夾的路徑：事件裡只放代碼與固定說明，細節進本機 log
        logger.warning("verify: %s", exc)
        raise StationError("unknown_exercise", "exercise rules could not be loaded") from exc


def _same_as_check_tool(file_id: str, session: dict, rules: ExerciseRules) -> None:
    """站內的 session、規則和 verifier_check_claim 讀到的不是同一份 ⇒ StationError（ROY-790）。

    工具讀 <runs>/sessions/<file_id>.json、規則用 rules_for_session(load_exercise(檔裡的動作), 檔)；
    這裡照同樣的路徑、同樣的函式算一次（agents 不能 import mcp.servers）。比整份 session（JSON 解析後
    的值）而不只比代號：同代號、內容不同也擋。正常流程 ctx 那份就是 session 檔（30 站 vision_analyze_set
    的回傳＝寫檔那份；即時模式 40 站經 session_get_session 讀檔），各站都不改它。
    讀不到檔、算不出規則：不在這裡擋，第一次查核的工具呼叫會報 tool_error（和以前一樣）。
    """
    if not _FILE_ID_RE.match(file_id):
        return
    settings = load_settings()
    try:
        on_file = read_session(settings.runs_dir / "sessions" / f"{file_id}.json")
    except (GCError, OSError, UnicodeDecodeError):
        return
    if not isinstance(on_file, dict) or "exercise" not in on_file:
        return
    if session != on_file:
        keys = sorted(k for k in set(session) | set(on_file) if session.get(k) != on_file.get(k))
        logger.warning("verify: ctx session differs from the session file in %s", keys)
        raise StationError(
            "session_mismatch", "the session in ctx is not the session file the check tool reads"
        )
    try:
        exercises_dir = settings.exercises_dir
        tool_rules = rules_for_session(
            load_exercise(on_file["exercise"], exercises_dir), on_file, exercises_dir
        )
    except GCError:
        return
    if rules != tool_rules:
        raise StationError("rules_mismatch", "the rules are not the ones the check tool uses")


def _mcp_checker(mcp: ReadOnlyMcpCaller, session_id: str, judge_results: Any) -> CheckFn:
    """一句 → 經 MCP 的 verifier_check_claim 拿裁定。claim_id 用這句自己的 id（工具固定回 mcp）。"""
    rows = None if judge_results is None else judge_rows(judge_results)

    async def check(claim: dict) -> ClaimVerdict:
        args = {
            "session_id": session_id,
            "claim_text": str(claim.get("text") or ""),
            "claim_type": claim.get("type"),
            "evidence": claim.get("evidence") or [],
            "rule_id": claim.get("rule_id"),
            "joint": claim.get("joint"),
            "section": claim.get("section"),
            "check_ids": list(claim.get("check_ids") or []),
            "judge_results": rows,
        }
        out = tool_data(await mcp.call_tool(CHECK_TOOL, args, timeout=MCP_TIMEOUT_S))
        if (
            not isinstance(out, dict)
            or out.get("verdict") not in STATUS_OF_VERDICT
            or not isinstance(out.get("check"), str)
            or not isinstance(out.get("detail"), str)
        ):
            raise StationError("bad_verdict", f"{CHECK_TOOL} did not return a verdict")
        code = out.get("reason_code")
        return ClaimVerdict(
            str(claim.get("id") or ""),
            out["verdict"],
            out["check"],
            out["detail"],
            code if isinstance(code, str) else None,
        )

    return check


def _append_rows(path: Path, rows: list[dict]) -> None:
    for row in rows:
        append_row(path, row)


def _default_client() -> Any:
    """預設的語言模型 client；建不起來（例：沒有金鑰）就回 None，錯句直接走固定句。"""
    try:
        from groundedcoach.llm.client import make_client

        return make_client(load_settings(), fake=False)
    except Exception:
        logger.warning("建不起改寫用的語言模型 client，查不過的句子直接換固定句", exc_info=True)
        return None


class VerifyStation(Station):
    name = "verify"
    display_name = "Verify"
    required = True

    def skip_if(self, ctx: JobContext) -> bool:
        """Coach 完全沒寫報告（ctx.report 是空的）就跳過：沒有句子，就沒有錯句會出去。"""
        return not ctx.report

    async def run(self, ctx: JobContext) -> None:
        if not isinstance(ctx.report.get("claims"), list):
            raise StationError("no_draft", "coach draft (ctx.report.claims) is missing")
        try:
            settings = load_verifier_settings()
        except VerifierSettingsError as exc:
            logger.warning("verify: %s", exc)
            raise StationError(
                "bad_verifier_setting", "a GC_VERIFIER_* setting is invalid"
            ) from exc
        session = await _session(ctx)
        rules = _rules(ctx, session)
        if ctx.mcp_readonly is None:
            raise StationError("mcp_unavailable", "MCP client is not connected")
        # 經 MCP 查要用 session 檔的代號：即時模式的 session 是別的工作做的（options.start_from_session）
        file_id = session.get("session_id") or ctx.session_id
        if not isinstance(file_id, str) or not file_id:
            raise StationError("no_session", "session has no session_id to check against")
        _same_as_check_tool(file_id, session, rules)
        checker = _mcp_checker(ctx.mcp_readonly, file_id, ctx.data.get("judge_results"))
        rewriter = None
        if settings.rewrite:
            client = ctx.data["llm_client"] if "llm_client" in ctx.data else _default_client()
            if not hasattr(client, "achat_json"):
                logger.warning(
                    "沒有改寫用的語言模型 client（例：沒有金鑰）：查不過的句子直接換固定句"
                )
            rewriter = Rewriter(
                ctx.mcp_readonly,
                client,
                session_id=ctx.session_id,
                lang=ctx.lang,
                timeout_s=settings.rewrite_timeout_s,
            )
        result = await verify_report(
            ctx.report,
            session,
            rules,
            rewriter=rewriter,
            judge_results=ctx.data.get("judge_results"),
            checker=checker,
        )
        ctx.report.clear()
        ctx.report.update(result.report)
        ctx.data["verifier_outcomes"] = result.outcomes

        gc = load_settings()
        session_id = ctx.session_id or session.get("session_id") or "unknown"
        rows = vlog_rows(
            result.outcomes,
            job_id=ctx.job_id,
            session_id=session_id,
            exercise=rules.exercise,
            view=(session.get("summary") or {}).get("dominant_view"),
            system_version=f"system2/{rules.exercise}@{rules.rules_version}",
            prompt_ref=REWRITE_PROMPT,
            # 裁定照的是這份 session 的表（counting/session.py 寫在 <runs>/sessions/<id>.json）
            evidence_file=f"sessions/{session_id}.json",
        )
        try:
            # 寫檔要拿檔案鎖（鎖不到會等），放到執行緒裡做，不卡住事件迴圈
            await asyncio.to_thread(_append_rows, gc.runs_dir / VLOG_NAME, rows)
        except (GCError, OSError) as exc:
            logger.warning("verify: %s", exc)
            raise StationError("vlog_write_failed", "could not write the verification log") from exc

        g = grounding(ctx.report)
        ctx.data["grounding"] = g
        if not g.ok:
            raise StationError(
                "grounding_below_100",
                f"grounded {g.n_grounded}/{g.n_total}; ungrounded {', '.join(g.ungrounded)}",
            )


station = VerifyStation()
