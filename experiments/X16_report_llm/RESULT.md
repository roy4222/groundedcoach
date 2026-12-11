# X16_report_llm: 報告用哪顆語言模型（ROY-665）

> 照 `experiments/_template/RESULT.md`（D0b）的四段寫。量測時模板還沒合併，先照票上列的欄位寫，之後改成這個版面；數字沒有變。

## Question

Coach 寫報告、改寫被擋的句子，這兩個用途要用哪顆模型當主用、哪顆當備援、鎖哪家供應商、思考要不要關？答案決定 `src/groundedcoach/llm/settings.py` 的預設與 `env.d/X16.env`。

量之前寫好的門檻（提案值）：Qwen（關思考＋json_schema＋require_parameters，不鎖供應商）格式合格率 ≥ 95%、整份報告延遲中位 ≤ 8 秒、編造規則代號 0 次 → 維持 Qwen 主用；否則主用與備援對調並回報主腦。System 1 不管結果都留期中同一顆 DeepSeek。

## Setup

| Item | Value |
|---|---|
| machine | Mac mini M4 24GB |
| network | 有線網路（Ethernet，量完當天確認）；沒有另外量頻寬 |
| versions | macOS 26.2、Python 3.13.12、openai SDK 3.41.0；模型 `qwen/qwen4-35b-a3b`、`deepseek/deepseek-v4.1-flash-1017`（OpenRouter） |
| date | 2026-12-11。探測 01:05:35 UTC；正式 01:06:44–01:13:26 UTC（台灣 09:06–09:13） |
| commit | `ba8c3dc+dirty`：當時 `run.py` 還沒 commit，之後原樣 commit 在 `07a4322`（`d190e7d` 只改算表的欄位文字與加 `--write`，不影響數字） |

Command(s) used, copied exactly（環境檔路徑換成 `<環境檔>`，不寫本機路徑）：

```bash
GC_ENV_FILE=<環境檔> uv run --no-sync python experiments/X16_report_llm/run.py --n 1    # 探測，寫進 raw/probe/
GC_ENV_FILE=<環境檔> uv run --no-sync python experiments/X16_report_llm/run.py --n 20   # 正式，寫進 raw/main/ 與 tables.md
uv run --no-sync python experiments/X16_report_llm/run.py --from-cache --check            # 不花錢重算，和 tables.md 比
```

