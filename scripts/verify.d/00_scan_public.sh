#!/usr/bin/env bash
# 公開前掃描（scripts/scan_public.sh）：工作樹裡的內網位址、帳號、金鑰開頭、影片與模型檔。
# 有設 GC_SCAN_DENYLIST 才加掃 repo 外的真實字串清單（CI 上沒有，只掃通用樣式）。
# 不掃 git 歷史：CI 只拉一層歷史；帶清單、連歷史的完整掃描由主腦在本機跑（--history）。
set -u
exec bash "$(dirname "$0")/../scan_public.sh"
