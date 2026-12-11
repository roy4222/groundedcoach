"""每個用途（role）一組 LLM 設定（X16，ROY-665）。config.Settings 已凍結，新設定都放這裡。

用途：
- coach、rewrite：要嚴格 JSON、要快 → `achat_json`；主用 Qwen 鎖 Alibaba、備援 DeepSeek 鎖
  DeepInfra（12/11 Boss 定案）；關思考。
- system1：期中的簡單教練對照組 → `chat`；固定讀 `Settings.llm_model`（和期中同一顆），
  請求只送 model 與 messages，不走備援。

環境變數（<ROLE> 是 COACH／REWRITE／SYSTEM1）：
  GC_LLM_<ROLE>_MODEL              主用模型（system1 預設＝Settings.llm_model）
  GC_LLM_<ROLE>_FALLBACK           備援模型；設成空字串＝不要備援（system1 一律沒有備援）
  GC_LLM_<ROLE>_PROVIDER           主用鎖一家供應商（OpenRouter 的 slug，例 alibaba、deepinfra/fp8）；
                                   沒設時：主用是預設的 Qwen 才鎖 alibaba；設成空字串＝不鎖
  GC_LLM_<ROLE>_FALLBACK_PROVIDER  備援鎖一家供應商；沒設時：備援是預設的 DeepSeek 才鎖
                                   deepinfra/fp8；設成空字串＝不鎖
  GC_LLM_<ROLE>_BASE_URL           預設 Settings.llm_base_url
  GC_LLM_<ROLE>_KEY_ENV            金鑰所在的環境變數「名稱」（預設 OPENROUTER_API_KEY）；值不進這裡
  GC_LLM_<ROLE>_REASONING          on／off（預設 off）
  GC_LLM_<ROLE>_MAX_TOKENS、GC_LLM_<ROLE>_TIMEOUT（秒）、GC_LLM_<ROLE>_TEMPERATURE
system1 只看 MODEL 與 BASE_URL（預設 Settings.llm_model、Settings.llm_base_url）；金鑰固定
OPENROUTER_API_KEY，其他變數對它沒有作用。請求 body 只有 model 與 messages，和期中一模一樣。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from groundedcoach.config import Settings
from groundedcoach.errors import GCError

ROLES: tuple[str, ...] = ("coach", "rewrite", "system1")
JSON_ROLES: tuple[str, ...] = ("coach", "rewrite")

# Boss 12/10 決定；X16 量測（experiments/X16_report_llm/RESULT.md）後只改這幾行與 env.d/X16.env。
DEFAULT_PRIMARY_MODEL = "qwen/qwen4-35b-a3b"
# 12/11 PM 代 Boss 決定：主用鎖 Alibaba（量測 20/20、中位 2.38 秒、編造規則代號 0 次）
DEFAULT_PRIMARY_PROVIDER = "alibaba"
DEFAULT_FALLBACK_MODEL = "deepseek/deepseek-v4.1-flash-1017"
# 12/11 Boss 定案：備援鎖 DeepInfra（量測 20/20、中位 1.68 秒、編造規則代號 0 次）
DEFAULT_FALLBACK_PROVIDER = "deepinfra/fp8"
DEFAULT_KEY_ENV = "OPENROUTER_API_KEY"
DEFAULT_TIMEOUT_SEC = {"coach": 20.0, "rewrite": 15.0}
DEFAULT_MAX_TOKENS = {"coach": 1500, "rewrite": 300}
DEFAULT_TEMPERATURE = 0.2  # 和 X16 量測（含 12/10 第 0 輪）同一個值


@dataclass(frozen=True)
class RoleSettings:
    role: str
    model: str
    fallback_model: str | None
    base_url: str
    api_key_env: str = DEFAULT_KEY_ENV
    structured: bool = True  # True：json_schema＋關思考＋provider 偏好；False：只送 model、messages
    reasoning: bool = False  # 送 reasoning.enabled 的值
    provider: str | None = None  # 主用鎖定的供應商（order=[p]、allow_fallbacks=false）
    fallback_provider: str | None = None
    max_tokens: int | None = None
    timeout_sec: float = 20.0
    temperature: float | None = None


def _get(env: Mapping[str, str], role: str, key: str) -> str | None:
    """回傳 GC_LLM_<ROLE>_<KEY> 的值；沒設回 None（空字串照回，代表「明確不要」）。"""
    return env.get(f"GC_LLM_{role.upper()}_{key}")


def _opt(raw: str | None) -> str | None:
    return (raw.strip() or None) if raw is not None else None


def _bool(raw: str | None, default: bool) -> bool:
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in ("1", "true", "on", "yes"):
        return True
    if val in ("0", "false", "off", "no"):
        return False
    raise GCError(f"llm settings: expected on/off, got {raw!r}")


def _num(raw: str | None, cast, default):
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw)
    except ValueError:
        raise GCError(f"llm settings: not a number: {raw!r}") from None


def load_role_settings(
    role: str, settings: Settings, env: Mapping[str, str] | None = None
) -> RoleSettings:
    if role not in ROLES:
        raise GCError(f"unknown llm role {role!r}; use one of {list(ROLES)}")
    env = os.environ if env is None else env
    base_url = _opt(_get(env, role, "BASE_URL")) or settings.llm_base_url
    key_env = _opt(_get(env, role, "KEY_ENV")) or DEFAULT_KEY_ENV
    if role == "system1":
        return RoleSettings(
            role=role,
            model=_opt(_get(env, role, "MODEL")) or settings.llm_model,
            fallback_model=None,
            base_url=base_url,
            api_key_env=key_env,
            structured=False,
        )
    fallback_raw = _get(env, role, "FALLBACK")
    fallback_model = DEFAULT_FALLBACK_MODEL if fallback_raw is None else _opt(fallback_raw)
    fallback_provider_raw = _get(env, role, "FALLBACK_PROVIDER")
    if fallback_provider_raw is not None:
        fallback_provider = _opt(fallback_provider_raw)
    elif fallback_model == DEFAULT_FALLBACK_MODEL:
        fallback_provider = DEFAULT_FALLBACK_PROVIDER
    else:
        fallback_provider = None  # 換了備援模型沒指定供應商：不套預設的鎖
    model = _opt(_get(env, role, "MODEL")) or DEFAULT_PRIMARY_MODEL
    provider_raw = _get(env, role, "PROVIDER")
    if provider_raw is not None:
        provider = _opt(provider_raw)  # 有設就照設的（空字串＝不鎖）
    else:
        # 預設的鎖只配預設的模型：換了模型沒指定供應商就不鎖（Alibaba 不一定有那顆）
        provider = DEFAULT_PRIMARY_PROVIDER if model == DEFAULT_PRIMARY_MODEL else None
    return RoleSettings(
        role=role,
        model=model,
        fallback_model=fallback_model,
        base_url=base_url,
        api_key_env=key_env,
        structured=True,
        reasoning=_bool(_get(env, role, "REASONING"), False),
        provider=provider,
        fallback_provider=fallback_provider,
        max_tokens=_num(_get(env, role, "MAX_TOKENS"), int, DEFAULT_MAX_TOKENS[role]),
        timeout_sec=_num(_get(env, role, "TIMEOUT"), float, DEFAULT_TIMEOUT_SEC[role]),
        temperature=_num(_get(env, role, "TEMPERATURE"), float, DEFAULT_TEMPERATURE),
    )


def load_all_roles(settings: Settings, env: Mapping[str, str] | None = None) -> dict:
    return {r: load_role_settings(r, settings, env) for r in ROLES}
