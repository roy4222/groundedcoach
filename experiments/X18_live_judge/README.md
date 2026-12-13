# X18：每一下即時問決策模型（ROY-781）

Boss 12/13 定了：錄影時每做完一下，規則和決策模型都要即時判斷這一下，決策模型要經 MCP 呼叫。
現在決策模型只在一組做完後才問（固定流程的 40_judge 站）。這個實驗量「每一下問一次」要多久、花多少、經 MCP 多多少，
以及模型的答案和後端規則一不一致。結果在 [RESULT.md](RESULT.md)，接上即時的設計在 [DESIGN.md](DESIGN.md)。

## 要回答的問題

1. 延遲和花費：Kimmerle 範例片的 10 下，每下送 1 張和 3 張關鍵幀，每家決策模型都問。分兩條路量，算出 MCP 多加的延遲：
   - **直接**：`OpenRouterJudge.ask()`。
   - **經 MCP**：主 MCP server（`build_main()`）掛的 `judge_ask_rep`，用 `fastmcp.Client(main)` 記憶體內連線，和固定流程（`agents/runner.open_mcp`）同一種接法。
2. 和規則一致嗎：同樣這 10 下，用 C8 的 `arbitration.cross_check`（裡面就是 `model_verdict`）逐下、逐條規則比。
3. OpenRouter Decisions 有沒有 GPT 系列的決策模型。有的話一起量。
4. 怎麼接上即時（設計，見 DESIGN.md）。
5. 建議用哪一家、每下幾張、要不要備援。

## 方法

| 項目 | 做法 |
|---|---|
| 影片 | `bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4`（即時頁的範例片），從 demo-live 唯讀複製到 `mktemp -d` |
| session 與關鍵幀 | `run.py` 用正式 CLI `python -m groundedcoach.cli analyze --exercise bicep_curl` 分析（MediaPipe full，正式預設），session 和關鍵幀寫進暫存資料夾 |
| 關鍵幀 | 照現有的挑法（D2a3，`vision/keyframes.py`）：每下 bottom、mid、top。1 張＝bottom（同 `GC_KEYFRAME_STRATEGY=bottom`）；3 張的順序照 session 的順序（bottom、mid、top），和 40_judge 送的一樣 |
| 題目 | 照 `service.ask_rep`：題庫全部題目，拿掉這一下的角度不適用的（34 度側面不問只適用正面的 `elbow_flare`），共 5 題 |
| 模型 | `gemini`＝google/gemini-decision-1、`jev`＝typesafe/jev-1.14、`clef`＝cloudflare/clef-flash（鎖 Cloudflare，正式預設）、`gpt`＝openai/gpt-6-luna-decisions |
| gpt | 正式程式的 `openrouter.MODELS` 只認前三家；`run.py` 在自己的程序裡補上 `gpt`（`register_gpt`），沒改 `src/` |
| 快取 | `GC_JUDGE_CACHE=refresh`：每次都真的打 API，原始回應照樣存（存進暫存資料夾，再複製到 `raw/`） |
| 備援、重試 | 不備援（`FALLBACK=none`）、不重試（`RETRIES=0`）：每一筆都是一次 HTTP 請求，失敗就記成失敗 |
| 逾時 | `GC_JUDGE_TIMEOUT_S=10`（正式預設）。`OpenRouterJudge` 每次請求最多用（10−0.5）÷2＝4.75 秒 |
| 順序 | 一下一下、一張數一張數、一家一家；同一組（同一下、同張數、同一家）兩條路輪流先打，不同時打 |
| 暖身 | 每家先直接打 1 次（第一下、1 張），不進統計，花費照算 |
| 延遲 | 呼叫前後的牆上時間。經 MCP 那筆另外記 `judge_ask_rep` 回的 `latency_ms`（service 量的模型那一段），兩者相減＝MCP 加 service 自己的開銷 |
| 純 MCP 開銷 | 假模型（不連網）：同一下各打 30 次 `service.ask_rep` 和經 MCP 的 `judge_ask_rep`，相減 |
| verifier | 每一下：程序內的 `build_rep_checks`（D6b5＋C8，只放這一下），和經 MCP 的 `verifier_check_claim`（一句關於這一下 `trunk_swing` 的話）；10 下 × 3 輪 |
| 連線開銷 | 公開端點（不用金鑰）各 5 次：每次新開連線 vs 重用同一條連線 |
| 一致 | 每家 × 每條路 × 張數，10 下 × 4 條規則跑 `cross_check`；可比的是「規則量得到（有旗標／沒旗標）而且有對應題目」的 2 條規則（`upper_arm_swing`、`trunk_swing`） |

## 先準備

1. 在 repo 根目錄跑 `uv sync`。
2. 姿勢模型：`GC_MODEL_DIR` 指到放 `mediapipe/pose_landmarker_full.task` 的那一層（唯讀就好）。
3. 金鑰：設 `GC_ENV_FILE=<環境檔>`（裡面有 `OPENROUTER_API_KEY=…`），或 `--env-file`。程式只把金鑰放進 HTTP 標頭；
   寫進 `raw/` 的每個檔都先確認裡面沒有金鑰（有就遮掉、結束碼 3）。不要把金鑰打在指令列，也不要印出環境檔。
