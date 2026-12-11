# 臨時合約（ROY-682 專用，C1 步驟 2 合併後刪掉）

C1 步驟 1（job、session）已經在 `contracts/`。步驟 2（Report）還沒合併，這裡只留
照 C1 票面手寫的最小版 Report schema（只嚴格檢查 trace）和一份範例報告。

`tests/api/conftest.py` 每個 schema 檔先找 `contracts/schema/`，沒有才用這裡的；
fixture runner 的範例檔放在測試時合成的資料夾（真的 session ＋這裡的 report）。

C1 步驟 2 合併後：刪掉整個資料夾，`FixtureRunner.REPORT_FIXTURE` 改成實際檔名，重跑測試。