| 項目 | 值 |
|---|---|
| 端點 | `https://openrouter.ai/api/v1/chat/completions`（openai SDK，`max_retries=0`，逾時 90 秒） |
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
| 格式合格 | 回應的 `content` 直接 `json.loads`（不修補、不去掉 ```json），再用 jsonschema Draft 2020-12 驗送出去的那份 schema。期中那列不驗，另列「JSON 可解析」與「合 schema」的次數供參考 |
| 延遲 | Mac mini 上 SDK 呼叫的牆上時間（含網路）。p95 用 nearest-rank：排序後第 ⌈0.95·n⌉ 個（n=20 是第 19 個） |
| token、費用 | 回應的 `usage.prompt_tokens`、`completion_tokens`、`cost`（OpenRouter 回報的美元） |
| 思考 token | `usage.completion_tokens_details.reasoning_tokens`；沒回報寫 TBD |
| 實際供應商 | 回應最上層的 `provider` |
| 編造規則代號 | 回應裡任何 `rule_id`／`focus_rule_id` 不在**該動作**規則清單裡，這次呼叫就算一次；後面列出是哪些字串 |
| 自給休息秒數 | 句子裡出現 rest／recover／break 附近帶秒或分鐘的數字（`run.py` 的 `REST_RE`） |
| 仍含被擋內容 | 改寫後的句子仍含該案例 `banned` 的字（不分大小寫） |

注意：fixture `squat.json` 的 reps 其實是彎舉的資料（旗標有 `trunk_swing`），但動作是 squat，規則清單是深蹲的。模型如果引用 `trunk_swing`，照定義算編造。

## Numbers

### 第 0 輪（12/10，原樣列入）

12/10 23:10（台灣時間）在 Mac mini 用同一份真實數據各打 5 次，**每列只有 5 次、沒鎖供應商**。下表的延遲來自當時的終端機輸出（原始回應檔裡沒有延遲），其他欄從 `raw/run0_1210/` 算。

條件（產生腳本的參數）：json_schema（strict，name `set_report`）、`reasoning.enabled=false`、`provider.require_parameters=true`、`data_collection=deny`、`max_tokens` 700、`temperature` 0.2。當時的 schema **把 `rest_seconds` 列為必填**，所以兩個模型都一定會給休息秒數，這一欄和本輪不能比。

| 模型 | n | HTTP 200 | JSON 合格 | 延遲（秒） | 中位 | 輸入 token | 輸出 token | 思考 token | 每次費用（USD） | 實際供應商 | 編造規則代號 | 給的休息秒數 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen/qwen4-35b-a3b | 5 | 5 | 5 | 1.47–4.34 | 3.29 | 1960–2154 | 282–516 | 0 | 0.000103–0.000303 | AkashML, PrimeIntellect×2, Darkbloom, Makora | 0 | 42, 90, 90, 90, 42 |
| deepseek/deepseek-v4.1-flash-1017 | 5 | 5 | 5 | 1.67–4.01 | 2.72 | 1892–2194 | 278–408 | 0 | 0.000276–0.000957 | PrimeIntellect, Fireworks, Baidu, River, Krea | 1（`low_confidence`） | 60 ×5 |

原始回應（掃過金鑰、`data:image`、`scan_public.sh --path` 加 denylist 都是 0 筆才放進來；內容與來源逐位元相同）：

```
8cc2fda8f8ce73e3ddea9d1b9b7410934043cf49132285942c0c18adcaa3855c  raw/run0_1210/deepseek_deepseek-v4.1-flash-1017_1.json
4524e271d0a606543a2a586608cec29d394fd21b538630a12f19a83cbae96d04  raw/run0_1210/deepseek_deepseek-v4.1-flash-1017_2.json
e30613449709010de9c6c8e9a63355c37d1b4e98adda8ce2300428ecdd85cb1e  raw/run0_1210/deepseek_deepseek-v4.1-flash-1017_3.json
2b44ae086c2bb922f6a67edece790d1b7f16168e3d088fd2451b3382996cb2d5  raw/run0_1210/deepseek_deepseek-v4.1-flash-1017_4.json
18ffafe09f44b147d60b1684a88b41e629e72416327e5f4dbcdb4881e547213f  raw/run0_1210/deepseek_deepseek-v4.1-flash-1017_5.json
2806aaf1a4ae3c3035a836ed9cd10b780d43ff4b1b565b66666690bdee1a7ef1  raw/run0_1210/qwen_qwen4-35b-a3b_1.json
b57a32011bf08b6b1a6fba6127c7b90bf354a69d6ea3917d4df8b118b0546b74  raw/run0_1210/qwen_qwen4-35b-a3b_2.json
1eed5a29d19f3616719c39f0849e7802f4966c5bd5ebe22c83c635843f3b9847  raw/run0_1210/qwen_qwen4-35b-a3b_3.json
24cfd917d60501ca93d3a19a3ccec008f9675524c5f1a9438ef51c9e0dc83b90  raw/run0_1210/qwen_qwen4-35b-a3b_4.json
07bc8e85b79c4a5266bbca0349bbd997687da1b147c77439e8da73b0e665a76d  raw/run0_1210/qwen_qwen4-35b-a3b_5.json
```

### 探測（`--n 1`，`raw/probe/`）

先各打 1 次確認參數被接受：7 次都是 HTTP 200；結構化那幾列 `reasoning_tokens` 都是 0、格式都合格；鎖定的兩列回應的 `provider` 分別是 Alibaba、DeepInfra（鎖定有生效）；期中預設那列 18.0 秒、思考 token 2311（重現了期中的慢）。探測輪花 0.001787 USD。

### 正式（`--n 20`，`raw/main/`）

下面從 `tables.md` 原樣複製（`tables.md` 只由 `run.py` 從 `raw/main/` 算出）。

run=main  n=20  開始=2026-12-11T01:06:44+00:00  機器=Mac mini (Apple silicon)  openai SDK=3.41.0  鎖定={"qwen": "alibaba", "deepseek": "deepinfra/fp8"}

#### 表 1：報告（四份 session 輪流，每列 n 次）

| 設定 | 模型 | 鎖定 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 | 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 編造規則代號（次） | 自給休息秒數（次） |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek_json | deepseek/deepseek-v4.1-flash-1017 | — | 20 | 20/20（100%） | 1.97 | 3.20 | 1602 | 182 | 0 | 0.000201 | StepFun×5, Cohere×4, Pearl Research×2, Wafer×2, Baidu×1, DigitalOcean×1, Ionstream×1, Morph×1, Reka×1, Relace×1, River×1 | 0 | 3：``×1, `.`×2 | 0 |
| deepseek_json_lock | deepseek/deepseek-v4.1-flash-1017 | deepinfra/fp8 | 20 | 20/20（100%） | 1.68 | 2.43 | 1352 | 185 | 0 | 0.000069 | DeepInfra×20 | 0 | 0 | 0 |
| deepseek_midterm | deepseek/deepseek-v4.1-flash-1017 | — | 20 | 不驗（JSON 可解析 20/20，合 schema 0/20） | 9.29 | 13.65 | 1377 | 2076 | 1874 | 0.001077 | Relace×4, StepFun×4, River×3, Baidu×2, PrimeIntellect×2, Wafer×2, Alibaba×1, Nebius×1, Venice×1 | 0 | 0 | 0 |
| qwen_json | qwen/qwen4-35b-a3b | — | 20 | 20/20（100%） | 2.44 | 5.56 | 1526 | 310 | 0 | 0.000201 | Makora×9, PrimeIntellect×6, Modal×2, AkashML×1, Darkbloom×1, Venice×1 | 0 | 1：`partial_range`×1 | 0 |
| qwen_json_lock | qwen/qwen4-35b-a3b | alibaba | 20 | 20/20（100%） | 2.38 | 3.09 | 1779 | 290 | 0 | 0.000126 | Alibaba×20 | 0 | 0 | 0 |

#### 表 2：改寫（5 句被擋的句子輪流，每列 n 次）

| 設定 | 模型 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 | 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 仍含被擋內容（次） |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek_json | deepseek/deepseek-v4.1-flash-1017 | 20 | 20/20（100%） | 0.82 | 1.06 | 224 | 22 | 0 | 0.000032 | DeepInfra×4, StepFun×4, Cohere×2, PrimeIntellect×2, Baidu×1, Doubleword×1, Fireworks×1, InferenceNet×1, Ionstream×1, Morph×1, Relace×1, River×1 | 0 | 0 |
| qwen_json | qwen/qwen4-35b-a3b | 20 | 20/20（100%） | 0.65 | 0.89 | 244 | 25 | 0 | 0.000023 | PrimeIntellect×7, Makora×6, Io Net×3, AkashML×2, Modal×1, Venice×1 | 0 | 0 |

總呼叫 140 次；OpenRouter 回報的總費用 0.037422 USD。

#### 門檻（qwen_json 那一列）

- 過：格式合格率 100% ≥ 95%
- 過：延遲中位 2.44 秒 ≤ 8 秒
- 沒過：編造規則代號 1 次 = 0
- 結論：主用與備援對調（回報主腦）

上面「門檻」那段是 `run.py` 照預先寫好的規則機械判定的結果；實際決定見 Conclusion。

### 花費

以 OpenRouter 回報的 `usage.cost` 加總：

| 項目 | 次數 | USD |
|---|---|---|
| 步驟 1 真金鑰冒煙（`groundedcoach.llm.smoke --role coach`） | 1 | 0.0000325 |
| 探測（`raw/probe/`） | 7 | 0.001787 |
| 正式（`raw/main/`） | 140 | 0.037422 |
| 鎖 Alibaba 後的冒煙（同一支指令） | 1 | 0.0000430 |
| 故意讓主用失敗、走備援（主用那次 404，沒有回報費用） | 1 | 0.0000331 |
| **合計** | 150 | **0.039318** |

上限是 1 美元（Boss 12/11 同意）。

### 觀察

1. **關思考有效，期中的慢重現了。** 結構化的 4 列與改寫 2 列，120 次的 `reasoning_tokens` 全是 0。期中預設那列（只送 model、messages）思考 token 中位 1874、輸出 token 中位 2076，延遲中位 9.29 秒、p95 13.65 秒，約是結構化那幾列的 4 倍；每次費用中位 0.001077 USD，約 5 倍。期中 17 次真實呼叫的延遲中位是 11.5 秒，同一個量級。
2. **格式。** 結構化 4 列＋改寫 2 列共 120 次，直接 `json.loads` 再驗 schema 全部合格。期中預設那列 20 次都是合法 JSON，但 0 次符合 schema（自己發明 `message`、`cue`、`issue`、`advice` 等欄位）：不給 `response_format`，下游就得自己補欄位。
3. **編造規則代號都是同一種情況。** 4 次都發生在第 3 下：那一下被計次器退件（`reject_reason: partial_range`，旗標也有 `partial_range`），模型把它寫成一條「要改的」，rule_id 找不到合法代號，就填了 `partial_range`（Qwen，供應商 Makora，bicep_single）、`.`（DeepSeek，Relace、Morph）、空字串（DeepSeek，Baidu）。這和 12/10 DeepSeek 把 `low_confidence` 當規則代號同一類：退件原因混在旗標裡。鎖定的兩列 20 次都沒發生，但 1/20 和 0/20 在 20 次下分不出真正的差別。根本的解法在 D6a：rule_id 由程式填，模型只寫句子。
4. **鎖供應商讓延遲比較穩、也比較便宜。** 不鎖時 Qwen 走了 6 家、DeepSeek 走了 11 家。p95：Qwen 5.56 → 3.09 秒（鎖 alibaba）、DeepSeek 3.20 → 2.43 秒（鎖 deepinfra/fp8）。每次費用中位：Qwen 0.000201 → 0.000126、DeepSeek 0.000201 → 0.000069。同一份輸入在不同供應商算出的輸入 token 不同（例：Qwen 不鎖 1526、鎖 alibaba 1779）。
5. **自給休息秒數 0 次（每一列）。** 這次 schema 沒有休息欄位，提示詞也說由程式填；12/10 第 0 輪的 schema 把 `rest_seconds` 列為必填，所以兩次不能直接比。
6. **改寫兩顆都沒問題。** 各 20/20 合格，改完的句子 0 次仍含被擋的字；延遲中位 Qwen 0.65 秒、DeepSeek 0.82 秒。
7. **沒有錯誤。** 140 次都是 HTTP 200，沒有連線錯誤或逾時。

### Raw files

- `raw/main/`：正式 140 次，每次一個檔（`request` 是送出的參數、`response` 是 HTTP 回應原文）；`inputs/` 是每個輸入的 messages；`endpoints.json` 是開跑前抓的公開供應商清單；`run.json` 是這次的條件。
- `raw/probe/`：探測 7 次，同樣格式。
- `raw/run0_1210/`：12/10 第 0 輪的 10 個原始回應。
- `tables.md`：只由 `run.py` 從 `raw/main/` 算出。

## Conclusion

Qwen 主用、DeepSeek 備援，兩顆都鎖供應商（Qwen 鎖 `alibaba`、DeepSeek 鎖 `deepinfra/fp8`）、關思考；System 1 維持期中那顆 DeepSeek。預先寫好的門檻有一項沒過，但照規則對調會更差，所以 12/11 由 Boss 定案（PM 轉述），理由與數字在下面。

| 用途 | 模型 | 供應商 | 思考 | 狀態 |
|---|---|---|---|---|
| coach、rewrite 主用 | `qwen/qwen4-35b-a3b` | 鎖 `alibaba` | 關（`reasoning.enabled=false`；量到的思考 token 每次都是 0） | 已定（12/11 Boss） |
| coach、rewrite 備援 | `deepseek/deepseek-v4.1-flash-1017` | 鎖 `deepinfra/fp8` | 關 | 已定（12/11 Boss） |
| system1 | `deepseek/deepseek-v4.1-flash-1017`（和期中同一顆） | 不鎖 | 不設（和期中一樣只送 model、messages） | 不變 |

### 門檻沒過，為什麼還是 Qwen 主用

門檻是量之前寫好的提案值，看 `qwen_json`（不鎖供應商）那一列：

- 過：格式合格 20/20（100%）≥ 95%
- 過：延遲中位 2.44 秒 ≤ 8 秒
- **沒過**：編造規則代號 1 次（`partial_range`），門檻是 0 次

照預先寫好的規則，沒過就要「主用與備援對調」。沒有對調，理由與數字：

| 比較（每列 20 次） | 格式合格 | 延遲中位／p95（秒） | 編造規則代號 | 每次費用中位（USD） |
|---|---|---|---|---|
| Qwen 不鎖（門檻那一列） | 20/20 | 2.44／5.56 | 1 | 0.000201 |
| DeepSeek 不鎖（對調後會變成主用的設定） | 20/20 | 1.97／3.20 | **3** | 0.000201 |
| Qwen 鎖 alibaba（定案的主用） | 20/20 | 2.38／3.09 | 0 | 0.000126 |
| DeepSeek 鎖 deepinfra/fp8（定案的備援） | 20/20 | 1.68／2.43 | 0 | 0.000069 |

1. 對調會讓沒過的那一項變差：DeepSeek 同設定編造 3 次（`.`×2、空字串×1），Qwen 1 次。
2. 四次編造都是同一種情況：被退件的第 3 下被寫成「要改的」，rule_id 找不到合法代號就亂填（見「觀察」3）。這是退件原因混在旗標裡造成的，換模型解決不了；D6a 改成 rule_id 由程式填、模型只寫句子。
3. 定案的設定（兩顆都鎖供應商）三項門檻都過，延遲 p95 也比不鎖的穩。1 次和 0 次在 20 次下分不出真正的差別，所以這條理由不靠「鎖了就不會編造」，靠的是 1 和 2。

12/11 在票上問 PM，PM 代 Boss 先回覆主用；備援由 Boss 同日定案。

### 已落地

- 主用沒設 `GC_LLM_<ROLE>_PROVIDER` 時鎖 `alibaba`，備援沒設 `GC_LLM_<ROLE>_FALLBACK_PROVIDER` 時鎖 `deepinfra/fp8`。預設的鎖只配預設的模型：換了模型又沒指定供應商就不鎖，因為那家不一定有那顆。設成空字串也是不鎖。
- 改寫（表 2）只量了不鎖的情況。兩把鎖套到改寫，是依據同兩顆模型在表 1 鎖定那兩列的結果。
- 真金鑰驗證定案的設定（`python -m groundedcoach.llm.smoke --role coach`）：
  - 預設：走到 Alibaba，`reasoning_tokens` 0，`schema_ok` true，1.12 秒。
  - 故意讓主用失敗（`GC_LLM_COACH_PROVIDER=featherless/bf16`，這家不支援結構化輸出）：主用 404，重試 2 次後換備援；備援走到 DeepInfra，`schema_ok` true，紀錄那列的 `fallback_from` 是 `qwen/qwen4-35b-a3b`，0.95 秒。

### 限制

- 每列 20 次，只在一台機器、一個時段量；供應商沒鎖時延遲會隨 OpenRouter 選到的那家跳動。
- 報告的輸入是期中的四份 fixture（其中 squat 那份的 reps 是彎舉資料），不是期末的候選清單格式；D6a 的提示詞與事實骨架不在這張票。
- schema 是精簡版 v0，合約的 report schema 合併後，D6a 要用正式那份再確認一次格式合格率。
- 中文輸出沒有量（12/18 的正式紀錄用英文）。

### 下一步

- 合約 C1 步驟 2 的 report schema 合併後，D6a 用正式那份再量一次格式合格率（可以用同一支 `run.py`，換 `schema/`）。
- 編造規則代號的根本解法在 D6a：rule_id 由程式填，模型只寫句子。
