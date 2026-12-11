"""主 MCP 入口（ROY-663 D1a）：servers/ 裡的子 server 自動掛成一個 FastMCP。

啟動一律用 `python -m groundedcoach.mcp`（從 repo 根）。這個套件和官方 SDK 同名 `mcp`：
直接執行套件裡的檔、或站在 src/groundedcoach 底下跑，都會讓它蓋掉官方 SDK。
"""

from __future__ import annotations

if __name__ == "mcp":
    raise ImportError(
        "groundedcoach/mcp 被當成頂層的 mcp 載入，會蓋掉官方 MCP SDK。"
        "不要站在 src/groundedcoach 底下跑，也不要直接執行套件裡的檔；"
        "從 repo 根用 python -m groundedcoach.mcp。"
    )

import mcp as _sdk  # noqa: E402  官方 SDK（上面已擋掉被當成頂層 mcp 的情況）

from groundedcoach.mcp.main import build_main, list_components  # noqa: E402

SDK_FILE: str = _sdk.__file__  # 測試用：確認拿到的是官方 SDK，不是 src/ 底下的檔

__all__ = ["SDK_FILE", "build_main", "list_components"]
