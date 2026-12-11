"""D3b 冒煙測試：拿一下的關鍵幀真的問一家決策模型，印出轉換後的 JSON。

    uv run python -m groundedcoach.judge.smoke --frames a.jpg b.jpg c.jpg --provider gemini
    uv run python -m groundedcoach.judge.smoke --frames a.jpg b.jpg c.jpg --provider clef --repeat 3

金鑰照 groundedcoach.config 的規則讀（OPENROUTER_API_KEY，或 GC_ENV_FILE 指的環境檔）；不印、不寫檔。
這裡直接用 OpenRouterJudge（指定模型、不備援），不經 judge_ask_rep；經 MCP 用 GC_JUDGE_PROVIDER=openrouter。
預設 --cache refresh：一定真的打 API，原始回應照樣存進快取。題目是冒煙用的 5 題，正式題庫是 X5。
結束碼：0＝每次呼叫成功、每題都有答案（--repeat 時供應商也都一樣）；1＝有呼叫失敗、有題不可判、
供應商不一致、撞到費用上限或回應沒有費用；2＝參數或設定錯；3＝輸出裡出現金鑰（已遮掉）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import httpx

from groundedcoach.config import load_settings
from groundedcoach.errors import GCError
from groundedcoach.judge.cache import MODES as CACHE_MODES
from groundedcoach.judge.providers.openrouter import (
    MODELS,
    Decision,
    OpenRouterJudge,
    load_openrouter_settings,
)

CONTEXT = (
    "Keyframes of one repetition of a standing dumbbell bicep curl, in time order"
    " (bottom, middle, top). Side or three-quarter view."
)
# 和 ROY-606 票面 12/10 那張表同樣的 5 題（英文）；只拿來確認三家都答得出來，不比準確度（X1b）。
QUESTIONS = {
    "body_in_frame": {
        "type": "noul",
        "instructions": "Are the person's head and feet both inside the frame?",
    },
    "arm_joints_visible": {
        "type": "noul",
        "instructions": "Are the shoulder, elbow and wrist of the working arm all visible?",
    },
    "upper_arm_swing": {
        "type": "choice",
        "instructions": "How far does the upper arm swing forward away from the torso?",
        "criteria": {
            "none": "Upper arm stays close to the torso",
            "slight": "Upper arm moves forward a little",
            "large": "Upper arm clearly swings forward",
        },
    },
    "torso_sway": {
        "type": "noul",
        "instructions": "Does the torso sway or lean back to help lift the weight?",
    },
    "full_top": {
        "type": "noul",
        "instructions": "Does the dumbbell reach the top of the curl (forearm close to vertical)?",
    },
}


def _summary(d: Decision, call: int) -> dict:
    out = d.to_dict()
    for a in out["answers"].values():
        a.pop("raw", None)  # 原始答案在快取檔裡
    return {"call": call, **out}


def main(
    argv: list[str] | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    api_key: Callable[[], str | None] | None = None,
) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--frames", nargs="+", type=Path, required=True, help="關鍵幀（最多 4 張）")
    ap.add_argument("--provider", required=True, choices=sorted(MODELS), help="問哪一家")
    ap.add_argument("--repeat", type=int, default=1, help="連問幾次（1–5，預設 1）")
    ap.add_argument("--max-cost-usd", type=float, default=0.05, help="累計費用到這裡就停")
    ap.add_argument("--cache", choices=CACHE_MODES, default="refresh", help="預設 refresh")
    ap.add_argument("--context", default=CONTEXT, help="情境文字")
    args = ap.parse_args(argv)
    try:
        if not 1 <= args.repeat <= 5:
            raise GCError("--repeat 要在 1–5")
        if not args.max_cost_usd > 0:
            raise GCError("--max-cost-usd 要大於 0")
        settings = replace(load_openrouter_settings(), cache_mode=args.cache, fallback=None)
    except GCError as e:
        print(f"smoke: {e}", file=sys.stderr)
        return 2
    get_key = api_key or (lambda: load_settings().api_key)
    judge = OpenRouterJudge(settings, transport=transport, api_key=get_key)

    decisions: list[Decision] = []
    total, problem = 0.0, None
    for call in range(1, args.repeat + 1):
        if total >= args.max_cost_usd:
            problem = f"累計費用 {total:.8f} 到上限 {args.max_cost_usd}，後面沒打"
            break
        d = asyncio.run(judge.ask(args.frames, args.context, QUESTIONS, model=args.provider))
        decisions.append(d)
        text = json.dumps(_summary(d, call), ensure_ascii=False, indent=2)
        key = get_key()
        if key and key in text:  # provider 已遮過；這裡再擋一次
            print("smoke: 輸出裡出現金鑰，已停止（沒印）", file=sys.stderr)
            return 3
        print(text, flush=True)
        total += d.cost_usd or 0.0
        if d.judgeable and not d.from_cache and d.cost_usd is None:
            problem = "200 回應裡沒有 usage.cost，花費算不出來，後面沒打"
            break

    if problem is None and total >= args.max_cost_usd:
        problem = f"累計費用 {total:.8f} 到上限 {args.max_cost_usd}"
    providers = Counter(d.provider or "—" for d in decisions)
    bad = [
        f"call{i}:{d.reason or ','.join(k for k, a in d.answers.items() if not a.judgeable)}"
        for i, d in enumerate(decisions, 1)
        if not d.judgeable or not all(a.judgeable for a in d.answers.values())
    ]
    if problem is None and bad:
        problem = "不可判：" + " ".join(bad)
    if problem is None and len(providers) > 1:
        problem = "供應商不一致：" + ", ".join(f"{p}×{n}" for p, n in providers.items())
    pinned = settings.pins.get(args.provider)
    print(
        f"smoke: {'PASS' if problem is None else 'FAIL'} provider={args.provider}"
        f" model={MODELS[args.provider]} pinned={pinned or '—'} calls={len(decisions)}"
        f" served_by={','.join(f'{p}×{n}' for p, n in providers.items())}"
        f" total_cost_usd={total:.8f}"
    )
    if problem:
        print(f"smoke: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
