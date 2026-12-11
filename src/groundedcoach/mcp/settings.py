"""MCP 入口的設定（config.Settings 已凍結，MCP 的設定放這裡）。

變數名與說明見 env.d/D1a.env；測試用 McpSettings(...) 直接建，不碰環境變數。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from groundedcoach.config import PACKAGE_DIR, load_settings
from groundedcoach.errors import GCError

SERVERS_DIR = PACKAGE_DIR / "mcp" / "servers"  # 子 server 檔預設放這裡
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise GCError(f"{name} 要是整數，拿到 {raw!r}") from None


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    return Path(raw).expanduser() if raw else default


@dataclass(frozen=True)
class McpSettings:
    """主 MCP server 的設定。

    transport 不讀環境變數：`python -m groundedcoach.mcp --transport` 會設成 "stdio" 或 "http"，
    讓安裝點（install(main, state)）看得到這次用哪種方式啟動。其他呼叫 build_main() 的地方
    沒設就是 None（未知）：對外提供 HTTP 的呼叫方（例 D1e 把 /mcp 掛進 API）要傳
    transport="http"；安裝點遇到 None 要當成可能對外（例 D1g 一樣要求 token），不能當 stdio 放行。
    """

    servers_dir: Path = field(default_factory=lambda: _env_path("GC_MCP_SERVERS_DIR", SERVERS_DIR))
    transport: str | None = None
    host: str = field(default_factory=lambda: os.environ.get("GC_MCP_HOST") or DEFAULT_HOST)
    port: int = field(default_factory=lambda: _env_int("GC_MCP_PORT", DEFAULT_PORT))
    # 稽核檔等執行產物的資料夾；預設同 config.Settings.runs_dir（GC_RUNS_DIR）
    runs_dir: Path = field(default_factory=lambda: load_settings().runs_dir)


def load_mcp_settings() -> McpSettings:
    return McpSettings()
