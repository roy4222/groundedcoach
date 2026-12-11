"""儲存層（ROY-675 D5a）：分析結果、報告、使用者背景存得住、拿得回來。不設資料庫，全是 JSON 檔。

  json_store.JsonStore   一個 key 一個檔；原子寫入、檔案鎖、索引
  sessions.SessionStore  分析輸出（只讀）、報告、每位使用者的索引
  profiles.ProfileStore  使用者背景（API 和 MCP 共用同一個驗證）
  settings.StoreSettings GC_DATA_DIR、GC_RUNS_DIR、GC_STORE_LOCK_TIMEOUT

資料位置：$GC_DATA_DIR/users/<user_id>/（背景、報告、索引）；分析輸出在 $GC_RUNS_DIR/sessions/
（Vision 寫、這裡讀）。user_id 不是登入：任何人帶 user_id 都拿得到資料（對外守門在 D7a1）。

MCP 的子 server 在 groundedcoach/mcp/servers/{session,profile}.py；HTTP 在 api/routes/profile.py。
預先登記的加掛模組（存在才載入，各自提供 register(server)，見 register_plugins）：
  groundedcoach.store.weekly  D5b1：session_weekly_stats
  groundedcoach.store.rest    D5a3：session_rest_advice
  groundedcoach.store.policy  D5a3：profile_get_policy
"""

from __future__ import annotations

import importlib
from collections.abc import Iterable
from typing import Any

from groundedcoach.errors import GCError


def register_plugins(server: Any, names: Iterable[str]) -> list[str]:
    """名單上的模組存在才 import，呼叫它的 register(server)；回實際載入的模組名。

    模組不存在就跳過（命名表上的工具由 D1c 的假站補）；模組在、但它 import 的東西壞了照樣丟出。
    """
    loaded: list[str] = []
    for name in names:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as e:
            if e.name == name:
                continue
            raise
        register = getattr(module, "register", None)
        if not callable(register):
            raise GCError(f"{name} 存在但沒有 register(server)")
        register(server)
        loaded.append(name)
    return loaded
