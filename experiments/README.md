# experiments：實驗結果頁

每個實驗一個資料夾，結果寫成一頁 `RESULT.md`，英文，照模板。

## 放法

- 資料夾：`experiments/<代號>_<名>/`，例：`experiments/X1a_decision_probe/`、`experiments/X4c_pi_pose/`。
  - 代號用票面寫的實驗代號（例 `X1a`）；沒有代號就用三位數流水號（例 `001_pi_fps`）。
  - 名字用英文小寫與 `_`。同一個代號只開一個資料夾。
- 開新實驗：複製 `experiments/_template/`，改資料夾名，再填 `RESULT.md`。
- `RESULT.md` 四段都要有：**Question**、**Setup**、**Numbers**、**Conclusion**。
  - Setup 一定要寫 machine、network、versions、date、commit。期中的 Pi 量測只留 CSV、缺這些條件，之後沒辦法比。
  - Numbers 沒量到的格子寫 `TBD`，不要留白、不要用猜的。
- 原始資料（CSV、log）放同一個資料夾，在 `RESULT.md` 的 Numbers 段列出檔名。
- 不放影片、模型檔、主機名、IP、帳號：CI 的公開前掃描會擋（`scripts/scan_public.sh`）。
