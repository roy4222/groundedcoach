"""OpenRouter Decisions API 的 provider（D3b）：三家決策模型走同一個端點，答案轉成同一種格式。

端點 POST https://openrouter.ai/api/alpha/decisions（Alpha，格式可能變）。依據 2026-12-11 讀的文件：
  - 請求：model、state（文字是純字串；圖片是 image_url data URL，只能放最上層 state 陣列）、
    questions（題號 → {type, instructions, criteria}）、provider（供應商路由）。
  - 鎖供應商：provider.order=[slug]＋allow_fallbacks=false（Provider Routing 文件；Decisions 的
    schema 收同一個 provider 物件）。一律帶 data_collection=deny。
  - 回應：answers（noul 給 true 的機率；choice 給選項與各選項機率；score 給期望值與各等級機率；
    refusal 或缺題算沒回答）、usage.cost、provider（實際服務的供應商顯示名）。
時限：整次 ask（含重試、備援）用 GC_JUDGE_TIMEOUT_S（預設 10 秒）減 0.5 秒，比 service 外層的時限早結束，
逾時也走正常路徑（留快取紀錄、丟 TimeoutError）；每次 HTTP 請求最多用總時限的一半，所以逾時後還能重試 1 次。
重試：逾時、網路錯、408、429、5xx 才重試。主用 gemini、備援 jev 是提案值（X1b 定案）；主用最後仍失敗、
原因是暫時性的、而且時間還夠，才改問備援一次。金鑰只放進 Authorization 標頭；回應或錯誤訊息裡若出現金鑰
就遮掉。設定變數見 env.d/ROY-607.env。

兩層：
  - OpenRouterJudge.ask()：核心，永遠回 Decision（失敗是「不可判＋原因代碼＋說明」），smoke、X1b 直接用。
  - OpenRouterProvider：ROY-606 的 JudgeProvider（GC_JUDGE_PROVIDER=openrouter）。整次失敗就丟例外，
    類別名＝原因（例 ImageTooSmall；逾時丟 TimeoutError），因為 judge_calls.jsonl 只記例外類別名。
    service 外層另有 GC_JUDGE_TIMEOUT_S 的總時限（含重試、備援），到了會取消這裡的 HTTP 請求。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, ClassVar

import httpx

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.judge.cache import MODES as CACHE_MODES
from groundedcoach.judge.cache import ResponseCache, fingerprint_key
from groundedcoach.judge.imageprep import ImageRejected, PreparedImage, prepare_frames
from groundedcoach.judge.models import FrameRef, ProviderAnswer, ProviderReply
from groundedcoach.judge.providers import JudgeProvider
from groundedcoach.judge.settings import JudgeSettings, load_judge_settings
from groundedcoach.standards.models import Question

API_URL = "https://openrouter.ai/api/alpha/decisions"
MODELS = {
    "gemini": "google/gemini-decision-1",
    "jev": "typesafe/jev-1.14",
    "clef": "cloudflare/clef-flash",
}
# Clef-flash 不鎖會輪流派給 DeepInfra、PrimeIntellect、Cloudflare，同一題信心差到 0.54 對 0.74（X1a）
DEFAULT_PINS = {"clef": "cloudflare"}
QUESTION_TYPES = ("noul", "choice", "score")
QUESTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # Gemini Decision 1 最嚴，三家共用
STATUS_REASON = {
    400: "bad_request",
    401: "auth_failed",
    402: "no_credits",
    403: "forbidden",
    404: "no_provider",  # 模型不存在，或鎖定的供應商現在不能服務
    408: "timeout",
    413: "payload_too_large",
    429: "rate_limited",
}
RETRYABLE = frozenset({"timeout", "network_error", "rate_limited", "upstream_error"})
FALLBACK_ON = RETRYABLE | {"no_provider"}
DETAIL_MAX = 300
DEADLINE_MARGIN_S = 0.5  # 比 service 的 wait_for 早這麼多結束，正常路徑才跑得完
MIN_ATTEMPT_S = 0.2  # 剩下的時間不到這麼多就不再送請求


# ---------- 設定 ----------


@dataclass(frozen=True)
class OpenRouterSettings:
    model: str = "gemini"
    fallback: str | None = "jev"
    timeout_s: float = 10.0  # 整次 ask 的時限（含重試、備援）；從 GC_JUDGE_TIMEOUT_S 來（ROY-606）
    retries: int = 1
    pins: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PINS))
    cache_mode: str = "on"
    cache_dir: Path | None = None  # None＝<GC_RUNS_DIR>/judge_cache
    retry_wait_s: float = 0.5


def _alias(name: str, raw: str) -> str:
    alias = raw.strip().lower()
    if alias not in MODELS:
        raise GCError(f"{name} 只能是 {'｜'.join(MODELS)}，收到 {raw!r}")
    return alias


def _pins(raw: str) -> dict[str, str]:
    if raw.strip().lower() == "none":
        return {}
    pins = {}
    for item in filter(None, (s.strip() for s in raw.split(","))):
        alias, sep, slug = item.partition("=")
        if not sep or not slug.strip():
            raise GCError(f"GC_JUDGE_OPENROUTER_PINS 要寫成 別名=供應商,…，收到 {raw!r}")
        pins[_alias("GC_JUDGE_OPENROUTER_PINS 的別名", alias)] = slug.strip()
    return pins


def load_openrouter_settings(
    env: Mapping[str, str] | None = None, judge: JudgeSettings | None = None
) -> OpenRouterSettings:
    """讀 GC_JUDGE_OPENROUTER_*、GC_JUDGE_CACHE*；空值＝預設；值不合法丟 GCError。

    逾時和快取的預設資料夾跟 ROY-606 的 JudgeSettings 走（GC_JUDGE_TIMEOUT_S、GC_RUNS_DIR）。
    """
    env = os.environ if env is None else env
    judge = judge or load_judge_settings()
    if not math.isfinite(judge.timeout_s):
        raise GCError(f"GC_JUDGE_TIMEOUT_S 要是有限的秒數，拿到 {judge.timeout_s}")
    d = OpenRouterSettings()

    def get(name: str) -> str | None:
        raw = env.get(name)
        return raw if raw and raw.strip() else None

    model = _alias("GC_JUDGE_OPENROUTER_MODEL", get("GC_JUDGE_OPENROUTER_MODEL") or d.model)
    fb_raw = get("GC_JUDGE_OPENROUTER_FALLBACK") or d.fallback or "none"
    fallback = (
        None if fb_raw.strip().lower() == "none" else _alias("GC_JUDGE_OPENROUTER_FALLBACK", fb_raw)
    )
    try:
        retries = int(get("GC_JUDGE_OPENROUTER_RETRIES") or d.retries)
    except ValueError:
        raise GCError("GC_JUDGE_OPENROUTER_RETRIES 要是整數") from None
    if not 0 <= retries <= 3:
        raise GCError("GC_JUDGE_OPENROUTER_RETRIES 要在 0–3")
    pins_raw = get("GC_JUDGE_OPENROUTER_PINS")
    cache_mode = (get("GC_JUDGE_CACHE") or d.cache_mode).strip().lower()
    if cache_mode not in CACHE_MODES:
        raise GCError(f"GC_JUDGE_CACHE 只能是 {'｜'.join(CACHE_MODES)}，收到 {cache_mode!r}")
    cache_dir = get("GC_JUDGE_CACHE_DIR")
    return OpenRouterSettings(
        model=model,
        fallback=fallback,
        timeout_s=judge.timeout_s,
        retries=retries,
        pins=d.pins if pins_raw is None else _pins(pins_raw),
        cache_mode=cache_mode,
        cache_dir=Path(cache_dir).expanduser() if cache_dir else judge.runs_dir / "judge_cache",
    )


LIVE_MODEL = "jev"  # X18：3 張 p50 0.28 s、p90 0.31 s，和規則一致 90%
LIVE_FALLBACK = "clef"  # X18：3 張 p90 0.69 s；鎖 Cloudflare（DEFAULT_PINS）


def load_live_openrouter_settings(
    env: Mapping[str, str] | None = None, judge: JudgeSettings | None = None
) -> OpenRouterSettings:
    """即時每一下（ROY-781）用：讀 GC_LIVE_JUDGE_MODEL、GC_LIVE_JUDGE_FALLBACK，不讀 GC_JUDGE_OPENROUTER_*，
    一組結束後的報告（40_judge）和即時才能用不同家。

    重試固定 0（結果晚到就沒用；逾時直接換備援比重打同一家快）；鎖定供應商用預設（clef=cloudflare）；
    快取照 GC_JUDGE_CACHE、GC_JUDGE_CACHE_DIR；整次時限跟 judge.timeout_s（即時的 GC_LIVE_JUDGE_TIMEOUT_S）。
    """
    env = os.environ if env is None else env
    cache_env = {k: v for k, v in env.items() if k in ("GC_JUDGE_CACHE", "GC_JUDGE_CACHE_DIR")}
    base = load_openrouter_settings(cache_env, judge=judge)

    def get(name: str) -> str | None:
        raw = env.get(name)
        return raw if raw and raw.strip() else None

    model = _alias("GC_LIVE_JUDGE_MODEL", get("GC_LIVE_JUDGE_MODEL") or LIVE_MODEL)
    fb_raw = get("GC_LIVE_JUDGE_FALLBACK") or LIVE_FALLBACK
    fallback = (
        None if fb_raw.strip().lower() == "none" else _alias("GC_LIVE_JUDGE_FALLBACK", fb_raw)
    )
    return replace(base, model=model, fallback=fallback, retries=0, pins=dict(DEFAULT_PINS))


# ---------- 結果 ----------


@dataclass(frozen=True)
class Answer:
    """一題的答案，三家同一種格式。

    choice：noul 是 "true"／"false"；choice 是選項代號；score 是等級（"0" 起算，最高機率那個）。
    probabilities：選項 → 機率（noul 補上 false＝1−true）。confidence：API 有給才有，不自己編。
    """

    question_id: str
    type: str
    choice: str | None = None
    probabilities: dict[str, float] = field(default_factory=dict)
    confidence: float | None = None
    judgeable: bool = False
    reason: str | None = None
    raw: dict[str, Any] | None = None  # 模型回的原始答案（只有數字和選項）


@dataclass(frozen=True)
class Decision:
    """問一次（一下的關鍵幀＋一組題目）的結果。judgeable＝呼叫本身成功；每題另有 judgeable。"""

    alias: str
    model: str
    judgeable: bool
    answers: dict[str, Answer]
    reason: str | None = None
    detail: str | None = None
    pinned: str | None = None  # 鎖定的供應商 slug
    provider: str | None = None  # 回應裡實際服務的供應商（顯示名）
    served_model: str | None = None
    request_id: str | None = None
    latency_ms: int = 0
    cost_usd: float | None = None
    attempts: int = 0
    from_cache: bool = False
    cache_path: str | None = None
    frames: list[dict[str, Any]] = field(default_factory=list)  # 檔名、sha256、寬高；不含影像
    fallback_from: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------- 題目、請求 ----------


def _field(q: Any, name: str) -> Any:
    return q.get(name) if isinstance(q, Mapping) else getattr(q, name, None)


def question_payloads(questions: Mapping[str, Any] | Sequence[Any]) -> dict[str, dict[str, Any]]:
    """題目轉成 API 的 questions 物件。收 {題號: 題目} 或有 question_id 屬性的物件清單（D4 Question）。"""
    if isinstance(questions, Mapping):
        items = list(questions.items())
    else:
        items = [(_field(q, "question_id"), q) for q in questions]
    if not items:
        raise GCError("沒有題目")
    out: dict[str, dict[str, Any]] = {}
    for qid, q in items:
        if not isinstance(qid, str) or not QUESTION_ID_RE.match(qid) or qid in out:
            raise GCError(f"題號 {qid!r} 不合規則（1–64 個英數、底線、減號，不能重複）")
        qtype, criteria = _field(q, "type"), _field(q, "criteria")
        if qtype not in QUESTION_TYPES:
            raise GCError(f"{qid} 的題型 {qtype!r} 不支援（只收 {'｜'.join(QUESTION_TYPES)}）")
        if qtype == "choice" and not (isinstance(criteria, Mapping) and criteria):
            raise GCError(f"{qid} 是 choice 題，criteria 要是非空的 {{選項: 說明}}")
        if qtype == "score" and not (isinstance(criteria, (list, tuple)) and criteria):
            raise GCError(f"{qid} 是 score 題，criteria 要是非空的等級清單")
        if qtype == "noul" and not (
            criteria is None
            or (isinstance(criteria, Mapping) and set(criteria) <= {"true", "false"})
        ):
            raise GCError(f"{qid} 是 noul 題，criteria 只能是 null 或 {{true: …, false: …}}")
        payload: dict[str, Any] = {"type": qtype}
        if (instructions := _field(q, "instructions")) is not None:
            payload["instructions"] = instructions
        if criteria is not None:
            payload["criteria"] = list(criteria) if qtype == "score" else dict(criteria)
        out[qid] = payload
    return out


def provider_routing(pin: str | None) -> dict[str, Any]:
    routing: dict[str, Any] = {"data_collection": "deny"}
    if pin:
        routing |= {"order": [pin], "allow_fallbacks": False}
    return routing


def build_request(
    model: str,
    images: Sequence[PreparedImage],
    context: str,
    questions: dict[str, dict[str, Any]],
    pin: str | None,
) -> dict[str, Any]:
    state: list[Any] = [context] if context else []
    state += [{"type": "image_url", "image_url": {"url": img.data_url}} for img in images]
    return {
        "model": model,
        "state": state,
        "questions": questions,
        "provider": provider_routing(pin),
    }


def fingerprint(body: dict[str, Any], images: Sequence[PreparedImage]) -> dict[str, Any]:
    """請求內容，但圖片換成 sha256：存快取、算快取鍵用。"""
    by_url = {img.data_url: img for img in images}
    state = [
        {"type": "image_url", "sha256": by_url[p["image_url"]["url"]].sha256}
        if isinstance(p, dict)
        else p
        for p in body["state"]
    ]
    return {"api_url": API_URL, **body, "state": state}


# ---------- 回應轉換 ----------


def _prob(x: Any) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not 0.0 <= x <= 1.0:
        raise ValueError(f"機率要是 0–1 的數字，收到 {x!r}")
    return float(x)


def _probs(ans: dict[str, Any]) -> dict[str, float]:
    raw = ans.get("probabilities")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("probabilities 要是物件")
    return {str(k): _prob(v) for k, v in raw.items()}


def convert_answer(qid: str, q: dict[str, Any], ans: Any) -> Answer:
    qtype = q["type"]
    if not isinstance(ans, dict):
        return Answer(qid, qtype, reason="missing_answer")
    if ans.get("type") == "refusal":
        return Answer(qid, qtype, reason="refused", raw=ans)
    if ans.get("type") != qtype:
        return Answer(qid, qtype, reason="unexpected_type", raw=ans)
    try:
        if qtype == "noul":
            p = _prob(ans["noul"])
            probs = {"true": p, "false": round(1.0 - p, 12)}  # 12 位：只去浮點雜訊
            choice = "true" if p >= 0.5 else "false"
        elif qtype == "choice":
            choice = ans["choice"]
            if choice not in q["criteria"]:
                raise ValueError(f"選項 {choice!r} 不在題目裡")
            probs = _probs(ans)
            if set(probs) - set(q["criteria"]):
                raise ValueError("機率裡有題目沒有的選項")
        else:  # score：等級 "0".."N-1"
            levels = [str(i) for i in range(len(q["criteria"]))]
            probs = _probs(ans)
            if set(probs) - set(levels):
                raise ValueError("機率裡有題目沒有的等級")
            if probs:  # 同分取低的等級，不看 API 列出的順序
                choice = max(sorted(probs, key=int), key=probs.__getitem__)
            else:
                score = ans["score"]
                if isinstance(score, bool) or not isinstance(score, (int, float)):
                    raise ValueError("score 要是數字")
                choice = str(min(max(round(score), 0), len(levels) - 1))
        conf = ans.get("confidence")
        confidence = None if conf is None else _prob(conf)
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return Answer(qid, qtype, reason="bad_answer", raw=ans)
    return Answer(qid, qtype, choice, probs, confidence, judgeable=True, raw=ans)


def _redact(text: str, key: str | None) -> str:
    return text.replace(key, "[redacted]") if key else text


def _error_detail(status: int, text: str) -> str:
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    err = body.get("error") if isinstance(body, dict) else None
    msg = err.get("message") if isinstance(err, dict) else None
    if not isinstance(msg, str):
        msg = text
    return f"HTTP {status}: {msg.strip()[:DETAIL_MAX]}"


# ---------- provider ----------


class OpenRouterJudge:
    """問 OpenRouter 上的決策模型。ask() 永遠回 Decision，不丟例外。"""

    name = "openrouter"

    def __init__(
        self,
        settings: OpenRouterSettings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        api_key: Callable[[], str | None] | None = None,
    ):
        self.settings = settings or load_openrouter_settings()
        cache_dir = self.settings.cache_dir or load_settings().runs_dir / "judge_cache"
        self.cache = ResponseCache(cache_dir, self.settings.cache_mode)
        self._transport = transport
        self._api_key = api_key or (lambda: load_settings().api_key)  # 每次呼叫才讀，不存在物件上

    async def ask(
        self,
        frames: Sequence[Path | bytes],
        context: str,
        questions: Mapping[str, Any] | Sequence[Any],
        model: str | None = None,
    ) -> Decision:
        """frames：關鍵幀路徑（或位元組），最多 4 張。model：gemini｜jev｜clef。

        不給 model＝問設定的主用，暫時性失敗時改問備援；指定 model 就只問那一家（X1b、smoke 用）。
        """
        alias = (model or self.settings.model).strip().lower()
        t0 = time.perf_counter()
        deadline = t0 + self._budget()
        qs: dict[str, dict[str, Any]] = {}
        try:
            try:
                qs = question_payloads(questions)
            except GCError as e:
                return self._fail(alias, {}, "bad_question", str(e), t0)
            try:  # 解碼、縮圖吃 CPU，放到執行緒，不卡事件迴圈
                images = await asyncio.to_thread(prepare_frames, frames)
            except ImageRejected as e:
                return self._fail(alias, qs, e.code, e.detail, t0)
            decision = await self._ask_model(alias, images, context, qs, t0, deadline)
            fb = self.settings.fallback
            if model is None and not decision.judgeable and decision.reason in FALLBACK_ON:
                if fb and fb != alias and deadline - time.perf_counter() >= MIN_ATTEMPT_S:
                    second = await self._ask_model(fb, images, context, qs, t0, deadline)
                    return replace(
                        second,
                        fallback_from=alias,
                        attempts=decision.attempts + second.attempts,
                        detail=f"主用 {alias} 失敗（{decision.reason}）改問 {fb}"
                        + (f"；{second.detail}" if second.detail else ""),
                    )
            return decision
        except Exception as e:  # 約定不丟例外給上層：沒料到的錯也回不可判
            detail = _redact(f"{type(e).__name__}: {e}", self._api_key())[:DETAIL_MAX]
            return self._fail(alias, qs, "internal_error", detail, t0)

    def _budget(self) -> float:
        total = self.settings.timeout_s
        return total - min(DEADLINE_MARGIN_S, total * 0.1)

    def _fail(
        self,
        alias: str,
        qs: dict[str, dict[str, Any]],
        reason: str,
        detail: str | None,
        t0: float,
        **extra: Any,
    ) -> Decision:
        return Decision(
            alias=alias,
            model=MODELS.get(alias, alias),
            judgeable=False,
            answers={k: Answer(k, q["type"], reason=reason) for k, q in qs.items()},
            reason=reason,
            detail=detail,
            latency_ms=round((time.perf_counter() - t0) * 1000),
            **extra,
        )

    async def _ask_model(
        self,
        alias: str,
        images: list[PreparedImage],
        context: str,
        qs: dict[str, dict[str, Any]],
        t0: float,
        deadline: float,
    ) -> Decision:
        if alias not in MODELS:
            return self._fail(alias, qs, "unknown_model", f"只支援 {'｜'.join(MODELS)}", t0)
        pin = self.settings.pins.get(alias)
        frames = [
            {"name": i.name, "sha256": i.sha256, "width": i.width, "height": i.height}
            for i in images
        ]
        common = {"pinned": pin, "frames": frames}
        body = build_request(MODELS[alias], images, context, qs, pin)
        fp = fingerprint(body, images)
        cache_key = fingerprint_key(fp)
        try:
            hit = self.cache.lookup(cache_key)
        except OSError:
            hit = None
        if hit:  # 快取不用金鑰：沒金鑰的機器也能重看舊回應
            entry, path = hit
            d = self._convert(alias, qs, entry["response"], t0, common)
            return replace(d, from_cache=True, cost_usd=0.0, cache_path=str(path))

        key = self._api_key()
        if not key:
            detail = "找不到 OPENROUTER_API_KEY（環境變數或 GC_ENV_FILE 指的環境檔）"
            return self._fail(alias, qs, "no_api_key", detail, t0, **common)

        status, text, attempts = await self._post(body, key, deadline)
        text = _redact(text, key)
        latency_ms = round((time.perf_counter() - t0) * 1000)
        try:
            response: Any = json.loads(text)
        except ValueError:
            response = None
        cache_path = self._save(cache_key, fp, status, latency_ms, response, text, key)
        common |= {"attempts": attempts, "cache_path": cache_path}

        if status == 200 and isinstance(response, dict):
            return replace(self._convert(alias, qs, response, t0, common), cost_usd=_cost(response))
        if status == 200:
            return self._fail(alias, qs, "bad_response", "200 但回應不是 JSON 物件", t0, **common)
        if status < 0:
            reason = "timeout" if status == -2 else "network_error"
            return self._fail(alias, qs, reason, text[:DETAIL_MAX], t0, **common)
        reason = STATUS_REASON.get(status, "upstream_error" if status >= 500 else "bad_request")
        return self._fail(alias, qs, reason, _error_detail(status, text), t0, **common)

    async def _post(self, body: dict[str, Any], key: str, deadline: float) -> tuple[int, str, int]:
        """回 (status, 回應原文, 打了幾次)。逾時 status=-2、網路錯 -1。外層取消時請求跟著中斷。

        每次請求最多用總時限的一半，也不超過 deadline；剩下的時間太少就不再送。
        """
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        status, text, attempt = -2, "總時限用完，沒有送出", 0
        per_request = self._budget() / 2
        async with httpx.AsyncClient(transport=self._transport) as client:
            for n in range(1, self.settings.retries + 2):
                limit = min(per_request, deadline - time.perf_counter())
                if limit < MIN_ATTEMPT_S:
                    break
                attempt = n
                try:  # httpx 的逾時是各階段分開算，外面再包一層 wait_for 當這次請求的總時限
                    r = await asyncio.wait_for(
                        client.post(API_URL, json=body, headers=headers, timeout=limit), limit
                    )
                    status, text = r.status_code, r.text
                except (httpx.TimeoutException, asyncio.TimeoutError) as e:
                    status, text = -2, f"{type(e).__name__}：{limit:.1f} 秒沒回應"
                except httpx.HTTPError as e:
                    status, text = -1, f"{type(e).__name__}"
                retryable = status in (-2, -1, 408, 429) or status >= 500
                if not retryable or attempt > self.settings.retries:
                    break
                if status >= 0:  # 429、5xx 才退避一下；逾時、網路錯直接重試，不浪費時限
                    wait = min(self.settings.retry_wait_s, deadline - time.perf_counter())
                    await asyncio.sleep(max(wait, 0.0))
        return status, text, attempt

    def _save(
        self,
        cache_key: str,
        fp: dict[str, Any],
        status: int,
        latency_ms: int,
        response: Any,
        text: str,
        key: str,
    ) -> str | None:
        entry = {
            "key": cache_key,
            "status": status,
            "latency_ms": latency_ms,
            "request": fp,
            "response": response if response is not None else {"text": text[:2000]},
        }
        try:
            path = self.cache.save(cache_key, entry, secret=key)
        except (GCError, OSError):
            return None  # 快取寫不進去不影響這次的答案
        return str(path) if path else None

    def _convert(
        self,
        alias: str,
        qs: dict[str, dict[str, Any]],
        response: dict[str, Any],
        t0: float,
        common: dict[str, Any],
    ) -> Decision:
        answers = response.get("answers")
        if not isinstance(answers, dict):
            return self._fail(alias, qs, "bad_response", "回應沒有 answers 物件", t0, **common)
        provider, served, rid = response.get("provider"), response.get("model"), response.get("id")
        return Decision(
            alias=alias,
            model=MODELS[alias],
            judgeable=True,
            answers={k: convert_answer(k, q, answers.get(k)) for k, q in qs.items()},
            provider=provider if isinstance(provider, str) else None,
            served_model=served if isinstance(served, str) else None,
            request_id=rid if isinstance(rid, str) else None,
            latency_ms=round((time.perf_counter() - t0) * 1000),
            cost_usd=_cost(response),
            **common,
        )


def _cost(response: dict[str, Any]) -> float | None:
    usage = response.get("usage")
    cost = usage.get("cost") if isinstance(usage, dict) else None
    return float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None


# ---------- ROY-606 的 JudgeProvider ----------


class OpenRouterFailed(GCError):
    """整次呼叫失敗。子類別名就是原因（ImageTooSmall、NoProvider…），呼叫紀錄的 error_type 看得到。"""

    reason: ClassVar[str] = "provider_error"


_FAILURES: dict[str, type[OpenRouterFailed]] = {}


def failure(reason: str, detail: str | None) -> Exception:
    """把 Decision 的原因代碼變成例外：逾時丟 TimeoutError（service 記 timeout），其他丟具名子類別。"""
    msg = f"{reason}: {detail or ''}".strip()
    if reason == "timeout":
        return TimeoutError(msg)
    cls = _FAILURES.get(reason)
    if cls is None:
        name = "".join(part.capitalize() for part in reason.split("_")) or "ProviderError"
        cls = _FAILURES[reason] = type(name, (OpenRouterFailed,), {"reason": reason})
    return cls(msg)


def _option_probs(q: Question, a: Answer) -> dict[str, float]:
    """轉成 judge.models.options(q) 的選項代號：score 題的等級 "0".."N-1" 換成 criteria 的等級名。"""
    if q.type == "score":
        return {str(q.criteria[int(k)]): v for k, v in a.probabilities.items()}
    return dict(a.probabilities)


class OpenRouterProvider(JudgeProvider):
    """GC_JUDGE_PROVIDER=openrouter。問設定的主用模型（預設 gemini，失敗改問 jev）。"""

    name = "openrouter"

    def __init__(self, judge: OpenRouterJudge | None = None):
        self.judge = judge or OpenRouterJudge()

    @classmethod
    def from_settings(cls, settings: JudgeSettings) -> OpenRouterProvider:
        return cls(OpenRouterJudge(load_openrouter_settings(judge=settings)))

    async def ask(
        self, frames: Sequence[FrameRef], context: str, questions: Sequence[Question]
    ) -> ProviderReply:
        d = await self.judge.ask([f.path for f in frames], context, questions)
        if not d.judgeable:
            raise failure(d.reason or "provider_error", d.detail)
        by_id = {q.question_id: q for q in questions}
        answers = {
            qid: ProviderAnswer(_option_probs(by_id[qid], a), raw_confidence=a.confidence)
            for qid, a in d.answers.items()
            if a.judgeable and a.probabilities  # 沒答到的題不放：service 記 bad_response
        }
        upstream = d.provider  # 呼叫紀錄只有這一欄能放：快取、備援也標在這裡，X1b 才分得出來
        if d.from_cache:
            upstream = f"{upstream} [cache]"
        if d.fallback_from:
            upstream = f"{upstream} [fallback from {d.fallback_from}]"
        return ProviderReply(
            answers=answers,
            model=d.served_model or d.model,
            cost_usd=d.cost_usd,
            upstream=upstream,
        )


PROVIDER = OpenRouterProvider
