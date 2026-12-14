"""一個工作的完整流程紀錄（ROY-787，合約 McpCalls）：給 GET /api/jobs/{job_id}/mcp/calls。

把幾份紀錄對到同一個工作、依時間排好：
- 每次 MCP 呼叫：稽核檔 runs/mcp_audit.jsonl（audit.job_calls，參數只回鍵名）；
  開始時間用這個工作的進度事件（毫秒）對，對不到才用稽核的秒數。
- 決策模型：runs/judge_calls.jsonl 裡這個 session 的列（每題的回答與機率）。
- 語言模型：runs/llm_calls.jsonl 裡這個 session 的列（不給提示詞、模型回的原文）。
- Verifier：報告的 claims（放行）與 removed（擋下）；經 MCP 的次數照稽核算（ROY-788 前是 0）。
不回 user_id；讀不出來的行跳過，不讓整個端點失敗。

即時那組（ROY-781，build_live）：job_id 是 web-<set_key>，不是工作（job store 裡沒有），用稽核檔的列：
每一下兩列（judge_ask_live_rep、verifier_check_rep），全部算一個步驟 live_rep（即時每一下），
時間從這組第一次呼叫開始算（稽核只到秒，t_ms 是約略值）。沒有報告、進度事件；決策模型的紀錄讀
judge_calls.jsonl 裡 session_id＝web-<set_key> 的列（ROY-792）；語言模型的紀錄不讀（llm 是空的）。

不屬於任何工作的呼叫（ROY-789，build_other）：job_id 是保留字 other（工作是 job_…、即時那組是 web-<uuid>，
不會撞），只有稽核檔裡 job_id 是 null 的列（例：設定頁存 Profile 的 profile_save），最近 OTHER_LIMIT 列、
最新的在前（seq 1 是最新的）。這些列可能跨好幾天，沒有「從哪裡開始算」：t_ms、started_at 是 null，
畫面直接用每列的 ts 顯示本地時間。沒有這種列回 calls 空陣列（頁面顯示空狀態），不是 404。
resource 的名字是完整 URI，可能帶識別碼（遠端讀 user://profile/<user_id>）：other 頁換回主 server 掛的名字
（命名表 contracts/mcp/*.json 的 mounted_uri，例 user://profile/{user_id}）；對不上的只留 scheme 和 namespace。
一般工作、即時那組照舊回稽核記的 URI。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.judge.call_log import FILENAME as JUDGE_FILE
from groundedcoach.mcp.middleware.audit import AUDIT_FILE, NAMESPACES, job_calls, unassigned_calls

LLM_FILE = "llm_calls.jsonl"
PASSED_STATUSES = ("verified", "rewritten")
LIVE_STEP = "live_rep"  # 即時那組每一列的 step_id（即時每一下）
OTHER_ID = "other"  # 不屬於任何工作的呼叫（ROY-789）；前端 /agent-log/other
OTHER_LIMIT = 50  # other 最多回最近幾列
MASK = "{?}"  # 對不上掛載名字的 resource，識別碼可能在的那幾段換成這個
_URI_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://([^/?#]*)([^?#]*)")
# web- 加標準格式的 UUID（8-4-4-4-12，大小寫都收）；live_reps 存的 set_key 就是這個格式（小寫）
_LIVE_RE = re.compile(
    r"web-([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


def _parse_ts(value: Any) -> datetime | None:
    """ISO 時間 → aware datetime；沒有時區的（稽核檔）當 UTC。不是時間回 None。"""
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime) -> str:
    """UTC、帶 Z；有毫秒才寫毫秒（稽核只到秒的保持只到秒）。"""
    dt = dt.astimezone(timezone.utc)
    spec = "milliseconds" if dt.microsecond else "seconds"
    return dt.isoformat(timespec=spec).replace("+00:00", "Z")


def _num(value: Any) -> float | None:
    return (
        float(value)
        if isinstance(value, int | float) and not isinstance(value, bool) and value >= 0
        else None
    )


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _rows(path: Path, needle: str):
    """jsonl 裡含 needle 的物件列（先用字串篩）；檔案不存在＝沒有，壞掉的行跳過。"""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        if needle not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


def _name_matches(event_name: Any, audit_name: str) -> bool:
    """進度事件的名字可能是樣板（gc://standards/rules/{exercise}），稽核記的是實際的 URI。"""
    if not isinstance(event_name, str):
        return False
    if event_name == audit_name:
        return True
    pattern = re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(event_name))
    return pattern != re.escape(event_name) and re.fullmatch(pattern, audit_name) is not None


