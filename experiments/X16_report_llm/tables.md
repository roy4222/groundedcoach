<!-- 由 run.py 從 raw/main/ 產生；--from-cache 重算要一字不差。不要手改。 -->
run=main  n=20  開始=2026-12-11T01:06:44+00:00  機器=Mac mini (Apple silicon)  openai SDK=3.41.0  鎖定={"qwen": "alibaba", "deepseek": "deepinfra/fp8"}

### 表 1：報告（四份 session 輪流，每列 n 次）

| 設定 | 模型 | 鎖定 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 | 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 編造規則代號（次） | 自給休息秒數（次） |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek_json | deepseek/deepseek-v4.1-flash-1017 | — | 20 | 20/20（100%） | 1.97 | 3.20 | 1602 | 182 | 0 | 0.000201 | StepFun×5, Cohere×4, Pearl Research×2, Wafer×2, Baidu×1, DigitalOcean×1, Ionstream×1, Morph×1, Reka×1, Relace×1, River×1 | 0 | 3：``×1, `.`×2 | 0 |
| deepseek_json_lock | deepseek/deepseek-v4.1-flash-1017 | deepinfra/fp8 | 20 | 20/20（100%） | 1.68 | 2.43 | 1352 | 185 | 0 | 0.000069 | DeepInfra×20 | 0 | 0 | 0 |
| deepseek_midterm | deepseek/deepseek-v4.1-flash-1017 | — | 20 | 不驗（JSON 可解析 20/20，合 schema 0/20） | 9.29 | 13.65 | 1377 | 2076 | 1874 | 0.001077 | Relace×4, StepFun×4, River×3, Baidu×2, PrimeIntellect×2, Wafer×2, Alibaba×1, Nebius×1, Venice×1 | 0 | 0 | 0 |
| qwen_json | qwen/qwen4-35b-a3b | — | 20 | 20/20（100%） | 2.44 | 5.56 | 1526 | 310 | 0 | 0.000201 | Makora×9, PrimeIntellect×6, Modal×2, AkashML×1, Darkbloom×1, Venice×1 | 0 | 1：`partial_range`×1 | 0 |
| qwen_json_lock | qwen/qwen4-35b-a3b | alibaba | 20 | 20/20（100%） | 2.38 | 3.09 | 1779 | 290 | 0 | 0.000126 | Alibaba×20 | 0 | 0 | 0 |

### 表 2：改寫（5 句被擋的句子輪流，每列 n 次）

| 設定 | 模型 | n | 格式合格 | 延遲中位（秒） | 延遲 p95（秒） | 輸入 token 中位 | 輸出 token 中位 | 思考 token 中位 | 每次費用中位（USD） | 實際供應商 | HTTP／連線錯誤 | 仍含被擋內容（次） |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek_json | deepseek/deepseek-v4.1-flash-1017 | 20 | 20/20（100%） | 0.82 | 1.06 | 224 | 22 | 0 | 0.000032 | DeepInfra×4, StepFun×4, Cohere×2, PrimeIntellect×2, Baidu×1, Doubleword×1, Fireworks×1, InferenceNet×1, Ionstream×1, Morph×1, Relace×1, River×1 | 0 | 0 |
| qwen_json | qwen/qwen4-35b-a3b | 20 | 20/20（100%） | 0.65 | 0.89 | 244 | 25 | 0 | 0.000023 | PrimeIntellect×7, Makora×6, Io Net×3, AkashML×2, Modal×1, Venice×1 | 0 | 0 |

總呼叫 140 次；OpenRouter 回報的總費用 0.037422 USD。

### 門檻（qwen_json 那一列）

- 過：格式合格率 100% ≥ 95%
- 過：延遲中位 2.44 秒 ≤ 8 秒
- 沒過：編造規則代號 1 次 = 0
- 結論：主用與備援對調（回報主腦）
