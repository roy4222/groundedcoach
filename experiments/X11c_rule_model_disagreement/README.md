# X11c 怎麼跑（ROY-686 步驟 2）

結果頁：[RESULT.md](RESULT.md)（英文）。這裡是 Mac mini 上的步驟。

## 1. 準備

- X0 的清單已在 repo：`--mendeley-x0 experiments/X0_mendeley/raw`（`manifest.csv`、`summary.json`；
  排掉內容重複的影片後，彎舉＋深蹲 275 支）。只用影片清單和 good／bad，不用 X0 切的每一下
  （`reps.csv` 抽查 18%，修好前不用）；每一下照這次服務自己的計次。
- Mendeley 影片解壓在資料磁碟上（`--mendeley-root` 指過去）；期中影片在 `GC_VIDEO_DIR`。
- 服務用 `GC_API_RUNNER=orchestrator GC_API_OPEN=1 uv run python -m groundedcoach.api`（D1e，埠 `GC_API_PORT`，預設 8080；
  只在本機跑。預設的 runner 是 fixture，回的是範例報告，會被當成假資料擋掉）：
  真姿勢模型、真決策模型；D1i 的 `scripts/e2e_real.sh` 合併後照它開也可以。開之前先設
  `GC_JUDGE_CACHE_DIR=experiments/X11c_rule_model_disagreement/raw/<run>/judge_cache`
  （和下面 `--run` 同一個名字），決策模型的原始回應就直接存進 raw/（快取本身不存影像、不存金鑰）。
- 決策模型用 ROY-611 選的主用；還沒結論就用 12/10 的暫定（主用 Gemini Decision 1、備援 Jev）。
  Clef-flash 要鎖供應商（`GC_JUDGE_OPENROUTER_PINS`），沒鎖的結果表裡不算。

## 2. 跑

```bash
uv run python experiments/X11c_rule_model_disagreement/run.py --api <服務網址> --run <run> \
  --mendeley-x0 <X0 輸出資料夾> --mendeley-root <資料集根目錄> \
  --samples experiments/X11b_intercept_rate/samples_midterm_cc.csv --machine "Mac mini M4"
```

- 先用 `--limit 3` 試跑（期中 CC BY、Boss 各 3 支；Mendeley 每個動作的 good、bad 各 3 支），看表出得來、`FAKE` 沒出現，再全跑。
- 彎舉、深蹲可用的 Mendeley 影片約 275 支（扣掉重複的）；每下 1 次決策模型呼叫，
  12/10 實測每次 0.00002–0.00014 美元，幾千下合計約 0.5 美元內，在 Boss 同意的上限內。
- Boss 的影片：另做一份樣本清單（`category` 填 `boss`），**分開跑一次**：服務重開、
  `GC_JUDGE_CACHE_DIR` 改指 `raw/<run>/private/judge_cache`，再用同一個 `--run` 只給這份 `--samples`。
  不分開的話，Boss 影片的決策模型回應會混進公開的 `judge_cache/`。結果放 `raw/<run>/private/`，
  不進 repo，結果頁只寫數字（另一組標記）。

## 3. 算表

```bash
uv run python experiments/X11c_rule_model_disagreement/run.py --from-cache
```

不打 API、不呼叫模型；同一個 commit 跑幾次數字都一樣。reviewer 重算一次、比對數字。

## 4. 進 repo 之前

`raw/<run>/`（`private/` 以外）要 commit；先跑
`GC_SCAN_DENYLIST=<denylist> scripts/scan_public.sh` 到 0 hit。