def _start_of(status: dict) -> datetime | None:
    """工作從什麼時候算起：第一站的開始時間；沒有站就用建立時間。"""
    for stage in status.get("stages") or []:
        dt = _parse_ts(stage.get("started_at")) if isinstance(stage, dict) else None
        if dt:
            return dt
    return _parse_ts(status.get("created_at"))


def _timed_calls(calls: list[dict], events: list[dict], t0: datetime | None) -> list[dict]:
    """補上 t_ms（開始距工作開始幾毫秒）與 step_id（哪一站呼叫的）。

    進度事件的 mcp_call 和稽核列都照結束的先後寫：照順序往前對，名字和種類對得上才算（最多往後看 5 則，
    中間有沒進稽核的呼叫也不會整串錯開）。對到的用事件的毫秒結束時間減 client 量的耗時；
    對不到的用稽核的秒數減 MCP 記的耗時。負的（秒數截掉的誤差）當 0。
    """
    mcp_events = [e for e in events if isinstance(e, dict) and e.get("phase") == "mcp_call"]
    j = 0
    out = []
    for call in calls:
        match = None
        for k in range(j, min(j + 5, len(mcp_events))):
            ev = mcp_events[k]
            if ev.get("kind") == call["kind"] and _name_matches(ev.get("name"), call["name"]):
                match, j = ev, k + 1
                break
        end = _parse_ts(match.get("ts")) if match else None
        took = _num(match.get("ms")) if match else None
        if end is None or took is None:
            end, took = _parse_ts(call["ts"]), call["ms"]
        t_ms = None
        if t0 is not None and end is not None:
            t_ms = round(max(0.0, (end - t0).total_seconds() * 1000 - took), 1)
        audit_ts = _parse_ts(call["ts"])
        out.append({
            **call,
            "ts": _iso(audit_ts) if audit_ts else None,
            "t_ms": t_ms,
            "step_id": _str(match.get("step_id")) if match else None,
        })  # fmt: skip
    return [c for c in out if c["ts"] is not None]  # 稽核沒寫時間的列（不該有）不回，合約要時間


def _answers(results: Any) -> list[dict]:
    if isinstance(results, str):
        try:
            results = json.loads(results)
        except ValueError:
            return []
    out = []
    for r in results if isinstance(results, list) else []:
        if not isinstance(r, dict) or not _str(r.get("question_id")):
            continue
        p = r.get("raw_confidence")
        p = (
            float(p)
            if isinstance(p, int | float) and not isinstance(p, bool) and 0 <= p <= 1
            else None
        )
        out.append({
            "question_id": r["question_id"],
            "choice": _str(r.get("choice")),
            "probability": p,
            "judgeable": r.get("judgeable") is True,
        })  # fmt: skip
    return out


def _question_ids(value: Any) -> list[str] | None:
    """寫入端記的這一下實際問模型的題（ROY-798）；不是非空字串的清單（舊紀錄沒有、壞掉）回 None。"""
    if not isinstance(value, list) or not all(_str(q) for q in value):
        return None
    return list(value)