4. 範例片複製到暫存資料夾：

   ```bash
   T=$(mktemp -d)
   cp <範例片> "$T/"
   ```

## 跑

在 repo 根目錄（實際花費約 0.03 美元；程式先估上限，超過 `--max-cost-usd` 就不跑）：

```bash
GC_ENV_FILE=<環境檔> GC_MODEL_DIR=<模型資料夾> \
  uv run python experiments/X18_live_judge/run.py \
  --video "$T/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4" \
  --work-dir "$T/work"
echo "exit=$?"
```

| 參數 | 預設 | 說明 |
|---|---|---|
| `--video` | — | 範例片；用正式 CLI 分析。和 `--session-id` 二選一 |
| `--session-id` | — | 改用 `<work-dir>/runs/sessions/` 裡已有的 session，不再分析 |
| `--work-dir` | （必填） | 暫存資料夾：session、關鍵幀、快取、稽核檔都寫這裡。給 `--video` 時要是空的 |
| `--models` | `gemini,jev,clef,gpt` | 要量哪幾家 |
| `--frames` | `1,3` | 每下送幾張 |
| `--max-reps` | 10 | 最多問幾下 |
| `--max-cost-usd` | 0.08 | 事先估的上限超過就不跑；跑的時候每次呼叫前檢查累計花費，到了就停 |
| `--warmup` | 1 | 每家先暖身 1 次（0＝不暖身） |
| `--fake-n` | 30 | 假模型量 MCP 開銷的次數 |
| `--verifier-iters` | 3 | verifier 計時每下跑幾輪 |
| `--tls-n` | 5 | 連線開銷量幾次；0＝不量（離線） |
| `--raw-dir` | `raw/` | 輸出資料夾 |

## 輸出

每次跑一個 `raw/<開始時間>/`：

| 檔 | 內容 |
|---|---|
| `summary.md` | 自動產生的表：每條路 × 每家 × 張數的延遲與花費、MCP 開銷、verifier、連線、和規則一致的比例 |
| `calls.jsonl` | 每次呼叫一列：路、家、張數、第幾下、牆上時間、模型那一段的時間、HTTP 狀態、input token、花費、供應商、每題答案 |
| `responses/` | 每次呼叫的原始紀錄（judge 快取格式：請求內容，圖片換成 sha256；回應本文原樣） |
| `warmup.jsonl` | 暖身那幾次 |
| `agreement.json` | 每條路 × 每家 × 張數：每條規則的 `cross_check` 狀態計數、每一下每一列 |
| `timing.json` | 假模型開銷、verifier 計時、連線開銷 |
| `mcp_audit.jsonl` | 主 MCP server 的稽核檔（`judge_ask_rep`、`verifier_check_claim` 的每次呼叫，帶 `job_id`） |
| `judge_calls.jsonl` | Form Judge 的呼叫紀錄（經 MCP 和假模型那幾次） |
| `meta.json` | 機器、commit、影片 sha256、session 的規則判定與關鍵幀（不含影像）、設定、總花費 |

結束碼：

| 結束碼 | 意思 |
|---|---|
| 0 | 每次呼叫都有回答，沒撞到花費上限 |
| 1 | 有呼叫失敗（例：HTTP 400），或撞到花費上限 |
| 2 | 參數、估算超過上限、金鑰、影片分析有問題；還沒打 API |
| 3 | 有檔案內容含金鑰（已遮蔽） |

不要只看結束碼：打開 `summary.md` 和 `calls.jsonl`，失敗的那幾筆看 `responses/` 裡的錯誤訊息。

## 審查的人怎麼重跑

1. checkout 這個分支，`uv sync`，照「先準備」「跑」做一次，記下指令、結束碼、輸出。
2. 核對：`summary.md` 每一格都有數字；`calls.jsonl` 有 160 列；`mcp_audit.jsonl` 裡 `judge_ask_rep` 的列數等於經 MCP 的呼叫數。
3. 金鑰沒外洩：`scripts/scan_public.sh` 結束碼 0。
4. 離線測試（假的 HTTP，不花錢）：`uv run pytest experiments/X18_live_judge -q`。

## 影片出處

- 影片：David Kimmerle「Bicep Curl Dumbbell」，<https://www.youtube.com/watch?v=P8MNX2ocp2U>
- 授權：YouTube 創用 CC 姓名標示（CC BY 3.0），見 `docs/standards/SOURCES.md`。
- 影片和關鍵幀都不進 repo；`raw/` 只有關鍵幀的 sha256。

## 已知限制

- 一台機器、一個網路、一支片、10 下；每個格子只有 10 筆，p90 是內插值，看順序不看小數。
- 這支片的 10 下規則判定幾乎一樣（`upper_arm_swing` 10 下都沒旗標、`trunk_swing` 2 下有旗標），一致比例只能說明這支片。
- 經 MCP 量的是記憶體內連線（固定流程的接法），不是 `/mcp` 的 HTTP。
- 一次只打一個請求。固定流程是一組的每一下同時問（`GC_ORCH_MODE=parallel`），demo 上 1.7 秒的 p50 是那種情況。
