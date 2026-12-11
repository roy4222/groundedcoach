# 臨時合約（ROY-682 專用，C1 合併後刪掉）

C1（ROY-618）還沒合併，`contracts/` 不存在。這裡照 C1 票面的欄位手寫最小版的
JobStatus、ProgressEvent、Report（只嚴格檢查 trace），讓 D1e 先開發。

C1 合併後：刪掉整個資料夾，`tests/api/conftest.py` 改指 `contracts/`，
`FixtureRunner` 的範例檔名改成 C1 實際的檔名，用真的 schema 重跑。
