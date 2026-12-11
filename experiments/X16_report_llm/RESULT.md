# X16 報告用 LLM 量測結果（ROY-665）

{{CONCLUSION}}

## 條件

| 項目 | 值 |
|---|---|
| 機器 | Mac mini（Apple M4），macOS 26.2，Python 3.13.12，openai SDK 3.41.0 |
| 網路 | Mac mini 平常的對外網路（台灣）；沒有另外量頻寬 |
| 日期時間 | 探測 2026-12-11 01:05:35 UTC；正式 {{MAIN_WINDOW}} |
| 端點 | `https://openrouter.ai/api/v1/chat/completions`（openai SDK，`max_retries=0`，逾時 90 秒） |
| 模型 id | `qwen/qwen4-35b-a3b`、`deepseek/deepseek-v4.1-flash-1017` |
| 順序 | 依序、不並行。表 1 第 i 輪把 5 個設定各跑一次，再換下一輪；表 1 跑完才跑表 2 |
| 重試 | 不重試、不丟掉任何回應：HTTP 錯誤、逾時、格式不合格都算進分母 |
| 報告的輸入 | 期中四份 session（`tests/fixtures/eval/sessions/` 的 bicep_new、bicep_old、bicep_single、squat）輪流，各 5 次。session 去掉 perf，連同該動作的規則清單（`exercises/<動作>/rules.json` 的 id、feature、op、value、英文訊息、required_view）一起送 |
| 報告的輸出格式 | **精簡版** `schema/report_v0.json`：合約 C1 步驟 2 的 report schema 還沒合併，先用這份（四段：overview、最多 3 個 fix、1 個 good、next_set；休息秒數不在 schema 裡，由程式填） |
| 改寫的輸入 | `schema/rewrite_cases.json` 的 5 句被擋的句子（附原因與事實）輪流，各 4 次；輸出 `schema/rewrite_v0.json`（一句 `text`） |
| 提示詞 | 原文在 `run.py` 的 `REPORT_SYSTEM`、`REWRITE_SYSTEM`；每次送出的 messages 存在 `raw/<run>/inputs/`，每個呼叫檔用 sha256 對回去 |

### 請求參數原文

結構化輸出那幾列（`qwen_json`、`deepseek_json`；`*_lock` 另加 `order`、`allow_fallbacks`）。`messages` 另存，`schema` 是 `schema/report_v0.json` 去掉 `$comment`：

```json
{
  "model": "qwen/qwen4-35b-a3b",
  "response_format": {"type": "json_schema", "json_schema": {"name": "report", "strict": true, "schema": "<schema/report_v0.json>"}},
  "reasoning": {"enabled": false},
  "provider": {"require_parameters": true, "data_collection": "deny"},
  "max_tokens": 1500,
  "temperature": 0.2
}
```

- `qwen_json_lock`：`"provider": {"require_parameters": true, "data_collection": "deny", "order": ["alibaba"], "allow_fallbacks": false}`
- `deepseek_json_lock`：同上，`"order": ["deepinfra/fp8"]`
- `deepseek_midterm`（期中預設）：只送 `{"model": "deepseek/deepseek-v4.1-flash-1017", "messages": [...]}`，和期中 `llm/client.py` 的 `chat()` 一樣
- 改寫：同結構化那組，`name` 是 `rewrite`、`max_tokens` 300
- 探測輪（`raw/probe/`）沒有帶 `temperature`；正式輪才加 0.2（和 12/10 第 0 輪相同）。每次實際送出的參數都在 raw 檔的 `request`

### 鎖哪一家

公開的 endpoints 清單存在 `raw/main/endpoints.json`（開跑前抓的）。

- Qwen 鎖 `alibaba`：原廠，清單上支援 `structured_outputs`。
- DeepSeek 鎖 `deepinfra/fp8`：原廠 `deepseek` 這個端點**不支援** `structured_outputs`（`require_parameters` 會把它排除），所以挑一家支援的大供應商。

### 指標怎麼算（都只從 raw 算，`run.py` 的 `analyse()`）

