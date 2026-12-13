"""X18：每一下即時問決策模型：直接呼叫和經 MCP 的延遲、花費，以及和規則一致嗎（ROY-781）。

用法、輸出、怎麼重跑：見同資料夾 README.md。
金鑰照 groundedcoach.config 的規則讀（OPENROUTER_API_KEY；GC_ENV_FILE 指的環境檔），只由程式讀、只放進
Authorization 標頭；不印出來。寫進 raw/ 的每個檔都先確認內容裡沒有金鑰。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError, MissingAPIKey
from groundedcoach.judge import service
from groundedcoach.judge.models import ProviderAnswer, ProviderReply
from groundedcoach.judge.providers import openrouter
from groundedcoach.judge.settings import JudgeSettings
from groundedcoach.standards.loader import load_standards

HERE = Path(__file__).resolve().parent
EXERCISE = "bicep_curl"
# 別名 → OpenRouter model id。gpt 不在正式程式的 openrouter.MODELS 裡，執行時才補進去（見 register_gpt）
MODELS = {
    "gemini": "google/gemini-decision-1",
    "jev": "typesafe/jev-1.14",
    "clef": "cloudflare/clef-flash",
    "gpt": "openai/gpt-6-luna-decisions",
}
# 每 token 的價格（USD）：公開 models API（output_modalities=decisions）2026-12-13 讀；只拿來事先估算
PRICE_PER_TOKEN = {"gemini": 1.0e-7, "jev": 4.2e-8, "clef": 3.8e-8, "gpt": 1.0e-7}
# 估算用的輸入 token：文字與題目 1000＋每張圖 1500（X1a：1 張圖＋4 題，gemini 1415）。故意估高
EST_TEXT_TOKENS, EST_IMAGE_TOKENS = 1000, 1500
ROLE_SETS = {1: ("bottom",), 3: ("bottom", "mid", "top")}  # 1 張＝GC_KEYFRAME_STRATEGY=bottom 那張
PATHS = ("direct", "mcp")
TIMEOUT_S = 10.0  # 同正式預設 GC_JUDGE_TIMEOUT_S
MAX_REPS = 10
TLS_URL = (
    "https://openrouter.ai/api/v1/models/typesafe/jev-1.14-20261014/endpoints"  # 公開、不用金鑰
)
KEY_RE = re.compile(r"sk-or-[A-Za-z0-9_-]{8,}")
# 這些設定若在環境檔裡有值，會讓量測偏離正式預設：執行前拿掉（只記名字，不記值）
DROP_ENV = (
    "GC_MCP_SERVERS_DIR",
    "GC_EXERCISES_DIR",
    "GC_JUDGE_YES_MIN",
    "GC_JUDGE_NO_MAX",
    "GC_JUDGE_VISIBLE_MIN",
    "GC_JUDGE_FAKE_SCRIPT",
    "GC_JUDGE_OPENROUTER_MODEL",
    "GC_XCHECK_HIGH",
    "GC_XCHECK_LOW",
    "GC_KEYFRAME_STRATEGY",
    "GC_KEYFRAME_MAX_SIDE",
)


# ---------- 小工具（有單元測試） ----------


def p50(xs: Sequence[float]) -> float | None:
    return statistics.median(xs) if xs else None


def p90(xs: Sequence[float]) -> float | None:
    """inclusive 內插的第 90 百分位；1 筆時就是那一筆。"""
    if not xs:
        return None
    if len(xs) == 1:
        return float(xs[0])
    return statistics.quantiles(xs, n=10, method="inclusive")[8]


def estimate_cost(models: Sequence[str], frames: Sequence[int], reps: int, paths: int) -> float:
    """事先估的總花費上限（USD）：每家 × 每種張數 × 每下 × 每條路。"""
    total = 0.0
    for m in models:
        for n in frames:
            tokens = EST_TEXT_TOKENS + EST_IMAGE_TOKENS * n
            total += tokens * PRICE_PER_TOKEN[m] * reps * paths
    return total


def leaks(text: str, key: str | None) -> bool:
    return bool(key and key in text) or bool(KEY_RE.search(text))


def write_safe(path: Path, text: str, key: str | None) -> bool:
    """寫檔；內容有金鑰就改寫成一行說明，回 True（呼叫端要以結束碼 3 結束）。"""
    leaked = leaks(text, key)
    if leaked:
        text = json.dumps({"error": "content contained the API key; redacted"})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return leaked


def fmt_s(ms: float | None) -> str:
    return "TBD" if ms is None else f"{ms / 1000:.2f}"


def usd(x: float | None) -> str:
    return "TBD" if x is None else f"{x:.8f}"


def pair_order(i: int) -> tuple[str, ...]:
    """第 i 組（同一下、同張數、同一家）先打哪條路：輪流，避免永遠同一條先打。"""
    return PATHS if i % 2 == 0 else PATHS[::-1]


def entry_numbers(entry: dict | None) -> dict[str, Any]:
    """快取紀錄（judge cache 的一個檔）→ HTTP 狀態、input token、費用、供應商、實際模型。"""
    entry = entry if isinstance(entry, dict) else {}
    resp = entry.get("response") if isinstance(entry.get("response"), dict) else {}
    usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
    cost, tokens = usage.get("cost"), usage.get("input_tokens")
    num = (int, float)
    return {
        "http_status": entry.get("status"),
        "input_tokens": tokens
        if isinstance(tokens, int) and not isinstance(tokens, bool)
        else None,
        "cost_usd": float(cost) if isinstance(cost, num) and not isinstance(cost, bool) else None,
        "provider": resp.get("provider") if isinstance(resp.get("provider"), str) else None,
        "served_model": resp.get("model") if isinstance(resp.get("model"), str) else None,
    }


def compact(rows: list[dict] | None) -> list[dict] | None:
    keys = (
        "rep",
        "question_id",
        "kind",
        "choice",
        "probabilities",
        "verdict",
        "judgeable",
        "reason",
    )
    return None if rows is None else [{k: r.get(k) for k in keys} for r in rows]


# ---------- 和規則比 ----------


def mapped_rules(questions) -> dict[str, str]:
    """問到的題目裡，對到規則的：規則 id → 題號。"""
    return {q.maps_to_rule: q.question_id for q in questions if q.maps_to_rule}


def compare(session: dict, rules_obj, rows_by_rep: dict[int, list[dict] | None], mapped: dict):
    """每一下 × 每條規則跑 C8 的 cross_check；回（每條規則的狀態計數, 每一列）。

    rows_by_rep：這一下的 judge_result 清單；呼叫失敗是 None（當成沒有模型結果）。
    """
    from groundedcoach.verifier import arbitration
    from groundedcoach.verifier.settings import load_xcheck_settings

    xs = load_xcheck_settings()
    per_rule: dict[str, Counter] = {fc["id"]: Counter() for fc in rules_obj.form_checks}
    cases = []
    for rep in sorted(rows_by_rep):
        rows = rows_by_rep[rep] or []
        for fc in rules_obj.form_checks:
            cc = arbitration.cross_check(rep, fc, session, rules_obj, rows, xs)
            per_rule[fc["id"]][cc.status] += 1
            cases.append(
                {
                    "rep": rep,
                    "rule": fc["id"],
                    "question_id": mapped.get(fc["id"]),
                    "rule_state": cc.rule.state,
                    "model_state": cc.model.state,
                    "status": cc.status,
                    "p_yes": cc.model.p_yes,
                    "choice": cc.model.choice,
                    "call_failed": rows_by_rep[rep] is None,
                }
            )
    return per_rule, cases


def agreement_numbers(cases: list[dict], mapped: dict) -> dict[str, Any]:
    """只看「規則量得到（有旗標／沒旗標）而且有對應題目」的列。

    一致＝cross_check 的 agree；不一致＝disagree；模型沒把握＝rule_only；模型看不到＝not_visible；
    呼叫失敗或沒答＝no_model_result。strict＝一致／全部可比；decided＝一致／（一致＋不一致）。
    """
    comp = [
        c for c in cases if c["rule"] in mapped and c["rule_state"] in ("flagged", "not_flagged")
    ]
    n = Counter(c["status"] for c in comp)
    agree, disagree = n["agree"], n["disagree"]
    return {
        "comparable": len(comp),
        "agree": agree,
        "disagree": disagree,
        "model_uncertain": n["rule_only"],
        "model_cannot_see": n["not_visible"],
        "no_model_result": n["no_model_result"],
        "strict": agree / len(comp) if comp else None,
        "decided": agree / (agree + disagree) if agree + disagree else None,
        "not_agree": [
            {k: c[k] for k in ("rep", "rule", "rule_state", "model_state", "status", "p_yes")}
            for c in comp
            if c["status"] != "agree"
        ],
    }


# ---------- 設定、資料 ----------


def load_api_key(env_file: str | None) -> str:
    if env_file:
        path = Path(env_file).expanduser()
        if not path.is_file():
            raise GCError("--env-file 指到的檔不存在")
        load_dotenv(path, override=False)
    key = (load_settings().api_key or "").strip()
    if not key:
        raise MissingAPIKey("找不到 OPENROUTER_API_KEY：用 GC_ENV_FILE 或 --env-file 指到環境檔")
    return key


def configure_env(runs_dir: Path, cache_dir: Path) -> list[str]:
    """量測用的設定：快取 refresh（一定打 API、照樣存原始回應）、不備援、不重試。回拿掉的變數名。"""
    dropped = [n for n in os.environ if n.startswith("GC_MCP_REMOTE_") or n in DROP_ENV]
    for n in dropped:
        os.environ.pop(n)
    os.environ.update(
        {
            "GC_RUNS_DIR": str(runs_dir),
            "GC_JUDGE_PROVIDER": "openrouter",
            "GC_JUDGE_CACHE": "refresh",
            "GC_JUDGE_CACHE_DIR": str(cache_dir),
            "GC_JUDGE_OPENROUTER_FALLBACK": "none",
            "GC_JUDGE_OPENROUTER_RETRIES": "0",
            "GC_JUDGE_OPENROUTER_PINS": "clef=cloudflare",
            "GC_JUDGE_TIMEOUT_S": str(TIMEOUT_S),
        }
    )
    return sorted(dropped)


def register_gpt() -> None:
    """正式程式只認 gemini｜jev｜clef；實驗在這個程序裡補上 gpt（不改 src/）。"""
    openrouter.MODELS.setdefault("gpt", MODELS["gpt"])


def analyze(video: Path, runs_dir: Path) -> str:
    """用正式 CLI（gc analyze）分析影片，session 與關鍵幀寫進 runs_dir；回 session_id。"""
    skip = {"OPENROUTER_API_KEY", "GC_POSE_MODEL", *DROP_ENV}  # 姿勢與關鍵幀一律用正式預設
    env = {k: v for k, v in os.environ.items() if k not in skip}
    env |= {
        "GC_RUNS_DIR": str(runs_dir),
        "GC_ENV_FILE": os.devnull,
        "GC_POSE_BACKEND": "mediapipe",
        "GC_MEDIAPIPE_MODEL": "full",
    }
    cmd = [sys.executable, "-m", "groundedcoach.cli", "analyze", str(video)]
    r = subprocess.run(
        [*cmd, "--exercise", EXERCISE, "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    if r.returncode != 0:
        tail = (r.stderr.strip().splitlines() or ["(no stderr)"])[-1]
        raise GCError(f"gc analyze 結束碼 {r.returncode}：{tail}")
    return json.loads(r.stdout)["session_id"]


def load_session(runs_dir: Path, sid: str) -> dict:
    path = runs_dir / "sessions" / f"{sid}.json"
    if not path.is_file():
        raise GCError(f"找不到 session：{sid}")
    return json.loads(path.read_text("utf-8"))


def rep_keyframes(session: dict) -> dict[int, dict[str, str]]:
    out: dict[int, dict[str, str]] = defaultdict(dict)
    for k in session.get("keyframes") or []:
        out[k["rep"]][k["role"]] = k["id"]
    return dict(out)


def keyframe_ids(session: dict, rep: int, n: int) -> list[str]:
    """照正式流程的順序（40_judge.keyframes_by_rep＝session.keyframes 的順序：bottom、mid、top）。"""
    roles = ROLE_SETS[n]
    return [k["id"] for k in session["keyframes"] if k["rep"] == rep and k["role"] in roles]


def asked_questions(session: dict, rep: int, bank) -> tuple[list, list]:
    """和 service.ask_rep 一樣：可見性題一律問、判斷題全問，再拿掉這一下的角度不適用的題目。"""
    vis, form = service._select_questions(bank, EXERCISE, None)
    view = service._rep_view(session, rep)

    def ok(q) -> bool:
        return view is None or view in q.applicable_views

    return [q for q in vis if ok(q)], [q for q in form if ok(q)]


def decision_rows(d, rep: int, vis: list, form: list, used: list[str], js: JudgeSettings):
    """直接呼叫的 Decision → 和 judge_ask_rep 同格式的 judge_result（換算照 OpenRouterProvider＋service）。"""
    if not d.judgeable:
        reason = "timeout" if d.reason == "timeout" else "provider_error"
        rows = [
            service._blank(rep, q, service._kind(q), reason, used, float(d.latency_ms), None)
            for q in vis + form
        ]
        return [r.to_dict() for r in rows], reason
    by_id = {q.question_id: q for q in vis + form}
    answers = {
        qid: ProviderAnswer(openrouter._option_probs(by_id[qid], a), raw_confidence=a.confidence)
        for qid, a in d.answers.items()
        if a.judgeable and a.probabilities
    }
    reply = ProviderReply(answers=answers, model=d.served_model or d.model, cost_usd=d.cost_usd)
    results, outcome = service._judge(rep, vis, form, reply, js, used, float(d.latency_ms))
    return [r.to_dict() for r in results], outcome


def new_run_dir(base: Path) -> Path:
    for n in range(1, 100):
        d = base if n == 1 else base.with_name(f"{base.name}-{n}")
        try:
            d.mkdir(parents=True)
            return d
        except FileExistsError:
            continue
    raise GCError(f"{base.name} 開頭的資料夾太多了")


def git_commit() -> str:
    def git(*args: str) -> str:
        r = subprocess.run(["git", "-C", str(HERE), *args], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else ""

    sha = git("rev-parse", "--short", "HEAD") or "unknown"
    return sha + ("+dirty" if git("status", "--porcelain") else "")


def machine_label() -> str:
    if sys.platform == "darwin":
        r = subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True, text=True)
        return f"{r.stdout.strip()} macOS {platform.mac_ver()[0]} {platform.machine()}".strip()
    return f"{platform.system()} {platform.release()} {platform.machine()}"


# ---------- 量測 ----------


@dataclass
class Ctx:
    session: dict
    sid: str
    runs_dir: Path
    cache_dir: Path
    out: Path
    key: str
    job_id: str
    models: list[str]
    frames: list[int]
    reps: list[int]
    max_cost: float
    transport: Any = None  # 測試用：直接那條路的 httpx transport
    leaked: bool = False
    total_cost: float = 0.0
    stopped: str | None = None
    calls: list[dict] = field(default_factory=list)
    warmup: list[dict] = field(default_factory=list)


def _cache_files(cache_dir: Path) -> set[Path]:
    return set(cache_dir.rglob("*.json")) if cache_dir.is_dir() else set()


def _read_entry(path: Path | None) -> tuple[dict | None, str | None]:
    if path is None or not path.is_file():
        return None, None
    text = path.read_text("utf-8")
    try:
        return json.loads(text), text
    except ValueError:
        return None, text


async def call_direct(ctx: Ctx, alias: str, rep: int, ids: list[str], vis, form):
    frames = service._resolve_frames(ctx.session, ctx.runs_dir, rep, ids)
    context = service._context(EXERCISE, rep, frames)
    settings = openrouter.OpenRouterSettings(
        model=alias,
        fallback=None,
        timeout_s=TIMEOUT_S,
        retries=0,
        pins={"clef": "cloudflare"},
        cache_mode="refresh",
        cache_dir=ctx.cache_dir,
    )
    judge = openrouter.OpenRouterJudge(settings, transport=ctx.transport)
    t0 = time.perf_counter()
    d = await judge.ask([f.path for f in frames], context, vis + form, model=alias)
    wall = (time.perf_counter() - t0) * 1000
    js = JudgeSettings(runs_dir=ctx.runs_dir)
    rows, outcome = decision_rows(d, rep, vis, form, ids, js)
    entry_path = Path(d.cache_path) if d.cache_path else None
    return {
        "wall_ms": round(wall, 1),
        "inner_ms": float(d.latency_ms),
        "ok": d.judgeable,
        "reason": d.reason,
        "outcome": outcome,
        "rows": rows,
        "entry_path": entry_path,
    }


async def call_mcp(ctx: Ctx, client, alias: str, rep: int, ids: list[str]):
    from groundedcoach.agents.runner import tool_data

    os.environ["GC_JUDGE_OPENROUTER_MODEL"] = alias  # judge_ask_rep 每次呼叫都重讀設定
    before = _cache_files(ctx.cache_dir)
    args = {"session_id": ctx.sid, "exercise": EXERCISE, "rep": rep, "keyframe_ids": ids}
    t0 = time.perf_counter()
    try:
        res = await client.call_tool("judge_ask_rep", args, meta={"job_id": ctx.job_id})
        rows, err = tool_data(res), None
    except Exception as e:  # noqa: BLE001 — 工具丟錯也照記，不中斷整個實驗
        rows, err = None, type(e).__name__
    wall = (time.perf_counter() - t0) * 1000
    new = sorted(_cache_files(ctx.cache_dir) - before)
    inner = rows[0].get("latency_ms") if rows else None
    reasons = {r.get("reason") for r in rows or [] if not r.get("judgeable")}
    # 呼叫本身失敗（逾時、provider 出錯）才算失敗；個別題目機率不合格（bad_response）照樣算有回答
    failed = rows is None or any(r.get("reason") in ("timeout", "provider_error") for r in rows)
    return {
        "wall_ms": round(wall, 1),
        "inner_ms": inner,
        "ok": not failed,
        "reason": err or (",".join(sorted(x for x in reasons if x)) or None),
        "outcome": None,
        "rows": rows,
        "entry_path": new[-1] if new else None,
    }


async def warmup_phase(ctx: Ctx, bank) -> None:
    """每家先直接打 1 次（第一下、1 張），不算進統計：第一次呼叫含 import、DNS 與供應商冷啟動。

    即時使用時後端程序一直開著、每幾秒問一次，量的是暖的狀態。花費照算進總額。
    """
    rep = ctx.reps[0]
    vis, form = asked_questions(ctx.session, rep, bank)
    ids = keyframe_ids(ctx.session, rep, 1)
    for alias in ctx.models:
        r = await call_direct(ctx, alias, rep, ids, vis, form)
        entry, _text = _read_entry(r["entry_path"])
        nums = entry_numbers(entry)
        ctx.total_cost += nums["cost_usd"] or 0.0
        ctx.warmup.append({"model": alias, "wall_ms": r["wall_ms"], "ok": r["ok"], **nums})
        print(f"warmup model={alias} wall_ms={r['wall_ms']} status={nums['http_status']}")


async def real_phase(ctx: Ctx, client, bank) -> None:
    i = 0
    for rep in ctx.reps:
        vis, form = asked_questions(ctx.session, rep, bank)
        for n in ctx.frames:
            ids = keyframe_ids(ctx.session, rep, n)
            for alias in ctx.models:
                for order, path in enumerate(pair_order(i)):
                    if ctx.total_cost >= ctx.max_cost:
                        ctx.stopped = "budget"
                        return
                    if path == "direct":
                        r = await call_direct(ctx, alias, rep, ids, vis, form)
                    else:
                        r = await call_mcp(ctx, client, alias, rep, ids)
                    entry, text = _read_entry(r["entry_path"])
                    nums = entry_numbers(entry)
                    idx = len(ctx.calls) + 1
                    resp_name = None
                    if text is not None:
                        resp_name = f"responses/{idx:04d}_{path}_{alias}_{n}f_rep{rep}.json"
                        ctx.leaked |= write_safe(ctx.out / resp_name, text, ctx.key)
                    call = {
                        "call": idx,
                        "pair": i,
                        "order": order,
                        "path": path,
                        "model": alias,
                        "frames": n,
                        "rep": rep,
                        "keyframe_ids": ids,
                        "wall_ms": r["wall_ms"],
                        "inner_ms": r["inner_ms"],
                        "ok": r["ok"],
                        "reason": r["reason"],
                        **nums,
                        "response_file": resp_name,
                        "results": compact(r["rows"]),
                    }
                    ctx.calls.append(call)
                    ctx.total_cost += nums["cost_usd"] or 0.0
                    print(
                        f"call={idx} path={path} model={alias} frames={n} rep={rep}"
                        f" ok={int(r['ok'])} wall_ms={r['wall_ms']} inner_ms={r['inner_ms']}"
                        f" status={nums['http_status']} tokens={nums['input_tokens']}"
                        f" cost_usd={usd(nums['cost_usd'])} provider={nums['provider']}",
                        flush=True,
                    )
                    if nums["http_status"] == 200 and nums["cost_usd"] is None:
                        ctx.stopped = "no_cost"  # 花費算不出來，上限就擋不住
                        return
                i += 1


async def fake_overhead(ctx: Ctx, client, n: int) -> dict:
    """假模型（不連網、不花錢）：同一下各打 n 次 service.ask_rep 與經 MCP 的 judge_ask_rep。

    兩者的差＝MCP 這一層（記憶體內連線、稽核一列）多出來的時間；service 本身的開銷（讀 session、
    題庫、寫呼叫紀錄）兩邊都有。前面各先打 1 次暖身，不算。
    """
    from groundedcoach.agents.runner import tool_data

    rep = ctx.reps[0]
    ids = keyframe_ids(ctx.session, rep, 3)
    args = {"session_id": ctx.sid, "exercise": EXERCISE, "rep": rep, "keyframe_ids": ids}
    meta = {"job_id": f"{ctx.job_id}-fake"}
    saved = os.environ["GC_JUDGE_PROVIDER"]
    os.environ["GC_JUDGE_PROVIDER"] = "fake"
    svc, mcp = [], []
    try:
        await service.ask_rep(ctx.sid, EXERCISE, rep, ids)
        tool_data(await client.call_tool("judge_ask_rep", args, meta=meta))
        for _ in range(n):
            t0 = time.perf_counter()
            await service.ask_rep(ctx.sid, EXERCISE, rep, ids)
            svc.append(round((time.perf_counter() - t0) * 1000, 2))
            t0 = time.perf_counter()
            tool_data(await client.call_tool("judge_ask_rep", args, meta=meta))
            mcp.append(round((time.perf_counter() - t0) * 1000, 2))
    finally:
        os.environ["GC_JUDGE_PROVIDER"] = saved
    return {"rep": rep, "keyframe_ids": ids, "n": n, "service_ms": svc, "mcp_ms": mcp}


async def verifier_timing(ctx: Ctx, client, rules_obj, rows_by_rep: dict, iters: int) -> dict:
    """每一下跑一次 verifier 要多久：程序內的逐下檢查清單（D6b5＋C8），和經 MCP 的 verifier_check_claim。"""
    from groundedcoach.agents.runner import tool_data
    from groundedcoach.verifier.rep_checks import build_rep_checks

    by_rep = {r["rep"]: r for r in ctx.session["reps"]}
    inproc, mcp = [], []
    verdicts, errors = Counter(), Counter()
    for _ in range(iters):
        for rep in ctx.reps:
            one = dict(ctx.session)
            one["reps"] = [by_rep[rep]]
            one["keyframes"] = [k for k in ctx.session["keyframes"] if k["rep"] == rep]
            t0 = time.perf_counter()
            build_rep_checks(one, rules_obj, {rep: rows_by_rep.get(rep) or []})
            inproc.append(round((time.perf_counter() - t0) * 1000, 3))
            args = {
                "session_id": ctx.sid,
                "claim_text": f"Rep {rep}: keep the torso still while curling.",
                "claim_type": "form",
                "rule_id": "trunk_swing",
                "evidence": [
                    {
                        "rep": rep,
                        "field": "trunk_swing_deg",
                        "value": by_rep[rep]["trunk_swing_deg"],
                    }
                ],
            }
            t0 = time.perf_counter()
            try:
                got = tool_data(
                    await client.call_tool(
                        "verifier_check_claim", args, meta={"job_id": f"{ctx.job_id}-verifier"}
                    )
                )
                verdicts[str(got.get("verdict"))] += 1
            except Exception as e:  # noqa: BLE001 — 計時照記，錯誤另外數
                errors[type(e).__name__] += 1
            mcp.append(round((time.perf_counter() - t0) * 1000, 3))
    return {
        "iters": iters,
        "rep_checks_inprocess_ms": inproc,
        "check_claim_mcp_ms": mcp,
        "check_claim_verdicts": dict(verdicts),
        "check_claim_errors": dict(errors),
    }


async def tls_probe(n: int) -> dict:
    """公開端點（不用金鑰）：每次新開連線 vs 同一條連線重用，差不多就是 DNS＋TCP＋TLS 的時間。"""
    fresh, reused, status = [], [], Counter()
    for _ in range(n):
        async with httpx.AsyncClient(timeout=10) as c:
            t0 = time.perf_counter()
            r = await c.get(TLS_URL)
            fresh.append(round((time.perf_counter() - t0) * 1000, 1))
            status[r.status_code] += 1
    async with httpx.AsyncClient(timeout=10) as c:
        await c.get(TLS_URL)
        for _ in range(n):
            t0 = time.perf_counter()
            r = await c.get(TLS_URL)
            reused.append(round((time.perf_counter() - t0) * 1000, 1))
            status[r.status_code] += 1
    return {"url": TLS_URL, "fresh_ms": fresh, "reused_ms": reused, "status": dict(status)}


# ---------- 結果表 ----------


def latency_rows(calls: list[dict]) -> list[str]:
    head = [
        "| Path | Model | Frames | OK | p50 (s) | p90 (s) | min–max (s) | Input tokens (median)"
        " | Cost per call, median (USD) | Subtotal (USD) | Provider |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for c in calls:
        groups[(c["path"], c["model"], c["frames"])].append(c)
    rows = []
    for (path, model, n), cs in sorted(groups.items()):
        ok = [c for c in cs if c["ok"]]
        walls = [c["wall_ms"] for c in ok]
        toks = [c["input_tokens"] for c in cs if c["input_tokens"] is not None]
        costs = [c["cost_usd"] for c in cs if c["cost_usd"] is not None]
        prov = Counter(c["provider"] or "—" for c in cs)
        cells = [
            path,
            model,
            str(n),
            f"{len(ok)}/{len(cs)}",
            fmt_s(p50(walls)),
            fmt_s(p90(walls)),
            f"{fmt_s(min(walls))}–{fmt_s(max(walls))}" if walls else "TBD",
            str(int(statistics.median(toks))) if toks else "TBD",
            usd(statistics.median(costs)) if costs else "TBD",
            usd(sum(costs)),
            ", ".join(f"{p}×{k}" for p, k in prov.most_common()),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return head + rows


def overhead_rows(calls: list[dict]) -> list[str]:
    """同一下、同張數、同一家：經 MCP 減直接（兩次真的 API 呼叫）；和 MCP 那次自己拆出的開銷。"""
    head = [
        "| Model | Frames | Pairs | MCP − direct, p50 (ms) | MCP − direct, p90 (ms)"
        " | MCP wall − inner model call, p50 (ms) | same, p90 (ms) |",
        "|---|---|---|---|---|---|---|",
    ]
    by: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for c in calls:
        if c["ok"]:
            by[(c["model"], c["frames"], c["rep"])][c["path"]] = c
    diffs: dict[tuple, list[float]] = defaultdict(list)
    inner: dict[tuple, list[float]] = defaultdict(list)
    for (model, n, _rep), d in by.items():
        if "direct" in d and "mcp" in d:
            diffs[(model, n)].append(d["mcp"]["wall_ms"] - d["direct"]["wall_ms"])
        if "mcp" in d and d["mcp"]["inner_ms"] is not None:
            inner[(model, n)].append(d["mcp"]["wall_ms"] - d["mcp"]["inner_ms"])
    rows = []
    for key in sorted(set(diffs) | set(inner)):
        ds, ins = diffs.get(key, []), inner.get(key, [])

        def f(x: float | None) -> str:
            return "TBD" if x is None else f"{x:.1f}"

        cells = [
            key[0],
            str(key[1]),
            str(len(ds)),
            f(p50(ds)),
            f(p90(ds)),
            f(p50(ins)),
            f(p90(ins)),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return head + rows


def agreement_rows(agree: dict[str, dict]) -> list[str]:
    head = [
        "| Path | Model | Frames | Comparable (rep × rule) | Agree | Disagree | Model uncertain"
        " | Model cannot see | No model result | Agree / comparable | Agree / decided |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    rows = []
    for label, a in agree.items():
        path, model, n = label.split("|")

        def pct(x: float | None) -> str:
            return "TBD" if x is None else f"{x:.0%}"

        cells = [
            path,
            model,
            n,
            str(a["comparable"]),
            str(a["agree"]),
            str(a["disagree"]),
            str(a["model_uncertain"]),
            str(a["model_cannot_see"]),
            str(a["no_model_result"]),
            pct(a["strict"]),
            pct(a["decided"]),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    return head + rows


def stats_line(name: str, xs: list[float]) -> str:
    if not xs:
        return f"- {name}: TBD"
    return (
        f"- {name}: n={len(xs)}, p50 {p50(xs):.2f} ms, p90 {p90(xs):.2f} ms, max {max(xs):.2f} ms"
    )


# ---------- 主程式 ----------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--video", type=Path, help="CC BY 範例片；用正式 CLI 分析出 session 與關鍵幀")
    src.add_argument("--session-id", help="改用 <work-dir>/runs 裡已有的 session（不再分析）")
    ap.add_argument("--work-dir", type=Path, required=True, help="暫存資料夾（mktemp -d 建的）")
    ap.add_argument("--models", default=",".join(MODELS), help="逗號分隔：gemini,jev,clef,gpt")
    ap.add_argument("--frames", default="1,3", help="每下送幾張：1、3 或 1,3")
    ap.add_argument("--max-reps", type=int, default=MAX_REPS, help="最多問幾下（1–30）")
    ap.add_argument("--env-file", help="再載入這個環境檔（不覆蓋已有的環境變數）")
    ap.add_argument("--max-cost-usd", type=float, default=0.08, help="累計花費到這裡就停（> 0）")
    ap.add_argument("--fake-n", type=int, default=30, help="假模型量 MCP 開銷的次數")
    ap.add_argument("--verifier-iters", type=int, default=3, help="verifier 計時：每下跑幾輪")
    ap.add_argument("--tls-n", type=int, default=5, help="連線開銷量幾次；0＝不量（離線）")
    ap.add_argument("--warmup", type=int, choices=(0, 1), default=1, help="每家先暖身 1 次")
    ap.add_argument("--raw-dir", type=Path, default=HERE / "raw")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None, *, transport: Any = None) -> int:
    args = parse_args(argv)
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    try:
        frames = sorted({int(x) for x in args.frames.split(",") if x.strip()})
    except ValueError:
        frames = []
    try:
        if not models or set(models) - set(MODELS) or len(set(models)) != len(models):
            raise GCError(f"--models 只能是 {','.join(MODELS)} 裡的、不重複")
        if not frames or set(frames) - set(ROLE_SETS):
            raise GCError("--frames 只能是 1、3 或 1,3")
        if not 1 <= args.max_reps <= 30:
            raise GCError("--max-reps 要在 1–30")
        if not (math.isfinite(args.max_cost_usd) and args.max_cost_usd > 0):
            raise GCError("--max-cost-usd 要是大於 0 的有限數字")
        est = estimate_cost(models, frames, args.max_reps, len(PATHS))
        print(f"X18: estimated cost ≤ {est:.4f} USD (cap {args.max_cost_usd})", flush=True)
        if est > args.max_cost_usd:
            raise GCError("估算花費超過上限：減少 --models、--frames 或 --max-reps")
        key = load_api_key(args.env_file)
        work = args.work_dir.expanduser().resolve()
        runs_dir, cache_dir = work / "runs", work / "judge_cache"
        if args.video is not None:
            if work.exists() and any(work.iterdir()):
                raise GCError("--work-dir 要是空的（分析結果會寫進去）")
            runs_dir.mkdir(parents=True, exist_ok=True)
            sid = analyze(args.video.expanduser().resolve(), runs_dir)
            video_sha = hashlib.sha256(args.video.read_bytes()).hexdigest()
            video_name = args.video.name
        else:
            sid, video_sha, video_name = args.session_id, None, None
        session = load_session(runs_dir, sid)
        if session.get("exercise") != EXERCISE:
            raise GCError(f"session 的動作不是 {EXERCISE}")
    except (GCError, subprocess.TimeoutExpired) as e:
        print(f"run.py: {e}", file=sys.stderr)
        return 2

    dropped = configure_env(runs_dir, cache_dir)
    register_gpt()
    from fastmcp import Client

    from groundedcoach.counting.calibration import rules_for_session
    from groundedcoach.counting.rules import load_exercise
    from groundedcoach.mcp.main import build_main

    exercises_dir = load_settings().exercises_dir
    bank = load_standards(EXERCISE, exercises_dir).questions
    rules_obj = rules_for_session(load_exercise(EXERCISE, exercises_dir), session, exercises_dir)
    counted = [r["rep"] for r in session["reps"] if r.get("counted") is not False]
    kfs = rep_keyframes(session)
    reps = [r for r in counted if set(kfs.get(r, {})) >= set(ROLE_SETS[3])][: args.max_reps]
    if not reps:
        print("run.py: session 裡沒有帶齊 bottom、mid、top 關鍵幀的下", file=sys.stderr)
        return 2
    started = datetime.now().astimezone()
    out = new_run_dir(args.raw_dir / started.strftime("%Y%m%dT%H%M%S"))
    machine, commit = machine_label(), git_commit()
    ctx = Ctx(
        session=session,
        sid=sid,
        runs_dir=runs_dir,
        cache_dir=cache_dir,
        out=out,
        key=key,
        job_id=f"x18-{started:%Y%m%dT%H%M%S}",
        models=models,
        frames=frames,
        reps=reps,
        max_cost=args.max_cost_usd,
        transport=transport,
    )
    print(f"X18: session={sid} reps={reps} machine={machine} commit={commit}", flush=True)
    main_server = build_main()

    async def run_all() -> dict:
        extra: dict[str, Any] = {}
        async with Client(main_server) as client:
            extra["tls"] = await tls_probe(args.tls_n) if args.tls_n > 0 else None
            extra["fake"] = await fake_overhead(ctx, client, args.fake_n)
            if args.warmup:
                await warmup_phase(ctx, bank)
            await real_phase(ctx, client, bank)
            # verifier 計時用的模型結果：經 MCP、張數最多的那組裡最先問到的那一家（沒有就空的）
            mcp_calls = sorted(
                (c for c in ctx.calls if c["path"] == "mcp" and c["ok"]),
                key=lambda c: (-c["frames"], c["call"]),
            )
            pick = (mcp_calls[0]["model"], mcp_calls[0]["frames"]) if mcp_calls else None
            sample = {
                c["rep"]: c["results"] for c in mcp_calls if (c["model"], c["frames"]) == pick
            }
            extra["verifier"] = await verifier_timing(
                ctx, client, rules_obj, sample, args.verifier_iters
            )
            extra["verifier"]["judge_results_from"] = pick
        return extra

    extra = asyncio.run(run_all())

    # ---- 和規則比（每條路 × 每家 × 張數）----
    vis_form = asked_questions(session, reps[0], bank) if reps else ([], [])
    mapped = mapped_rules(vis_form[0] + vis_form[1])
    agree: dict[str, dict] = {}
    detail: dict[str, Any] = {}
    for path in PATHS:
        for model in models:
            for n in frames:
                cs = [
                    c
                    for c in ctx.calls
                    if c["path"] == path and c["model"] == model and c["frames"] == n
                ]
                if not cs:
                    continue
                rows_by_rep = {c["rep"]: (c["results"] if c["ok"] else None) for c in cs}
                per_rule, cases = compare(session, rules_obj, rows_by_rep, mapped)
                label = f"{path}|{model}|{n}"
                agree[label] = agreement_numbers(cases, mapped)
                detail[label] = {
                    "per_rule": {k: dict(v) for k, v in per_rule.items()},
                    "cases": cases,
                }

    # ---- 寫檔 ----
    leaked = ctx.leaked
    lines = "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in ctx.calls)
    leaked |= write_safe(out / "calls.jsonl", lines, key)
    for name in ("mcp_audit.jsonl", "judge_calls.jsonl"):
        src = runs_dir / name
        if src.is_file():
            leaked |= write_safe(out / name, src.read_text("utf-8"), key)
    agree_doc = {"mapped_rules": mapped, "summary": agree, "detail": detail}
    leaked |= write_safe(out / "agreement.json", json.dumps(agree_doc, indent=1), key)
    leaked |= write_safe(out / "timing.json", json.dumps(extra, indent=1), key)
    warm = "".join(json.dumps(w, ensure_ascii=False) + "\n" for w in ctx.warmup)
    leaked |= write_safe(out / "warmup.jsonl", warm, key)
    rule_states = {
        r["rep"]: {c["rule_id"]: c["status"] for c in r.get("rule_checks") or []}
        for r in session["reps"]
    }
    meta = {
        "started_at": started.isoformat(timespec="seconds"),
        "machine": machine,
        "commit": commit,
        "python": platform.python_version(),
        "video": {"name": video_name, "sha256": video_sha},
        "session": {
            "session_id": sid,
            "summary": session.get("summary"),
            "model": session.get("model"),
            "rule_checks": rule_states,
            "keyframes": [
                {k: kf.get(k) for k in ("id", "rep", "role", "t_sec", "w", "h", "sha256")}
                for kf in session.get("keyframes") or []
            ],
        },
        "questions": [q.question_id for q in vis_form[0] + vis_form[1]],
        "models": {m: MODELS[m] for m in models},
        "frames": {n: list(ROLE_SETS[n]) for n in frames},
        "settings": {
            "timeout_s": TIMEOUT_S,
            "retries": 0,
            "fallback": None,
            "pins": {"clef": "cloudflare"},
            "cache": "refresh",
            "mcp": "in-memory fastmcp.Client(build_main()), same as agents/runner.open_mcp",
        },
        "env_dropped": dropped,
        "job_id": ctx.job_id,
        "total_cost_usd": ctx.total_cost,
        "stopped": ctx.stopped,
        "estimated_cost_usd": est,
    }
    leaked |= write_safe(out / "meta.json", json.dumps(meta, ensure_ascii=False, indent=1), key)

    fake, ver, tls = extra["fake"], extra["verifier"], extra["tls"]
    summary = [
        f"# X18 run {started:%Y-%m-%d %H:%M %z} · {machine} · {commit}",
        "",
        "## Latency and cost per call (wall clock around the call)",
        "",
        *latency_rows(ctx.calls),
        "",
        "## MCP overhead with the real models",
        "",
        *overhead_rows(ctx.calls),
        "",
        "## MCP overhead with the fake model (no network)",
        "",
        stats_line("service.ask_rep direct", fake["service_ms"]),
        stats_line("judge_ask_rep over MCP", fake["mcp_ms"]),
        "",
        "## Verifier per rep",
        "",
        stats_line("build_rep_checks for one rep (in process)", ver["rep_checks_inprocess_ms"]),
        stats_line("verifier_check_claim over MCP", ver["check_claim_mcp_ms"]),
        "",
        "## Connection setup (public endpoint, no key)",
        "",
        stats_line("new connection per request", tls["fresh_ms"]) if tls else "- not measured",
        stats_line("reused connection", tls["reused_ms"]) if tls else "",
        "",
        "## Agreement with the backend rules (C8 cross_check)",
        "",
        *agreement_rows(agree),
        "",
        f"total_cost_usd={usd(ctx.total_cost)} calls={len(ctx.calls)} stopped={ctx.stopped}",
        "",
    ]
    text = "\n".join(summary)
    leaked |= write_safe(out / "summary.md", text, key)
    print(text)
    rel = os.path.relpath(out, Path.cwd())
    print(f"raw={rel}", flush=True)
    if leaked:
        print("run.py: 有檔案內容含金鑰（已遮蔽）", file=sys.stderr)
        return 3
    n_ok = sum(c["ok"] for c in ctx.calls)
    want = len(reps) * len(frames) * len(models) * len(PATHS)
    print(f"X18: {n_ok}/{want} calls ok; total_cost_usd={usd(ctx.total_cost)}")
    return 0 if n_ok == want and ctx.stopped is None else 1


if __name__ == "__main__":
    sys.exit(main())
