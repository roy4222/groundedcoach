#!/usr/bin/env bash
# 公開前掃描（repo 之後轉公開，整段歷史都看得到）。
#   scripts/scan_public.sh                 掃工作樹（git 追蹤＋未忽略的檔）
#   scripts/scan_public.sh --history       另掃 `git log -p --all` 的內容與歷史上的檔名
#   scripts/scan_public.sh --path <資料夾>  掃任意資料夾（不看 git）
# 掃：私有網段與 tailnet 網段的 IPv4、帳號@主機、電子信箱（只放行 noreply；GitHub Actions 的
# `uses: owner/repo@ref` 和 `名稱@X.Y.Z` 不算帳號，但 @ 後面像 IPv4 照擋）、/Users、/home、/Volumes
# 絕對路徑、常見金鑰開頭、影片與模型檔。真實帳號、位址、影片代號放 repo 外的清單，
# 用 GC_SCAN_DENYLIST=<檔> 指過去（一行一個字串，# 開頭是註解）；有設才加掃。
# 結束碼：0 乾淨；1 有命中（列「檔案:行號: [類別]」，不印命中的字串）；2 用法錯誤。
set -u

exec "${GC_SCAN_PYTHON:-python3}" "$(dirname "$0")/scan_public.py" "$@"
