"""X16（ROY-665）報告用 LLM 量測：Qwen 與 DeepSeek 在同一批輸入上各跑 n 次，算格式合格率、延遲、費用。

    GC_ENV_FILE=<環境檔> uv run python experiments/X16_report_llm/run.py --n 1    # 先各打 1 次（raw/probe）
    GC_ENV_FILE=<環境檔> uv run python experiments/X16_report_llm/run.py --n 20   # 正式（raw/main）
    uv run python experiments/X16_report_llm/run.py --from-cache                   # 不打網路，從 raw 重算表

量測直接用 openai SDK（不靠 src 的新 client）。每次呼叫寫一個 raw 檔：請求參數（不含金鑰）、
HTTP 回應原文、延遲。raw 寫檔前過 groundedcoach.llm.call_log 的守門（金鑰字串、data:image）。
不重試、不丟掉不合格的回應：錯誤與不合格都算進分母。
表格（tables.md）只從 raw 算，所以 --from-cache 重算的結果要和 tables.md 一字不差。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
RAW = HERE / "raw"
TABLES = HERE / "tables.md"
SESSIONS_DIR = REPO / "tests" / "fixtures" / "eval" / "sessions"
EXERCISES_DIR = REPO / "src" / "groundedcoach" / "exercises"

QWEN = "qwen/qwen4-35b-a3b"
DEEPSEEK = "deepseek/deepseek-v4.1-flash-1017"
SESSIONS = ("bicep_new", "bicep_old", "bicep_single", "squat")
BASE_URL = "https://openrouter.ai/api/v1"
TIMEOUT_SEC = 90.0
MAX_TOKENS = {"report": 1500, "rewrite": 300}
TEMPERATURE = 0.2  # 和 12/10 第 0 輪相同；src 的 coach、rewrite 預設也用這個
# 鎖定的供應商（OpenRouter 的 slug）。選法見 RESULT.md「鎖哪一家」。
DEFAULT_LOCK = {"qwen": "alibaba", "deepseek": "deepinfra/fp8"}

# 門檻（提案值，量之前寫好）：Qwen 預設設定那一列
GATE_PASS_RATE = 0.95
GATE_MEDIAN_SEC = 8.0
GATE_FABRICATED = 0

REPORT_SYSTEM = (
    "You are the report writer of GroundedCoach, a fitness coach app. You get the data of one set "
    "(a rep table measured from video) and the list of form rules for the exercise. Write a short "
    "report as JSON with four parts: overview (one or two sentences about the set), fix (at most 3 "
    "things to improve), good (one thing done well), next_set (one suggestion for the next set).\n"
    "Rules:\n"
    "1. Every rule_id and focus_rule_id must be one of the rule ids in the rule list, or null where "
    "null is allowed. Flags, reject reasons and any other codes are NOT rule ids.\n"
    "2. Do not state how long to rest (no rest seconds or minutes); the app adds the rest time.\n"
    "3. Only use numbers that appear in the data or the rules.\n"
    "4. Reply in English."
)
REWRITE_SYSTEM = (
    "You fix one sentence of a fitness report. A checker blocked the sentence for the given reason. "
    "Rewrite it as ONE short English sentence that keeps the coaching intent but states only the "
    "given facts. Do not add numbers, codes or advice that are not in the facts."
)

REST_RE = re.compile(
    r"(?i)(?:\b(?:rest|recover|recovery|break)\b[^.!?]{0,40}?\b\d+(?:\.\d+)?\s*"
    r"(?:-|–|to)?\s*\d*\s*(?:s|secs?|seconds?|mins?|minutes?)\b"
    r"|\b\d+(?:\.\d+)?\s*(?:-|–|to)?\s*\d*\s*(?:s|secs?|seconds?|mins?|minutes?)\b"
    r"[^.!?]{0,20}?\b(?:rest|recover|recovery|break)\b)"
)


# ---------------- 輸入 ----------------


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def rules_for(exercise: str) -> list[dict]:
    rules = _load(EXERCISES_DIR / exercise / "rules.json")["form_checks"]
    return [
        {
            "id": r["id"],
            "feature": r["feature"],
            "op": r["op"],
            "value": r["value"],
            "message": r["message"]["en"],
            "required_view": r.get("required_view"),
        }
        for r in rules
    ]


def report_messages(case: str) -> tuple[list[dict], set[str]]:
    session = _load(SESSIONS_DIR / f"{case}.json")
    exercise = session["exercise"]
    rules = rules_for(exercise)
    data = {k: v for k, v in session.items() if k != "perf"}
    user = (
        f"Rule list for {exercise}:\n{json.dumps(rules, ensure_ascii=False, indent=1)}\n\n"
        f"Set data:\n{json.dumps(data, ensure_ascii=False, indent=1)}\n\nWrite the report."
    )
    msgs = [{"role": "system", "content": REPORT_SYSTEM}, {"role": "user", "content": user}]
    return msgs, {r["id"] for r in rules}


def rewrite_cases() -> list[dict]:
    return _load(HERE / "schema" / "rewrite_cases.json")["cases"]


def rewrite_messages(case: dict) -> list[dict]:
    payload = {k: case[k] for k in ("blocked_sentence", "reason", "facts")}
    return [
        {"role": "system", "content": REWRITE_SYSTEM},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=1)},
    ]


def schema(task: str) -> dict:
    s = _load(HERE / "schema" / f"{task}_v0.json")
    s.pop("$comment", None)
    return s


# ---------------- 設定（表 1、表 2 的每一列）----------------


def json_params(task: str, model: str, lock: str | None) -> dict:
    """結構化輸出那幾列的請求參數（不含 messages）：和 src 的 achat_json 同一組。"""
    provider: dict[str, Any] = {"require_parameters": True, "data_collection": "deny"}
    if lock:
        provider |= {"order": [lock], "allow_fallbacks": False}
    return {
        "model": model,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": task, "strict": True, "schema": schema(task)},
        },
        "reasoning": {"enabled": False},
        "provider": provider,
        "max_tokens": MAX_TOKENS[task],
        "temperature": TEMPERATURE,
    }


def configs(lock: dict[str, str]) -> dict[str, list[tuple[str, dict]]]:
    report = [
        ("qwen_json", json_params("report", QWEN, None)),
        ("qwen_json_lock", json_params("report", QWEN, lock["qwen"])),
        ("deepseek_json", json_params("report", DEEPSEEK, None)),
        ("deepseek_json_lock", json_params("report", DEEPSEEK, lock["deepseek"])),
        ("deepseek_midterm", {"model": DEEPSEEK}),  # 期中：只送 model 與 messages
    ]
    rewrite = [
        ("qwen_json", json_params("rewrite", QWEN, None)),
        ("deepseek_json", json_params("rewrite", DEEPSEEK, None)),
    ]
    return {"report": report, "rewrite": rewrite}


# ---------------- raw 檔 ----------------


def _secrets() -> list[str]:
    key = os.environ.get("OPENROUTER_API_KEY")
    return [key] if key else []


def write_guarded(path: Path, obj: Any) -> None:
    from groundedcoach.llm.call_log import refuse_secrets_and_images

    text = json.dumps(obj, ensure_ascii=False, indent=1) + "\n"
    refuse_secrets_and_images(text, _secrets(), f"x16 raw {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def messages_ref(run_dir: Path, task: str, case: str, msgs: list[dict]) -> str:
    """messages 每個輸入只存一份（raw/<run>/inputs/），每次呼叫只記 sha256。"""
    blob = json.dumps(msgs, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    path = run_dir / "inputs" / f"{task}_{case}.json"
    if not path.exists():
        write_guarded(path, {"sha256": digest, "messages": msgs})
    return digest


# ---------------- 呼叫 ----------------


def call_once(client, params: dict, msgs: list[dict]) -> dict:
    """送一次；回傳 HTTP 狀態、回應原文（JSON）、延遲。不重試。"""
    import openai

    std_keys = ("model", "response_format", "max_tokens", "temperature")
    std = {k: v for k, v in params.items() if k in std_keys}
    extra = {k: v for k, v in params.items() if k not in std}
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()
    rec: dict[str, Any] = {"started_at": started}
    try:
        raw = client.chat.completions.with_raw_response.create(
            messages=msgs, extra_body=extra or None, timeout=TIMEOUT_SEC, **std
        )
        rec["latency_s"] = round(time.perf_counter() - t0, 3)
        rec["http_status"] = raw.http_response.status_code
        body = raw.http_response.text
        try:
            rec["response"] = json.loads(body)
        except json.JSONDecodeError:
            rec["response"] = None
            rec["response_text"] = body[:20000]
        rec["error"] = None
    except openai.APIStatusError as e:
        rec["latency_s"] = round(time.perf_counter() - t0, 3)
        rec["http_status"] = e.status_code
        rec["response"] = None
        rec["error"] = f"{type(e).__name__}: {e}"[:2000]
    except openai.APIError as e:  # 連線錯誤、逾時
        rec["latency_s"] = round(time.perf_counter() - t0, 3)
        rec["http_status"] = None
        rec["response"] = None
        rec["error"] = f"{type(e).__name__}: {e}"[:2000]
    return rec


def fetch_endpoints(run_dir: Path) -> dict[str, list[dict]]:
    """公開的 endpoints 清單（不需金鑰），留下鎖供應商的依據。"""
    import httpx

    out: dict[str, list[dict]] = {}
    for model in (QWEN, DEEPSEEK):
        try:
            r = httpx.get(f"{BASE_URL}/models/{model}/endpoints", timeout=30)
            eps = r.json()["data"]["endpoints"]
        except Exception as e:  # 只是佐證，抓不到不擋量測
            print(f"warning: endpoints for {model} not fetched: {e}", file=sys.stderr)
            continue
        out[model] = [
            {
                "provider_name": e.get("provider_name"),
                "tag": e.get("tag"),
                "quantization": e.get("quantization"),
                "structured_outputs": "structured_outputs" in (e.get("supported_parameters") or []),
                "response_format": "response_format" in (e.get("supported_parameters") or []),
                "reasoning": "reasoning" in (e.get("supported_parameters") or []),
                "pricing_prompt": e.get("pricing", {}).get("prompt"),
                "pricing_completion": e.get("pricing", {}).get("completion"),
                "status": e.get("status"),
            }
            for e in eps
        ]
    write_guarded(run_dir / "endpoints.json", out)
    return out


def run_live(args) -> int:
    import openai

    from groundedcoach.config import load_settings  # 依 GC_ENV_FILE 載入金鑰到環境變數

    load_settings()
    if not os.environ.get("OPENROUTER_API_KEY"):
        print("MissingAPIKey: OPENROUTER_API_KEY not set (GC_ENV_FILE)", file=sys.stderr)
        return 2
    run = args.run or ("probe" if args.n == 1 else "main")
    run_dir = RAW / run
    if run_dir.exists() and any(run_dir.rglob("*.json")) and not args.resume:
        print(f"{run_dir} already has data; use --resume or another --run", file=sys.stderr)
        return 2
    lock = {"qwen": args.qwen_lock, "deepseek": args.deepseek_lock}
    cfgs = configs(lock)
    client = openai.OpenAI(
        base_url=BASE_URL, api_key=os.environ["OPENROUTER_API_KEY"], max_retries=0
    )
    fetch_endpoints(run_dir)
    write_guarded(
        run_dir / "run.json",
        {
            "run": run,
            "n": args.n,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "machine": "Mac mini (Apple silicon)"
            if platform.system() == "Darwin"
            else platform.system(),
            "platform": platform.platform(terse=True),
            "python": platform.python_version(),
            "openai_sdk": openai.__version__,
            "base_url": BASE_URL,
            "timeout_sec": TIMEOUT_SEC,
            "sdk_max_retries": 0,
            "lock": lock,
            "order": "交錯：第 i 輪依序跑每個設定，表 1 跑完才跑表 2；全部依序、不並行",
        },
    )
    spent = 0.0
    jobs: list[tuple[str, str, int, list[dict], str, dict]] = []
    cases = rewrite_cases()
    for i in range(args.n):
        case = SESSIONS[i % len(SESSIONS)]
        msgs, _ = report_messages(case)
        for name, params in cfgs["report"]:
            jobs.append(("report", case, i, msgs, name, params))
    for i in range(args.n):
        rc = cases[i % len(cases)]
        msgs = rewrite_messages(rc)
        for name, params in cfgs["rewrite"]:
            jobs.append(("rewrite", rc["id"], i, msgs, name, params))
    print(f"{len(jobs)} calls planned; budget {args.budget} USD", file=sys.stderr)
    for k, (task, case, i, msgs, name, params) in enumerate(jobs, 1):
        path = run_dir / task / name / f"{case}_{i:02d}.json"
        if path.exists():
            spent += _cost(_load(path)) or 0.0
            continue
        if spent >= args.budget:
            print(f"STOP: spent {spent:.5f} USD >= budget {args.budget}", file=sys.stderr)
            return 3
        ref = messages_ref(run_dir, task, case, msgs)
        rec = {"task": task, "config": name, "case": case, "i": i, "messages_sha256": ref}
        rec["request"] = params
        rec |= call_once(client, params, msgs)
        write_guarded(path, rec)
        c = _cost(rec) or 0.0
        spent += c
        print(
            f"[{k}/{len(jobs)}] {task}/{name}/{case}_{i:02d} status={rec['http_status']} "
            f"{rec['latency_s']}s provider={_provider(rec)} cost={c:.6f} total={spent:.5f}",
            file=sys.stderr,
        )
    text = render(run)
    if run == "main":
        TABLES.write_text(text, encoding="utf-8")
    print(text)
    print(f"DONE spent={spent:.5f} USD", file=sys.stderr)
    return 0


# ---------------- 算表（只讀 raw）----------------


def _content(rec: dict) -> str | None:
    resp = rec.get("response") or {}
    choices = resp.get("choices") or []
    if not choices:
        return None
    return (choices[0].get("message") or {}).get("content")


def _usage(rec: dict) -> dict:
    return (rec.get("response") or {}).get("usage") or {}


def _cost(rec: dict) -> float | None:
    c = _usage(rec).get("cost")
    return float(c) if c is not None else None


def _provider(rec: dict) -> str | None:
    return (rec.get("response") or {}).get("provider")


def _reasoning(rec: dict) -> int | None:
    d = _usage(rec).get("completion_tokens_details") or {}
    v = d.get("reasoning_tokens")
    return int(v) if v is not None else None


def _parse(text: str | None, lenient: bool) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        if not lenient:
            return None
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None
    return None


def _report_ids(obj: Any) -> list[str]:
    if not isinstance(obj, dict):
        return []
    ids: list[Any] = []
    for item in obj.get("fix") or []:
        if isinstance(item, dict):
            ids.append(item.get("rule_id"))
    for key, field in (("good", "rule_id"), ("next_set", "focus_rule_id")):
        part = obj.get(key)
        if isinstance(part, dict):
            ids.append(part.get(field))
    return [i for i in ids if i is not None]


def _strings(obj: Any) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [s for v in obj.values() for s in _strings(v)]
    if isinstance(obj, list):
        return [s for v in obj for s in _strings(v)]
    return []


def _median(xs: list[float]) -> float | None:
    return statistics.median(xs) if xs else None


def _p95(xs: list[float]) -> float | None:
    """nearest-rank：排序後第 ceil(0.95·n) 個（n=20 時是第 19 個）。"""
    if not xs:
        return None
    s = sorted(xs)
    return s[math.ceil(0.95 * len(s)) - 1]


def _fmt(x: float | None, nd: int = 2) -> str:
    return "TBD" if x is None else f"{x:.{nd}f}"


def analyse(run: str) -> dict:
    run_dir = RAW / run
    valid_ids = {c: report_messages(c)[1] for c in SESSIONS}
    banned = {c["id"]: c["banned"] for c in rewrite_cases()}
    validators = {t: jsonschema.Draft202012Validator(schema(t)) for t in ("report", "rewrite")}
    rows: dict[tuple[str, str], dict] = {}
    for path in sorted(run_dir.glob("*/*/*.json")):
        rec = _load(path)
        task, name = rec["task"], rec["config"]
        row = rows.setdefault(
            (task, name),
            {
                "model": rec["request"]["model"],
                "lock": ((rec["request"].get("provider") or {}).get("order") or [None])[0],
                "checked": "response_format" in rec["request"],
                "n": 0,
                "ok": 0,
                "errors": 0,
                "lat": [],
                "pin": [],
                "pout": [],
                "reason": [],
                "reason_missing": 0,
                "cost": [],
                "providers": Counter(),
                "finish": Counter(),
                "fabricated_calls": 0,
                "fabricated_ids": Counter(),
                "rest_calls": 0,
                "banned_calls": 0,
                "unparsed": 0,
                "json_ok": 0,
            },
        )
        row["n"] += 1
        if rec.get("error") or rec.get("http_status") != 200 or rec.get("response") is None:
            row["errors"] += 1
        row["lat"].append(rec["latency_s"])
        u = _usage(rec)
        if u:
            row["pin"].append(u.get("prompt_tokens") or 0)
            row["pout"].append(u.get("completion_tokens") or 0)
        r = _reasoning(rec)
        if r is None:
            row["reason_missing"] += 1
        else:
            row["reason"].append(r)
        c = _cost(rec)
        if c is not None:
            row["cost"].append(c)
        row["providers"][_provider(rec) or "—"] += 1
        choices = (rec.get("response") or {}).get("choices") or [{}]
        row["finish"][choices[0].get("finish_reason") or "—"] += 1
        text = _content(rec)
        strict = _parse(text, lenient=False)
        if strict is not None:
            row["json_ok"] += 1  # 直接 json.loads 成功（還沒驗 schema）
            if not list(validators[task].iter_errors(strict)):
                row["ok"] += 1
        obj = _parse(text, lenient=not row["checked"])  # 期中那列不驗格式，內容照樣檢查
        if obj is None:
            row["unparsed"] += 1
        if task == "report":
            bad = [i for i in _report_ids(obj) if i not in valid_ids[rec["case"]]]
            if bad:
                row["fabricated_calls"] += 1
                row["fabricated_ids"].update(bad)
            hay = " ".join(_strings(obj)) if obj is not None else (text or "")
            if REST_RE.search(hay):
                row["rest_calls"] += 1
        else:
            out = (obj or {}).get("text", "") if isinstance(obj, dict) else (text or "")
            if any(b.lower() in out.lower() for b in banned[rec["case"]]):
                row["banned_calls"] += 1
    return rows


def render(run: str) -> str:
    rows = analyse(run)
    meta = _load(RAW / run / "run.json")
    lines = [
        f"<!-- 由 run.py 從 raw/{run}/ 產生；--from-cache 重算要一字不差。不要手改。 -->",
        f"run={run}  n={meta['n']}  開始={meta['started_at']}  機器={meta['machine']}  "
        f"openai SDK={meta['openai_sdk']}  鎖定={json.dumps(meta['lock'])}",
        "",
    ]
    total_cost = sum(sum(r["cost"]) for r in rows.values())
    total_calls = sum(r["n"] for r in rows.values())

    def common(r: dict) -> list[str]:
        prov = ", ".join(
            f"{p}×{k}" for p, k in sorted(r["providers"].items(), key=lambda x: (-x[1], x[0]))
        )
        reason = _fmt(_median(r["reason"]), 0) if r["reason"] else "TBD（沒回報）"
        if r["reason"] and r["reason_missing"]:
            reason += f"（{r['reason_missing']} 次沒回報）"
        return [
            str(r["n"]),
            f"{r['ok']}/{r['n']}（{100 * r['ok'] / r['n']:.0f}%）"
            if r["checked"]
            else f"不驗（JSON 可解析 {r['json_ok']}/{r['n']}，合 schema {r['ok']}/{r['n']}）",
            _fmt(_median(r["lat"])),
            _fmt(_p95(r["lat"])),
            _fmt(_median(r["pin"]), 0),
            _fmt(_median(r["pout"]), 0),
            reason,
            _fmt(_median(r["cost"]), 6),
            prov,
            str(r["errors"]),
        ]

    lines += [
        "### 表 1：報告（四份 session 輪流，每列 n 次）",
        "",
        "| 設定 | 模型 | 鎖定 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 "
        "| 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 編造規則代號（次） | 自給休息秒數（次） |",
        "|" + "---|" * 15,
    ]
    for (task, name), r in sorted(rows.items()):
        if task != "report":
            continue
        fab = str(r["fabricated_calls"])
        if r["fabricated_ids"]:
            fab += "：" + ", ".join(f"`{i}`×{k}" for i, k in sorted(r["fabricated_ids"].items()))
        c = common(r)
        lines.append(
            f"| {name} | {r['model']} | {r['lock'] or '—'} | "
            + " | ".join(c[:9])
            + f" | {c[9]} | {fab} | {r['rest_calls']} |"
        )
    lines += [
        "",
        "### 表 2：改寫（5 句被擋的句子輪流，每列 n 次）",
        "",
        "| 設定 | 模型 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 "
        "| 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 仍含被擋內容（次） |",
        "|" + "---|" * 13,
    ]
    for (task, name), r in sorted(rows.items()):
        if task != "rewrite":
            continue
        c = common(r)
        lines.append(f"| {name} | {r['model']} | " + " | ".join(c) + f" | {r['banned_calls']} |")
    lines += ["", f"總呼叫 {total_calls} 次；OpenRouter 回報的總費用 {total_cost:.6f} USD。", ""]
    gate = rows.get(("report", "qwen_json"))
    if gate:
        rate = gate["ok"] / gate["n"]
        med = _median(gate["lat"]) or float("inf")
        checks = [
            (f"格式合格率 {100 * rate:.0f}% ≥ {100 * GATE_PASS_RATE:.0f}%", rate >= GATE_PASS_RATE),
            (f"延遲中位 {med:.2f} 秒 ≤ {GATE_MEDIAN_SEC:g} 秒", med <= GATE_MEDIAN_SEC),
            (
                f"編造規則代號 {gate['fabricated_calls']} 次 = {GATE_FABRICATED}",
                gate["fabricated_calls"] <= GATE_FABRICATED,
            ),
        ]
        verdict = (
            "維持 Qwen 主用、DeepSeek 備援"
            if all(ok for _, ok in checks)
            else "主用與備援對調（回報主腦）"
        )
        lines += ["### 門檻（qwen_json 那一列）", ""]
        lines += [f"- {'過' if ok else '沒過'}：{label}" for label, ok in checks]
        lines += [f"- 結論：{verdict}", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--n", type=int, default=20, help="每列幾次（表 1 四份 session 輪流、表 2 五句輪流）"
    )
    ap.add_argument("--from-cache", action="store_true", help="不打網路，從 raw/<run> 重算表")
    ap.add_argument("--run", help="raw 底下的子目錄；預設 n=1 → probe，其他 → main")
    ap.add_argument("--resume", action="store_true", help="接著跑：已有的 raw 檔不重打")
    ap.add_argument(
        "--budget", type=float, default=0.80, help="這次最多花多少 USD（OpenRouter 回報的）"
    )
    ap.add_argument("--qwen-lock", default=DEFAULT_LOCK["qwen"])
    ap.add_argument("--deepseek-lock", default=DEFAULT_LOCK["deepseek"])
    ap.add_argument(
        "--check", action="store_true", help="搭配 --from-cache：和 tables.md 比，不同就回 1"
    )
    ap.add_argument(
        "--write", action="store_true", help="搭配 --from-cache：把重算的表寫回 tables.md"
    )
    args = ap.parse_args(argv)
    if args.n < 1:
        ap.error("--n must be >= 1")
    if args.from_cache:
        run = args.run or "main"
        text = render(run)
        print(text)
        if args.write and run == "main":
            TABLES.write_text(text, encoding="utf-8")
        if args.check:
            same = TABLES.exists() and TABLES.read_text(encoding="utf-8") == text
            print(f"tables.md {'identical' if same else 'DIFFERENT'}", file=sys.stderr)
            return 0 if same else 1
        return 0
    return run_live(args)


if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "src"))
    raise SystemExit(main())
