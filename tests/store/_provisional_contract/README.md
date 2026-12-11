# 臨時合約（ROY-675 專用，C1c 合併後刪掉）

C1c（ROY-650）還沒合併，`contracts/` 沒有 UserProfile。這裡照 C1c 票面的欄位手寫最小版的
`user_profile.schema.json` 與範例檔（3 位示範使用者＋1 份沒填背景的預設），讓 D5a 先開發。
身高、體重的下限（>0）是 PM 12/11 的決定，已請 C1c 補進合約。

`tests/store/_contract.py` 會先複製真的 `contracts/`，只有真的沒有的檔才從這裡補。
C1c 合併後：刪掉整個資料夾，`_contract.py` 就只剩複製。
