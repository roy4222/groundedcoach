# X1b 三家決策模型比較：怎麼重跑

結果與做法看 [RESULT.md](RESULT.md)（英文）。這頁只寫怎麼跑。

> **注意**：X0 切每一下抽查 18%，數字僅供流程驗證（彎舉 27.6%、深蹲 4.8%，目標 ≥90%）。
> `run.py` 會讀 X0 的 `spotcheck/review.csv`：沒達到 90%（或找不到）就在輸出最上面標 Provisional，
> 印出 `x1b: PROVISIONAL：…`，這時不下結論、不改預設值。

## 要先有的東西

| 東西 | 從哪來 | 預設位置 |
|---|---|---|
| X0 輸出：`manifest.csv`、`summary.json`、`reps.csv` | ROY-609 的 `groundedcoach.evalkit.build` | `$GC_RUNS_DIR/x0_mendeley`（`--x0`） |
| X0 姿勢快取 | 同上 | `<x0>/pose_cache`（`--cache-dir`）；沒有就照時間挑關鍵幀，表上會寫 `pick=time` |
| 資料集影片 | Mendeley（CC BY 4.0），不進 repo | `$GC_MENDELEY_DIR`（`--root`） |
| X2 結果 | ROY-610 的 `experiments/X2_rule_baseline/results.json` | `--x2-results` |
| OpenRouter 金鑰 | 環境檔（`GC_ENV_FILE`）或 `OPENROUTER_API_KEY` | 程式自己讀，不印 |

Clef-flash 一定要鎖供應商（預設 `clef=cloudflare`）。設了 `GC_JUDGE_OPENROUTER_PINS=clef=none` 會直接結束碼 2。

## 步驟

```bash
# 1. 先看要問幾次、大概多少錢（不打 API）
uv run python experiments/X1b_decision_models/run.py --dry-run --x0 <X0> --root <資料集>

# 2. 真的跑（上限 3 美元；接近上限就停，只讀快取，照實寫跑到哪）
uv run python experiments/X1b_decision_models/run.py --budget-usd 3 --x0 <X0> --root <資料集>

# 3. 再跑一次：全部走快取，最後一行 x1b: digest=… 要和第 2 步一樣，raw/runs.jsonl 這一列 live_calls=0
uv run python experiments/X1b_decision_models/run.py --budget-usd 3 --x0 <X0> --root <資料集>
```

快取只存成功的回應（HTTP 200 而且有答案）。第 2 步有失敗的呼叫（逾時、429、5xx，看 `results.json` 的
`call_failed`）時，第 3 步會再打一次那幾個，`live_calls` 不是 0、數字也可能變：照實寫，再跑到兩次一樣為止。
`--cache-only` 時這些會算成 not_run。

跑完會改這幾個檔（都要 commit）：`results.json`、`RESULT.md` 標記中間那段、`raw/calls.csv`、`raw/runs.jsonl`。
關鍵幀 JPEG 和原始回應快取在 `--work`（預設 `$GC_RUNS_DIR/x1b_decision_models`），不進 repo。

最後印出的 `x1b: GC_JUDGE_…: 舊 → 新` 是建議的預設值。程式不改原始碼：照它手改
`src/groundedcoach/judge/settings.py`（門檻）和 `src/groundedcoach/judge/providers/openrouter.py`（主用、備援），
改前改後填進 RESULT.md 的表。

## 常用選項

| 選項 | 意思 |
|---|---|
| `--reps-per-video N` | 每支影片抽幾下（預設 3；0＝全部，費用約變 3 倍以上） |
| `--models gemini,jev,clef`、`--frames 1,2,3` | 只跑其中幾組 |
| `--concurrency N` | 同時幾個請求（預設 4） |
| `--cache-only` | 不打 API，只用快取重算表（沒金鑰的機器用） |
| `--mock` | 假的 HTTP 回應跑完整條流程，輸出全寫到 `--work/mock`，不碰 repo 的結果檔；數字沒有意義 |

## 測試

```bash
uv run pytest -q experiments/X1b_decision_models/test_run.py
```

合成小影片＋假 API（看顏色作答），不需要資料集和金鑰。`scripts/verify` 的 pytest 只收 `tests/`，這個檔要另外跑。