def judge_calls(path: Path, session_id: str) -> list[dict]:
    """judge_calls.jsonl 裡這個 session 的列，照檔案順序（合約 JudgeCall）。

    沒拿到模型回應的那一下（逾時、出錯、回應不是物件、這個視角不問）寫入端記 model＝null：outcome 不是 ok
    就照樣回（model 是 null），畫面才標得出失敗（ROY-795）。沒有 model 又沒有 outcome、或 outcome 是 ok 的列
    （寫入端不會這樣寫）不回。
    question_ids（實際問模型的題，ROY-798）照紀錄回，畫面才分得出「問了沒回」和「這個視角不問」；
    紀錄沒有或壞掉就不給這個鍵（合約裡是 optional），畫面照 outcome 推。
    """
    out = []
    for row in _rows(path, session_id):
        ts, rep = _parse_ts(row.get("ts")), row.get("rep")
        model, outcome = _str(row.get("model")), _str(row.get("outcome"))
        if row.get("session_id") != session_id or ts is None:
            continue
        if model is None and outcome in (None, "ok"):
            continue
        if not isinstance(rep, int) or isinstance(rep, bool) or rep < 1:
            continue
        item = {
            "ts": _iso(ts),
            "rep": rep,
            "model": model,
            "latency_ms": _num(row.get("latency_ms")),
            "cost_usd": _num(row.get("cost_usd")),
            "outcome": outcome or "unknown",
            "error_type": _str(row.get("error_type")),
            "answers": _answers(row.get("results")),
        }
        asked = _question_ids(row.get("question_ids"))
        if asked is not None:
            item["question_ids"] = asked
        out.append(item)
    return out


def llm_calls(path: Path, session_id: str) -> list[dict]:
    """llm_calls.jsonl 裡這個 session 的列（合約 LlmCall）。提示詞、模型回的原文、錯誤訊息一律不回。"""
    out = []
    for row in _rows(path, session_id):
        ts = _parse_ts(row.get("ts"))
        if row.get("session_id") != session_id or ts is None or not _str(row.get("model")):
            continue
        role = _str(row.get("role")) or _str(row.get("mode"))
        schema_ok = row.get("schema_ok")
        out.append({
            "ts": _iso(ts),
            "role": role if role and re.fullmatch(r"[a-z][a-z0-9_]*", role) else None,
            "model": row["model"],
            "latency_ms": _num(row.get("latency_ms")),
            "prompt_tokens": _count(row.get("prompt_tokens")),
            "completion_tokens": _count(row.get("completion_tokens")),
            "cost_usd": _num(row.get("cost_usd")),
            "finish_reason": _str(row.get("finish_reason")),
            "schema_ok": schema_ok if isinstance(schema_ok, bool) else None,
            "ok": row.get("error") in (None, ""),
            "fallback_from": _str(row.get("fallback_from")),
        })  # fmt: skip
    return out


def _sentence(claim: Any, blocked: bool) -> dict | None:
    if (
        not isinstance(claim, dict)
        or not _str(claim.get("id"))
        or not isinstance(claim.get("text"), str)
    ):
        return None
    v = claim.get("verifier") if isinstance(claim.get("verifier"), dict) else {}
    status = v.get("status")
    if status not in ("verified", "rewritten", "undecidable"):
        return None
    if not blocked and status not in PASSED_STATUSES:
        return None  # 查不過換上的固定句：不算放行，也不算擋下
    return {
        "id": claim["id"],
        "text": claim["text"],
        "status": status,
        "check": _str(v.get("check")),
        "reason_code": _str(v.get("reason_code")),
        "rule_id": _str(claim.get("rule_id")),
        "blocked": blocked,
    }


def verifier_summary(report: dict | None, calls: list[dict], stages: list[dict]) -> dict | None:
    """查核結果：放行＝報告 claims 裡 verified／rewritten 的句子；擋下＝removed。沒有報告回 None。"""
    if not isinstance(report, dict):
        return None
    passed = [s for c in report.get("claims") or [] if (s := _sentence(c, blocked=False))]
    blocked = [s for c in report.get("removed") or [] if (s := _sentence(c, blocked=True))]
    reasons = Counter(s["reason_code"] for s in blocked if s["reason_code"])
    verify = next((s for s in stages if s["id"] == "verify"), None)
    return {
        "mcp_calls": sum(1 for c in calls if c["namespace"] == "verifier"),
        "ms": verify["ms"] if verify else None,
        "passed": len(passed),
        "blocked": len(blocked),
        "reasons": [{"reason_code": code, "count": n} for code, n in reasons.items()],
        "sentences": passed + blocked,
    }


