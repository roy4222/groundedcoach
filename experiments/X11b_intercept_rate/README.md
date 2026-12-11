# X11b 怎麼跑（ROY-686 步驟 1）

結果頁：[RESULT.md](RESULT.md)（英文）。這裡是 Mac mini 上的步驟。

## 1. 跑影片（要真模型，只能在 Mac mini）

1. 服務用 `GC_API_RUNNER=orchestrator GC_API_OPEN=1 uv run python -m groundedcoach.api`（D1e，埠 `GC_API_PORT`，預設 8080；
   只在本機跑。預設的 runner 是 fixture，回的是範例報告，會被當成假資料擋掉）：
   真姿勢模型、真決策模型、真語言模型；D1i 的 `scripts/e2e_real.sh` 合併後照它開也可以；
   `GC_VIDEO_DIR` 指到期中測試影片的資料夾。金鑰由程式載入，不要印。
2. 跑：

   ```bash
   uv run python experiments/X11b_intercept_rate/run.py --api <服務網址> \
     --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
   ```

   每支影片經 API 上傳一次（帶 `compare=true`），存到 `raw/<run>/`。跑完會從 `GC_RUNS_DIR`
   把這幾場的 `llm_calls.jsonl`、`judge_calls.jsonl` 篩進來。花費：9 支影片，每支 1 次 System 1
   加報告本身的呼叫，遠低於 0.1 美元。
3. 有用到假站或假模型的場次，輸出會印 `FAKE`，表裡不算。看到就停下來查，不要加 `--allow-fake`。
4. Boss 的影片：另做一份樣本清單（`category` 填 `boss`，`video` 寫相對 `GC_VIDEO_DIR` 的路徑），
   用 `--samples` 再跑一次、同一個 `--run`。結果放 `raw/<run>/private/`，不進 repo。

## 2. 標句子（兩位組員，各自獨立）

1. 打開 `raw/<run>/label_sheet.md`：每場的數據（次數、視角、每下的數字與旗標）和要標的句子。
   這份不含查核結果，標的時候不要去看 `sentences.csv`。
2. 各自複製一份 `raw/<run>/to_label.csv`，填 `is_wrong`（1 錯、0 對）、錯的才填 `error_type`
   （hallucination、logic_error、prompt_injection、context_loss、counting_error）、`annotator` 填自己的名字。
   兩人不要討論。每人約 1 小時。
3. 兩份的資料列（不要表頭）接到 `eval/labels/system1_claims.csv` 後面。
4. Boss 的句子：用 `raw/<run>/private/label_sheet.md`、`private/to_label.csv`，標完接到
   `raw/<run>/private/system1_claims.csv`（同樣欄位，要有表頭；不進 repo）。放進公開那份會結束碼 2。

## 3. 算表、抽查

```bash
uv run python experiments/X11b_intercept_rate/run.py --from-cache
```

- 不打 API、不呼叫模型；同一個 commit 跑幾次數字都一樣。會更新 `RESULT.md` 標記之間的表；
  有 Boss 的影片才更新 X11b-BOSS 那段（只有數字）。
- 語言模型沒回、用內建訊息的報告（`meta.llm_fallback`）表 2 另列一欄，句子不算。
- 標註的句子編號或原文和這一輪對不上 ⇒ 結束碼 2，列出是哪幾句。
- 主數字只算兩人都標、而且意見一致的句子（PM 12/11）；不一致的另列，附兩人各自的數字。
- reviewer 照 `raw/<run>/spotcheck.md`（固定種子抽 10 句）核對標註和裁定，最後一欄寫 OK 或問題。

## 4. 進 repo 之前

`raw/<run>/`（`private/` 以外）要 commit；先跑
`GC_SCAN_DENYLIST=<denylist> scripts/scan_public.sh` 到 0 hit。
