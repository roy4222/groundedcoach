"""即時每一下問決策模型（ROY-781 prototype）的設定：每一下結束就問，不等一組結束。

設計見 experiments/X18_live_judge/DESIGN.md §1.3；數字來源 RESULT.md。變數說明在 env.d/ROY-781.env：

| 變數 | 預設 | 意思 |
|---|---|---|
| GC_LIVE_JUDGE | off | on（或 1、true、yes）才每一下問模型；off 時 POST /api/live/reps 回 404 |
| GC_LIVE_JUDGE_PROVIDER | 跟 GC_JUDGE_PROVIDER（預設 fake） | fake｜openrouter；即時用哪個 provider |
| GC_LIVE_JUDGE_MODEL | jev | openrouter 主用：gemini｜jev｜clef（讀取在 providers/openrouter.py） |
| GC_LIVE_JUDGE_FALLBACK | clef | 主用逾時、429、5xx、404 才換；none＝不備援（clef 鎖 Cloudflare） |
| GC_LIVE_JUDGE_FRAMES | 3 | 每一下送幾張：3＝bottom、mid、top；1＝只送 bottom |
| GC_LIVE_JUDGE_TIMEOUT_S | 3 | 一下的模型呼叫（含備援）最多等幾秒；逾時這一下不可判 |
| GC_LIVE_JUDGE_MAX_REPS | 30 | 一組最多問幾下（擋費用失控） |
| GC_LIVE_JUDGE_CONCURRENCY | 4 | 整個程序同時在問的下數；滿了不排隊 |

重試固定 0（結果晚到就沒用）。門檻（GC_JUDGE_YES_MIN、NO_MAX、VISIBLE_MIN）和一組結束後的 judge 共用，
這裡不另設。設定讀不懂丟 GCError（訊息帶變數名、不帶值以外的東西）。
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass

from groundedcoach.errors import GCError
from groundedcoach.judge.providers import JudgeProvider, get_provider
from groundedcoach.judge.settings import JudgeSettings

ON = frozenset({"1", "on", "true", "yes"})
OFF = frozenset({"", "0", "off", "false", "no"})
FRAMES = (1, 3)


def _get(env: Mapping[str, str], name: str) -> str:
    return (env.get(name) or "").strip()


def _switch(env: Mapping[str, str], name: str) -> bool:
    raw = _get(env, name).lower()
    if raw in ON:
        return True
    if raw in OFF:
        return False
    raise GCError(f"{name} 只能是 on｜off（或 1｜0），收到 {raw!r}")


def _int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = _get(env, name)
    if not raw:
        return default
    if not (raw.isascii() and raw.isdigit()) or not lo <= int(raw) <= hi:
        raise GCError(f"{name} 要是 {lo}–{hi} 的整數，收到 {raw!r}")
    return int(raw)


def _seconds(env: Mapping[str, str], name: str, default: float) -> float:
    raw = _get(env, name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise GCError(f"{name} 要是秒數，收到 {raw!r}") from None
    if not (math.isfinite(value) and 0 < value <= 30):
        raise GCError(f"{name} 要在 0–30 秒之間（不含 0），收到 {raw!r}")
    return value


@dataclass(frozen=True)
class LiveJudgeSettings:
    """測試可直接建；正式用 load_live_judge_settings()。"""

    enabled: bool = False
    provider: str = "fake"
    frames: int = 3
    timeout_s: float = 3.0
    max_reps: int = 30
    concurrency: int = 4

    def __post_init__(self) -> None:
        if self.frames not in FRAMES:
            raise GCError(f"GC_LIVE_JUDGE_FRAMES 只能是 1 或 3，收到 {self.frames}")

    def judge_settings(self) -> JudgeSettings:
        """給 judge.service 用的設定：provider、逾時換成即時的，門檻和資料夾照 GC_JUDGE_*、GC_RUNS_DIR。"""
        return JudgeSettings(provider=self.provider, timeout_s=self.timeout_s)


def load_live_judge_settings(env: Mapping[str, str] | None = None) -> LiveJudgeSettings:
    env = os.environ if env is None else env
    provider = _get(env, "GC_LIVE_JUDGE_PROVIDER") or _get(env, "GC_JUDGE_PROVIDER") or "fake"
    s = LiveJudgeSettings(
        enabled=_switch(env, "GC_LIVE_JUDGE"),
        provider=provider,
        frames=_int(env, "GC_LIVE_JUDGE_FRAMES", 3, 1, 3),
        timeout_s=_seconds(env, "GC_LIVE_JUDGE_TIMEOUT_S", 3.0),
        max_reps=_int(env, "GC_LIVE_JUDGE_MAX_REPS", 30, 1, 999),
        concurrency=_int(env, "GC_LIVE_JUDGE_CONCURRENCY", 4, 1, 64),
    )
    if s.provider == "openrouter":  # 模型名打錯要在開機（第一次用）時就知道，不要等到每一下都判不了
        from groundedcoach.judge.providers.openrouter import load_live_openrouter_settings

        load_live_openrouter_settings(env, judge=s.judge_settings())
    return s


def get_live_provider(settings: JudgeSettings) -> JudgeProvider:
    """即時用的 provider：openrouter 讀 GC_LIVE_JUDGE_MODEL／FALLBACK（不讀 GC_JUDGE_OPENROUTER_*）、不重試；
    其他 provider（fake）和一組結束後的一樣。"""
    if settings.provider == "openrouter":
        from groundedcoach.judge.providers.openrouter import (
            OpenRouterJudge,
            OpenRouterProvider,
            load_live_openrouter_settings,
        )

        return OpenRouterProvider(OpenRouterJudge(load_live_openrouter_settings(judge=settings)))
    return get_provider(settings)
