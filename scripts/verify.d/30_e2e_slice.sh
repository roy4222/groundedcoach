#!/usr/bin/env bash
# D1f（ROY-633）上傳到報告整條路：合成影片 → API → 202 → done → 報告過合約檢查、步驟、MCP、進度、平行時間。
# 本體是 scripts/e2e_slice.sh（可單獨跑）；不需要金鑰，還沒做好的元件由 D1c 假站補。
set -u
exec bash scripts/e2e_slice.sh
