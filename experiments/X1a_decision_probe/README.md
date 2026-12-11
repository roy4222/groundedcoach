# X1a：三家決策模型的連線測試

一個指令重跑三家決策模型的連線測試，走 OpenRouter 的 Decisions API（`POST https://openrouter.ai/api/alpha/decisions`）。
三家用同一張影格、同 4 題，每家打 N 次。每次記下延遲、輸入 token、費用、實際回應的供應商。
結果自動加進 [RESULT.md](RESULT.md)，原始回應存在 `raw/`。

| 模型 | model id |
|---|---|
| Jev 1.14 | `typesafe/jev-1.14` |
| Clef-flash | `cloudflare/clef-flash` |
| Gemini Decision 1 | `google/gemini-decision-1` |

不做的事：不比準確度（X1b 做）。這不是 Form Judge 的正式程式（D3a、D3b 做）。

## 先準備

1. 在 repo 根目錄跑 `uv sync`。
2. 金鑰：照 repo 的設定規則讀（`src/groundedcoach/config.py` 的 `Settings.api_key`），三種給法擇一：
   - 環境變數 `OPENROUTER_API_KEY` 已經有值。
   - 環境變數 `GC_ENV_FILE` 指到一個環境檔，裡面有一行 `OPENROUTER_API_KEY=…`。沒設 `GC_ENV_FILE` 時，讀目前目錄的 `.env`。
   - 加參數 `--env-file <環境檔>`。程式會再載入這個檔，但不覆蓋已經在環境變數裡的值。

   環境檔放在哪台機器的哪裡，各機器自己決定，不寫進 repo。
   不要把金鑰打在指令列上，也不要把它印出來或寫進任何檔案。程式只把它放進 HTTP 的 `Authorization` 標頭。
3. 費用：3 家各 5 次，一共約 0.001 美元（12/11 實測 0.00101）。程式會累加回應裡的 `usage.cost`，每次呼叫前檢查，累計到 `--max-cost-usd`（預設 0.05）就不再打；所以最後一次可能稍微超過上限。200 回應裡沒有 `usage.cost` 時花費算不出來，程式也會停。

## 跑

在 repo 根目錄：

```bash
uv run python experiments/X1a_decision_probe/run.py \
  --image experiments/X1a_decision_probe/frames/bicep_curl_34side_dumbbell_kimmerle_P8MNX2ocp2U_t6s_512x288.jpg \
  --runs 5
echo "exit=$?"
```

| 參數 | 預設 | 說明 |
|---|---|---|
| `--image` | （必填） | CC BY 影格，JPEG 或 PNG。每邊 256–1,568 px（Jev 的限制）、小於 300 KB（Clef-flash 的限制） |
| `--runs` | 5 | 每家打幾次（1–20） |
| `--models` | 上表三個 | 逗號分隔的 model id；重複的只打一次 |
| `--env-file` | — | 再載入這個環境檔，不覆蓋已有的環境變數（見上面） |
| `--max-cost-usd` | 0.05 | 累計費用到這裡就停（每次呼叫前檢查）；要大於 0 |
| `--machine` | 自動（Mac 是 `hw.model`＋macOS 版本，例：`Mac16,10` 是 Mac mini） | 結果表的機器欄 |
| `--raw-dir`、`--result` | `raw/`、`RESULT.md` | 測試用；平常不用改 |

## 怎麼看結果

1. **輸出**：每次呼叫印一行，3 家 × 5 次＝15 行。例：

   ```text
   run=1 model=typesafe/jev-1.14 status=200 wall_s=0.392 answers=4/4 input_tokens=925 cost_usd=0.00003885 raw=raw/20261211T091500/typesafe_jev-1.14_1.json provider=TypeSafe
   ```

   最後一行是 `X1a: PASS` 或 `X1a: FAIL`，前一行是總費用。