| 指標 | 算法 |
|---|---|
| 格式合格 | 回應的 `content` 直接 `json.loads`（不修補、不去掉 ```json），再用 jsonschema Draft 2020-12 驗送出去的那份 schema。期中那列不驗，只列「嚴格解析」的次數供參考 |
| 延遲 | Mac mini 上 SDK 呼叫的牆上時間（含網路）。p95 用 nearest-rank：排序後第 ⌈0.95·n⌉ 個（n=20 是第 19 個） |
| token、費用 | 回應的 `usage.prompt_tokens`、`completion_tokens`、`cost`（OpenRouter 回報的美元） |
| 思考 token | `usage.completion_tokens_details.reasoning_tokens`；沒回報寫 TBD |
| 實際供應商 | 回應最上層的 `provider` |
| 編造規則代號 | 回應裡任何 `rule_id`／`focus_rule_id` 不在**該動作**規則清單裡，這次呼叫就算一次；後面列出是哪些字串 |
| 自給休息秒數 | 句子裡出現 rest／recover／break 附近帶秒或分鐘的數字（`run.py` 的 `REST_RE`） |
| 仍含被擋內容 | 改寫後的句子仍含該案例 `banned` 的字（不分大小寫） |

注意：fixture `squat.json` 的 reps 其實是彎舉的資料（旗標有 `trunk_swing`），但動作是 squat，規則清單是深蹲的。模型如果引用 `trunk_swing`，照定義算編造。

## 第 0 輪（12/10，原樣列入）

12/10 23:10（台灣時間）在 Mac mini 用同一份真實數據各打 5 次，**每列只有 5 次、沒鎖供應商**。下表的延遲來自當時的終端機輸出（原始回應檔裡沒有延遲），其他欄從 `raw/run0_1210/` 算。

條件（產生腳本的參數）：json_schema（strict，name `set_report`）、`reasoning.enabled=false`、`provider.require_parameters=true`、`data_collection=deny`、`max_tokens` 700、`temperature` 0.2。當時的 schema **把 `rest_seconds` 列為必填**，所以兩個模型都一定會給休息秒數，這一欄和本輪不能比。

| 模型 | n | HTTP 200 | JSON 合格 | 延遲（秒） | 中位 | 輸入 token | 輸出 token | 思考 token | 每次費用（USD） | 實際供應商 | 編造規則代號 | 給的休息秒數 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen/qwen4-35b-a3b | 5 | 5 | 5 | 1.47–4.34 | 3.29 | 1960–2154 | 282–516 | 0 | 0.000103–0.000303 | AkashML, PrimeIntellect×2, Darkbloom, Makora | 0 | 42, 90, 90, 90, 42 |
| deepseek/deepseek-v4.1-flash-1017 | 5 | 5 | 5 | 1.67–4.01 | 2.72 | 1892–2194 | 278–408 | 0 | 0.000276–0.000957 | PrimeIntellect, Fireworks, Baidu, River, Krea | 1（`low_confidence`） | 60 ×5 |

原始回應（掃過金鑰、`data:image`、`scan_public.sh --path` 加 denylist 都是 0 筆才放進來；內容與來源逐位元相同）：

```
{{RUN0_SHA}}
```

## 探測（`--n 1`，`raw/probe/`）

先各打 1 次確認參數被接受：7 次都是 HTTP 200；結構化那幾列 `reasoning_tokens` 都是 0、格式都合格；鎖定的兩列回應的 `provider` 分別是 Alibaba、DeepInfra（鎖定有生效）；期中預設那列 18.0 秒、思考 token 2311（重現了期中的慢）。探測輪花 0.001787 USD。

## 正式（`--n 20`，`raw/main/`）

{{TABLES}}

## 觀察

{{OBSERVATIONS}}

## 重跑

```bash
# 正式（要金鑰，約 0.05 USD）；raw/main 已有資料時要換 --run 或加 --resume
GC_ENV_FILE=<環境檔> uv run python experiments/X16_report_llm/run.py --n 20
# 不花錢重算表，和 tables.md 比對（一字不差才回 0）
uv run python experiments/X16_report_llm/run.py --from-cache --check
# 公開前掃描
scripts/scan_public.sh --path experiments/X16_report_llm
```

## 花費

{{COST}}

## 限制

- 每列 20 次，只在一台機器、一個時段量；供應商沒鎖時延遲會隨 OpenRouter 選到的那家跳動。
- 報告的輸入是期中的四份 fixture（其中 squat 那份的 reps 是彎舉資料），不是期末的候選清單格式；D6a 的提示詞與事實骨架不在這張票。
- schema 是精簡版 v0，合約的 report schema 合併後，D6a 要用正式那份再確認一次格式合格率。
- 中文輸出沒有量（12/18 的正式紀錄用英文）。
