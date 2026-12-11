#!/usr/bin/env bash
# MCP 名字比對（ROY-677 D1c，scripts/mcp_names_check.py）：主 server 掛載後的
# tool、resource、resource 模板、prompt 和命名表 contracts/mcp/ 逐一比名字與唯讀標示。
# 照平常啟動的方式建主 server；GC_MCP_STUBS=off 時缺的元件不補，這裡會紅。
set -u
exec uv run --no-sync python scripts/mcp_names_check.py
