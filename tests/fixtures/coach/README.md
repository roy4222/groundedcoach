# D6a 測試用資料（ROY-654）

- `policy_*.json`：照 C1c（ROY-650）票面的 Policy 欄位寫的三份 policy（新手、有肩傷的中階、老手）。
  C1c 的 `contracts/fixtures/policy/` 合併後改用那三份。
- `rest_advice.json`：照 C1c 的 RestAdvice 欄位（seconds、basis、reason）。
- session 用合約的 `contracts/fixtures/session/bicep_curl.json`；judge 結果用 `contracts/fixtures/judge_result/`。
- `side_curl_1213.json`（ROY-759）：12/13 真後端分析 CC BY 側面彎舉示範片那一場的事實，精簡成最小輸入：
  session（10 下、斜側面）、決策模型逐下的答案、policy、休息建議、當時 Coach 語言模型的原始輸出。
  `tests/agents/test_report_1213.py` 用它走 50 → 60 → 62 三站，驗報告通過合約、「做得好」不自相矛盾、中文報告沒有英文句。