def _stages(status: dict) -> list[dict]:
    out = []
    for s in status.get("stages") or []:
        if (
            isinstance(s, dict)
            and isinstance(s.get("id"), str)
            and re.fullmatch(r"[a-z][a-z0-9_]*", s["id"])
        ):
            out.append(
                {"id": s["id"], "state": _str(s.get("state")) or "unknown", "ms": _num(s.get("ms"))}
            )
    return out


def _reps_counted(report: dict | None) -> int | None:
    try:
        return _count(report["sections"]["overview"]["reps_counted"])  # type: ignore[index]
    except (KeyError, TypeError):
        return None


def build(store, job_id: str, status: dict) -> dict:
    """組 McpCalls。store 是 JobStore；status 是這個工作的 JobStatus（呼叫端已確認存在）。"""
    req = store.get_request(job_id)
    session_id = (
        status.get("session_id")
        or (req.session_id if req else None)
        or "s_" + job_id.removeprefix("job_")
    )
    try:
        report = store.report(session_id)
    except ImportError:  # 報告存檔層沒裝：流程紀錄照樣給，查核那段是 null
        report = None
    stages = _stages(status)
    t0 = _start_of(status)
    calls = _timed_calls(
        job_calls(store.runs_dir / AUDIT_FILE, job_id), store.events(job_id) or [], t0
    )
    for i, c in enumerate(calls, 1):
        c["seq"] = i
    exercise = req.exercise if req else None
    return {
        "job_id": job_id,
        "session_id": session_id,
        "exercise": exercise
        if isinstance(exercise, str) and re.fullmatch(r"[a-z][a-z0-9_]*", exercise)
        else None,
        "started_at": _iso(t0) if t0 else None,
        "total_ms": _num(status.get("total_ms")),
        "reps_counted": _reps_counted(report),
        "namespaces": list(NAMESPACES),
        "stages": stages,
        "calls": calls,
        "judge": judge_calls(store.runs_dir / JUDGE_FILE, session_id),
        "llm": llm_calls(store.runs_dir / LLM_FILE, session_id),
        "verifier": verifier_summary(report, calls, stages),
    }


def live_set_id(job_id: str) -> str | None:
    """即時那組的 id（web-<set_key>，ROY-781）→ 稽核檔記的樣子（UUID 換小寫）；不是這種 id 回 None。

    整串比對（fullmatch）：結尾的換行、路徑符號、別的 UUID 寫法（無減號、大括號、urn:）都不算。
    """
    m = _LIVE_RE.fullmatch(job_id) if isinstance(job_id, str) else None
    return f"web-{m.group(1).lower()}" if m else None


def build_live(runs_dir: Path, job_id: str) -> dict | None:
    """即時那組的 McpCalls：稽核檔裡 job_id 是這組的列，加上 judge_calls.jsonl 裡 session_id 是這組的列
    （ROY-792，跟一般工作同一套 judge_calls()）。job_id 要先過 live_set_id；稽核裡沒有列回 None（404）。

    稽核檔只讀一次（同 job_calls）。開始時間＝最早一列的結束時間減它的耗時（稽核只到秒，誤差在 1 秒內）。
    t_ms 因此只是約略值：下一下來得快時，第 2 下的 Judge 可能算得比第 1 下的 Verifier 早。calls 的順序
    （稽核檔順序＝結束先後）才是對的，畫面照 seq 排（ROY-792）。
    """
    calls = job_calls(runs_dir / AUDIT_FILE, job_id)
    starts = [
        ts - timedelta(milliseconds=c["ms"])
        for c in calls
        if (ts := _parse_ts(c["ts"])) is not None
    ]
    t0 = min(starts, default=None)
    calls = _timed_calls(calls, [], t0)
    if not calls:
        return None
    for i, c in enumerate(calls, 1):
        c["seq"], c["step_id"] = i, LIVE_STEP
    return {
        "job_id": job_id,
        "session_id": job_id,  # judge_ask_live_rep 的 session_id 也是 web-<set_key>
        "exercise": None,  # 稽核只給鍵名，不讀參數的值
        "started_at": _iso(t0) if t0 else None,
        "total_ms": None,  # 這組可能還在做，沒有「全程」
        "reps_counted": None,
        "namespaces": list(NAMESPACES),
        "stages": [],
        "calls": calls,
        # judge_ask_live_rep 寫的決策模型紀錄（模型、耗時、花費、每題回答；不回關鍵幀代號與圖）
        "judge": judge_calls(runs_dir / JUDGE_FILE, job_id),
        "llm": [],
        "verifier": None,  # 沒有報告；每一下的查核次數看 calls 裡 namespace 是 verifier 的列
    }


