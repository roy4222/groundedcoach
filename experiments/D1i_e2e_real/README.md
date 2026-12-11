# D1i_e2e_real（ROY-681 步驟 1）

展示路線全真走通的驅動與結果頁。

| 檔案 | 用途 |
|---|---|
| `e2e_real.py` | 驅動：每支片走 HTTP API 上傳到報告，逐項檢查、記各步毫秒與呼叫費用。入口是 `scripts/e2e_real.sh` |
| `videos.txt` | 預設 3 支 CC BY 彎舉片（相對 `GC_VIDEO_DIR`） |
| `test_e2e_real.py` | 驅動的測試（假 HTTP API＋main 上的合約範例報告）；`uv run pytest -q experiments/D1i_e2e_real` |
| `RESULT.md` | 結果頁（英文）；真跑前全是 TBD |
| `raw/<日期>/` | 真跑的證據（`--out` 指過來；寫前過守門：主機路徑、金鑰樣式） |

展示前要跑的指令清單在 `docs/dev/demo-checklist.md`。`--allow-fake` 只驗驅動本身，不是證據。
