#!/usr/bin/env bash
# D1i（ROY-681）展示路線全真走通：每支影片走 HTTP API 上傳到報告，檢查次數、根據率、四段、逐下檢查，
# 印各步毫秒與 LLM／決策模型呼叫。細節與檢查項見 experiments/D1i_e2e_real/e2e_real.py。
#
#   scripts/e2e_real.sh                                  3 支 CC BY 彎舉（experiments/D1i_e2e_real/videos.txt）
#   scripts/e2e_real.sh --videos my_list.txt --broken    另跑三個已知會壞的輸入
#   scripts/e2e_real.sh --out experiments/D1i_e2e_real/raw/<日期>   證據寫進 repo（寫前過守門）
#   scripts/e2e_real.sh --allow-fake                     沒影片、模型、金鑰時只驗驅動（MOCK，不是證據）
#
# 要先設：GC_VIDEO_DIR（CC BY 片）、GC_ENV_FILE（金鑰；腳本不讀、不印）；可選 GC_FIXED_CLIP（固定測試片）。
# 結束碼：0 全過；1 有檢查沒過；2 設定錯。只停自己啟動的 API（記下的 PID）。
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
export PATH="$HOME/.local/bin:$PATH"
export GC_API_OPEN=1  # D7a1 的守門合併後也跑得動（本機 127.0.0.1）
exec uv run --frozen python experiments/D1i_e2e_real/e2e_real.py "$@"