def resource_names(contracts_dir: Path | None = None) -> list[tuple[str, re.Pattern[str]]]:
    """主 server 掛載後的 resource 名字與比對用的 regex：命名表的 mounted_uri（scripts/mcp_names_check.py
    驗過跟主 server 一致）。模板轉 regex 跟進度事件的 resource 名字同一個轉法（agents.base）。
    讀不到命名表回空的（每個 resource 都走遮罩）。
    """
    # 用到才載入（同 api 其他地方載入 agents 的做法）：api 啟動不用先載入 agents、合約命名表
    from groundedcoach.agents.base import _template_pattern
    from groundedcoach.contracts import load_naming_table

    try:
        table = load_naming_table(contracts_dir=contracts_dir)
    except GCError:
        return []
    return [
        (
            e.mounted,
            _template_pattern(e.mounted)
            if e.kind == "template"
            else re.compile(re.escape(e.mounted)),
        )
        for e in table
        if e.kind in ("resource", "template")
    ]


def resource_label(uri: str, namespace: str, names: list[tuple[str, re.Pattern[str]]]) -> str:
    """resource 的 URI → 不帶識別碼的名字：對到掛載的 resource 用它的名字（模板只有參數名）；
    對不到的只留 scheme 和 namespace（第一段是這列的 namespace 才留），後面整段換成 MASK，問號後面不留。
    """
    for name, pattern in names:
        if pattern.fullmatch(uri):
            return name
    m = _URI_RE.match(uri)
    if m is None:
        return MASK
    scheme, first, rest = m.groups()
    if first != namespace:  # 第一段不是 namespace（可能本身就是識別碼）
        return f"{scheme}://{MASK}"
    return f"{scheme}://{first}/{MASK}" if rest.strip("/") else f"{scheme}://{first}"


def build_other(
    runs_dir: Path, limit: int = OTHER_LIMIT, *, contracts_dir: Path | None = None
) -> dict:
    """不屬於任何工作的呼叫的 McpCalls（job_id＝OTHER_ID）：稽核檔裡 job_id 是 null 的最近 limit 列，最新的在前。

    參數只回鍵名（同 job_calls）；resource 的 URI 換成不帶識別碼的名字（resource_label）。
    沒有工作就沒有開始時間、站、報告、模型紀錄。沒有列也回（calls 是空的）。
    """
    calls = []
    names: list[tuple[str, re.Pattern[str]]] | None = None
    for c in unassigned_calls(runs_dir / AUDIT_FILE, limit):
        ts = _parse_ts(c["ts"])
        if ts is None:  # 稽核沒寫時間的列（不該有）不回，合約要時間
            continue
        if c["kind"] == "resource":
            if names is None:
                names = resource_names(contracts_dir)
            c = {**c, "name": resource_label(c["name"], c["namespace"], names)}
        calls.append({**c, "seq": len(calls) + 1, "ts": _iso(ts), "t_ms": None, "step_id": None})
    return {
        "job_id": OTHER_ID,
        "session_id": OTHER_ID,
        "exercise": None,
        "started_at": None,  # 跨好幾天的零散呼叫，沒有「從哪裡開始算」
        "total_ms": None,
        "reps_counted": None,
        "namespaces": list(NAMESPACES),
        "stages": [],
        "calls": calls,
        "judge": [],
        "llm": [],
        "verifier": None,
    }