2. **結束碼**：

   | 結束碼 | 意思 |
   |---|---|
   | 0 | 全部 `status=200`，而且 4 題都有答案 |
   | 1 | 有呼叫失敗（非 200、網路錯誤印 `status=-1`、答案不滿 4 題），或撞到費用上限，或 200 回應沒有 `usage.cost` |
   | 2 | 參數（含 `--max-cost-usd` 不是正數）、圖片、金鑰或 RESULT.md 有問題；還沒打 API。訊息來自 `groundedcoach.errors` 的 `GCError`／`MissingAPIKey` |
   | 3 | 回應裡出現金鑰（已遮蔽）；不更新 RESULT.md |

3. **RESULT.md**：表的最後多出每家一列。失敗也照實記（`OK` 欄會少於總次數）。RESULT.md 照 ROY-651（PR #3）的實驗結果模板寫英文四段：Question、Setup、Numbers、Conclusion。
4. **`raw/<開始時間>/`**（同一秒跑兩次時，後面那次加 `-2`）：每次呼叫的回應原文 `<模型>_<第幾次>.json`，加上 `meta.json`（機器、commit、圖片 sha256、題目、每次的數字、總費用）。
5. 不要只看結束碼。打開 `raw/` 裡的回應，確認 `answers` 有 4 題、`usage` 有數字、`provider` 有值。

## 審查的人怎麼重跑

1. 在自己的 clone 或暫存目錄 checkout 這個分支，跑 `uv sync`。
2. 照「先準備」第 2 點給金鑰（例：`GC_ENV_FILE=<你的環境檔> uv run python …`），照「跑」那段跑一次，記下指令、結束碼、輸出全文（15 行都要貼）。
3. 核對：
   - 15 行都是 `status=200`、`answers=4/4`，最後一行 `X1a: PASS`，結束碼 0。
   - RESULT.md 多了 3 列，舊的列沒變（`git diff experiments/X1a_decision_probe/RESULT.md` 只有新增）。
   - `raw/<開始時間>/` 有 15 個回應檔＋`meta.json`。
   - 金鑰沒外洩：`scripts/scan_public.sh` 結束碼 0。
4. 離線測試（假的 HTTP，不花錢）：`uv run pytest experiments/X1a_decision_probe -q`。

## 影格出處

`frames/bicep_curl_34side_dumbbell_kimmerle_P8MNX2ocp2U_t6s_512x288.jpg`

- 影片：David Kimmerle「Bicep Curl Dumbbell」，<https://www.youtube.com/watch?v=P8MNX2ocp2U>
- 頻道：<https://www.youtube.com/channel/UC70MtD0pYH8CznQZ8HUWsoQ>
- 授權：YouTube 創用 CC 姓名標示（CC BY 3.0）。重用時要標作者和連結。期中的授權紀錄見 `docs/standards/SOURCES.md`。
- 取法：影片約 6.0 秒處（第 144 幀，23.976 fps），縮成 512×288。和 12/10 那次是同一個檔（sha256 開頭 `2452e11b`）。
- 想自己重做：`ffmpeg -ss 6 -i <影片> -frames:v 1 -vf scale=512:288 out.jpg`。畫面幾乎一樣，但 JPEG 壓縮參數不同，檔案不會一模一樣。
- `frames/` 只放 CC BY 影片的影格。Boss 那支不公開的影片，影格不放進 repo。

## 已知行為

- Clef-flash 沒有鎖定供應商，OpenRouter 會輪流派給不同家（12/10 看到 DeepInfra、PrimeIntellect、Cloudflare），同一題的信心數字會跟著跳。正式程式要鎖定單一供應商（D3b 做）。
- 各家限制（OpenRouter Decisions 指南）：Jev 只收 JPEG、PNG，每邊 256–1,568 px；Clef-flash 每張圖要小於約 300 KB、最多 4 張；圖片要放在最上層 `state` 陣列，最上層 `images` 欄位會被回 400。
- 參考：[Decisions 指南](https://openrouter.ai/docs/guides/community/multimodal-decisions.md)、[API 參考](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request.md)。
