#!/usr/bin/env bash
# 合約資料（ROY-677 D1c，scripts/contract_check.py）：contracts/fixtures 的每份範例檔、
# 假站回的每一份資料（經 MCP client 實際呼叫），都用合約匯出的 JSON Schema 驗。
# 還沒匯出 schema 的只印 SKIP，不算失敗。
set -u
uv run --no-sync python scripts/contract_check.py --all-fixtures || exit $?
exec uv run --no-sync python scripts/contract_check.py --all-stubs
