# X5：彎舉題庫實測

彎舉影片每支取 3 下、每下 3 張關鍵幀，用 `bicep_curl/questions.json` 問主用決策模型。
輸出一頁對照頁（關鍵幀縮圖＋每題答案）和一張逐下紀錄表。人看完在紀錄表填「合理／不合理／看不出來」，
再彙整成 [RESULT.md](RESULT.md) 的表。題目為什麼這樣問：`docs/standards/bicep_curl.md`。

不做的事：不比三家（X1b）、不校正門檻（X1b）、不出下放速度的題（靜態圖看不出來）。

## 先準備

1. 這幾張票要合併進來（ROY-606 已在 2026-12-11 合併）：
   - ROY-656（D2a3）：`gc analyze --json` 的 session 頂層有 `keyframes`，每下 3 張 JPEG。沒有它，每支影片都會被跳過。
   - ROY-606（D3a，已合併）：`groundedcoach.judge`（Form Judge 的 provider 介面）。`--provider fake` 用它的假模型，不用金鑰就能試流程。
   - ROY-607（D3b）：OpenRouter 的 provider。沒有它只能用假模型試流程；`--provider` 給不存在的名字會列出可用的 provider（結束碼 2）。
2. 主用模型：12/18 前暫定 Gemini Decision 1（ROY-599 12/10 的決定）。provider 名稱和選模型的變數照 D3b 的 `env.d/D3b.env`；
   `--provider` 不給時用 `GC_JUDGE_PROVIDER`。金鑰照 D3b 的規則從環境檔載入；不要打在指令列上、不要印出來。
3. 影片（都不進 repo）：
   - 5 支 CC BY 彎舉影片（`docs/standards/SOURCES.md` 的 `bicep_curl/` 那幾列），在 `$GC_VIDEO_DIR/bicep_curl/`（各機器的 `GC_VIDEO_DIR` 自己設）。
   - Boss 的 2 支（10/30 自錄、12/10 側面近拍）。放在另一個資料夾，一起用 `--videos` 傳進來。
   - 檔名對得上 SOURCES.md 的算 CC BY，用檔名當代號；其他一律當私人影片，代號是 `private1`、`private2`（照檔名排序），彙整裡不出現檔名、不放影格。
   - 12/10 的近拍影片用 MoveNet Lightning 算 0 下、Thunder 算 5 下。算 0 下的影片會出現在 `WARN`，換姿勢模型重跑分析。
4. 費用：7 支 × 3 下 = 21 次呼叫。照 ROY-607 的估計（3 張圖＋5 題，Gemini 約 0.00037 美元），一輪約 0.01 美元。
   累計到 `--max-cost-usd`（預設 0.05）就停。

## 跑

在 repo 根目錄：

```bash
# 1. 分析影片、挑下、問模型
uv run python experiments/X5_questions/run.py ask \
  --videos "$GC_VIDEO_DIR/bicep_curl" <Boss 影片的資料夾> \
  --provider <D3b 的 provider 名稱>
echo "exit=$?"
```

輸出資料夾預設是 `$GC_RUNS_DIR/X5_questions/<開始時間>/`（`runs/` 不進 repo），可用 `--out` 指定：

| 檔案 | 內容 |
|---|---|
| `reps.json` | 挑到的每一下：影片代號、授權、第幾下、拍攝角度、3 張關鍵幀的路徑 |
| `runs/` | `gc analyze` 的 session 和關鍵幀（`GC_RUNS_DIR` 指到這裡） |
| `answers.jsonl` | 每問一下寫一行：模型、供應商、費用、耗時、每題的各選項機率、選擇、判定、沒問的題（角度不適用） |
| `sheet-<run>.html` | 對照頁：每一下的 3 張關鍵幀＋每題的答案。用瀏覽器開 |
| `review-<run>.csv` | 逐下紀錄表，給人填 |

每一下印一行（格式示意，不是真的結果）：

```text
34side_dumbbell_kimmerle_yt-P8MNX2ocp2U rep=4 view=34 model=google/gemini-decision-1 error=None latency_ms=812.0 whole_body_in_frame=in_frame arm_visible=true upper_arm_swing=none torso_swing=none top_range=full
```

答案的寫法：選中的選項機率 ≥ 0.7 就是那個選項（例 `none 0.82`）；不到 0.7 寫 `cannot_tell (none 0.55)`；
`— (view)` 是這個角度不問；`error: …` 是模型出錯或逾時。門檻跟著 `GC_JUDGE_YES_MIN`、`GC_JUDGE_NO_MAX`（ROY-606）。

改了措辭要重問同一批下：用同一個 `--out` 再跑一次 `ask`。資料夾裡已有 `reps.json` 就不重跑分析，`answers.jsonl` 多一輪（新的 run id）。

## 看、填紀錄表

1. 開 `sheet-<run>.html`，一下一下看。
2. 在 `review-<run>.csv` 的 `<題號>_human` 欄填 `合理`、`不合理` 或 `看不出來`（也收 `ok`、`wrong`、`unsure`）。
   `— (view)` 的格子留白。`reviewer` 一定要填是誰看的；`notes` 寫不合理的原因。
3. 看的人是 AI 時，`reviewer` 照實寫（例：`Claude（AI，非人工）`），RESULT.md 也照寫，不能寫成「已驗證」。

## 彙整

```bash
uv run python experiments/X5_questions/run.py summarize \
  --out <ask 的輸出資料夾> --frames-out experiments/X5_questions/frames
echo "exit=$?"
```

寫出 `summary-<run>.md`：每題的答案分布（判定、門檻前的最高選項和平均機率、人看的結果）、逐下紀錄表、標「不合理」的例子。
`--frames-out` 把標「不合理」的 CC BY 關鍵幀縮到 180 px 高複製過去，連同作者和網址一起列出；私人影片只有文字。
圖的連結相對於 RESULT.md，所以在 summary 檔裡點不開，貼進 RESULT.md 才看得到。
彙整的題號照那一輪問的時候的題庫（`--run` 指舊的一輪也一樣），改過題號也對得上。
把 summary 的表貼進 RESULT.md 的 Numbers，再寫 Conclusion 和改過的措辭（改前改後）。

## 結束碼

| 指令 | 0 | 1 | 2 |
|---|---|---|---|
| `ask` | 每一下都問到 | 有一下模型出錯，或有影片被跳過、下數不夠，或撞到費用上限 | 參數、題庫、provider 名字不存在、沒有任何一下可問 |
| `summarize` | 至少 20 下有填 `reviewer` | 有人看過的不到 20 下 | 紀錄表填了不認得的值、沒有 `answers.jsonl` |

## 離線測試

假的分析（真的寫 JPEG）＋假模型，不打 API、不用影片：

```bash
uv run pytest experiments/X5_questions -q
```
