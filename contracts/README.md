# contracts：前後端共用的資料格式正本

跑一個指令，就知道分析結果的資料合不合格式。格式只寫在 `src/`（Zod），其他都從它來：

| 誰 | 怎麼用 |
|---|---|
| 前端 | 直接 import `src/<概念>.ts`（例：`import { Session } from "@groundedcoach/contracts/session"`） |
| 後端（Python） | 讀 `schema/<概念>.schema.json`（JSON Schema draft 2020-12）驗自己的輸出 |
| mock API | 回 `fixtures/<概念>/` 的範例檔 |

需要 Node 22.18 以上（直接跑 `.ts`，不用編譯）。

## 指令（從 repo 根目錄）

```bash
npm --prefix contracts ci                 # 裝 zod、typescript
npm --prefix contracts run check          # 範例檔全過、壞檔全擋、匯出檔是最新的；逐檔印 PASS／BLOCKED／FAIL
npm --prefix contracts run export         # 重新產生 schema/*.schema.json（改了 src 一定要跑、要提交）
npm --prefix contracts run validate -- <名字> <檔案>   # 驗一個檔；結束碼 0 過、1 不合格、2 用法錯
npm --prefix contracts test               # node:test 單元測試
npm --prefix contracts run typecheck      # tsc --noEmit
npm --prefix contracts run mock           # 本機 mock server（http://127.0.0.1:8787）
npm --prefix contracts run api:check -- --base <網址>   # 照合約打每個端點；mock 和真後端同一支
npm --prefix contracts run api:list       # 端點表、錯誤代碼、mock 情境
```

API 的規則（非同步、上傳限制、錯誤代碼、守門、mock 情境）在 [`api.md`](api.md)。

`validate` 的檔案路徑相對於你執行 npm 的目錄。

## schema 名對照

`validate` 和後端 `contract_check --schema <名>` 用左欄的名字。一個匯出檔裡的 schema 都放在 `$defs`，用右欄的名字取；只有一個主 schema 的檔，頂層另外 `$ref` 到它，整個檔可以直接拿來驗。

| `--schema` 名 | 匯出檔 | 檔裡的 schema |
| -- | -- | -- |
| session | `contracts/schema/session.schema.json` | Session |
| job_status | `contracts/schema/job.schema.json` | JobStatus |
| event | `contracts/schema/job.schema.json` | ProgressEvent |
| report | `contracts/schema/report.schema.json` | Report |
| judge_result | `contracts/schema/judge_result.schema.json` | JudgeResult |
| series | `contracts/schema/series.schema.json` | Series（`$defs.track`＝手腕軌跡） |
| user_profile | `contracts/schema/user_profile.schema.json` | UserProfile（另有 ProfileUpdate：PUT 的 body） |
| policy | `contracts/schema/policy.schema.json` | Policy |
| catalog | `contracts/schema/catalog.schema.json` | Catalog |
| standards | `contracts/schema/standards.schema.json` | Standards（＝MCP `gc://standards/rules/{exercise}`） |
| questions | `contracts/schema/questions.schema.json` | Questions（＝MCP `gc://standards/questions/{exercise}`） |
| history | `contracts/schema/history.schema.json` | History |
| weekly_stats | `contracts/schema/weekly_stats.schema.json` | WeeklyStats |
| rest_advice | `contracts/schema/rest_advice.schema.json` | RestAdvice |
| mcp_usage | `contracts/schema/mcp_usage.schema.json` | McpUsage（`GET /api/jobs/{job_id}/mcp`，ROY-762） |
| mcp_calls | `contracts/schema/mcp_calls.schema.json` | McpCalls（`GET /api/jobs/{job_id}/mcp/calls`，ROY-787） |
| live_rep | `contracts/schema/live_rep.schema.json` | LiveRepResult（`POST /api/live/reps` 的回應，ROY-781 prototype；請求的 meta 是 `LiveRepMeta`；`meta.phase` 是 peak 時回 `$defs/LiveRepPeak`，ROY-796） |
| limits | `contracts/schema/limits.schema.json` | Limits |
| health | `contracts/schema/health.schema.json` | Health |
| live_event | `contracts/schema/live_event.schema.json` | LiveEvent（即時的一則事件；來源檔 `src/live.ts`，前端 import `@groundedcoach/contracts/live`；端點與流程見 `api.md`「即時」） |

`validate` 也認 schema 名本身（例：`ProgressEventList`、`JobCreated`、`ErrorResponse`）。`$defs` 另外放了給別處單獨引用的子定義：`rep_row`、`keyframe`（session）、`sentence`、`check_row`（report）、`track`（series）。

## 後端（Python）怎麼用

- `schema/fixtures.manifest.json`：每份範例檔用哪個匯出檔（`schema_file`）的哪個 `$defs`（`def`）驗、是合法範例還是壞檔（`valid`）。壞檔另有 `expect`（擋下原因一定會出現的字）和 `json_schema_blocks`。`contract_check --all-fixtures` 讀這份，不用讀 TS。
- `json_schema_blocks: false` 的壞檔，只有下面「JSON Schema 驗不到的規則」擋得住；只讀 JSON Schema 的驗證會放過它。要連這些一起驗，呼叫 `npm --prefix contracts run validate -- <名字> <檔案>`。
- 清單由 `export` 產生，`check` 會確認它是最新的。
- Python `jsonschema` 預設不驗 `format`（時間、日期）。驗的時候要開 `format_checker=FormatChecker()`，結果才和清單一致。

### JSON Schema 驗不到的規則（只有 Zod refine，`validate` 才驗得到）

- **Session**：`reps[].rep` 不重複；`summary` 的次數和 `reps[].counted` 對得上；關鍵幀 id 不重複、同一下同一角色只有一張、`rep` 要在 `reps` 裡；`metrics_meta` 的 key 不重複，`reps[].metrics`、`set_metrics` 的鍵都要在裡面；`t_start ≤ t_end`；`rule_checks` 的 unobservable ⇔ 有 `reason`、flagged ⇔ 有 `triggered_by`。
- **JobStatus**：站的 `ms`、`started_at`、`error` 和 `state` 對得上；job 的 `total_ms`、`session_id`、`error` 和 `state` 對得上；queued 時每站 pending、done 時每站 done 或 skipped、failed 時沒有 running；`progress.current ≤ total`。
- **ProgressEvent**：`ms` 只有 end、mcp_call 有；start、progress 的 `state` 是 running；progress 事件要有 `progress`；`kind`、`name`、`ok`、`stub` 只有 mcp_call 有，成功 done、失敗 failed；failed／timeout ⇔ 有 `error`。清單：`seq` 連續、同一個 job。
- **JudgeResult**：機率至少兩個選項、加總 1 ± 0.02；`status` 和 `choice`、`probabilities`、`verdict`、`judgeable` 對得上；`choice` 是選項之一；不可判 ⇔ not_visible；題型和形狀對得上（noul 的鍵是 true／false，score 的 choice 是數字）；verdict 和 true 的機率同方向。
- **Series**：幀的 `t_sec` 遞增；`angles` 的鍵要在 `angle_meta`、`angle_meta` 的 key 不重複；`reps[].rep` 不重複、照 `t_start` 排不重疊；每下的階段名稱不重複、照時間順序不重疊、在這一下的起訖內，`key_times`、`t_peak` 也在起訖內；所有時間不超過 `duration_sec`（容許半幀）；`sample_fps ≤ fps`；`track` 的 `available` 和 `unavailable_reason`、`points` 對得上，點的時間遞增，`rep_times` 每下一筆、`rep` 要在 `reps` 裡。
- **Report**：`basis.kind` 和 `rule`、`model` 對得上；form 類句子要有根據；不是 verified 要有 `reason_code`、rewritten ⇔ 有原句；檢查列的 `check_id` 和 `rep`、`rule_id` 對得上，`probability`＝`probabilities.true`、`verdict` 照門檻，`cross_check` 和 `model` 有無對得上；每一下 `n_issues`＝fix 列數、有 fix 才是 fix；`system1.text` 是 null 要有 `error`；句子 id 不重複（含 `removed`）；四段指到的句子存在、`section` 一致；`to_fix` 不重複、不超過 `policy.max_to_fix`；`reps` 筆數＝`reps_counted`、`rep` 不重複；`check_id` 不重複；`claims`、`removed`、`omitted` 的 `check_ids` 指得到；`summary`、`next_set_tip` 等於概況句、下一組句；重點規則與要改的句子要有 fix 列；說出口的句子不拿 `can_say: false` 的列當根據；`basis.rule.value`（同特徵時）、`rank_reason.n_reps` 和檢查列對得上；`meta.llm_fallback` 是 true 時 `meta.model` 是 null。

## 規則

- **不適用填 null，不省略 key**（期中 `src/groundedcoach/schema/__init__.py:1` 的慣例）。例外只有合約明寫「選填」的鍵：stage 的 `name.zh`、session 的 `perf.pose_ms_total`、`perf.count_ms_total`、series 的幾個選填鍵（見下面 Series），以及請求 body 裡的選填欄位（例：即時建場次 `LiveSessionCreate` 的 `lang`）。
- **物件不收多餘的鍵**（匯出檔帶 `additionalProperties: false`）。「名稱→值」的表除外：`metrics`、`set_metrics`、決策模型的 `probabilities`、series 的 `angles`、standards 規則的 `extra`、選擇題的 `criteria`（選項→說明）、health 的 `namespaces`。每一下的數據列（`reps[]`）也例外：頂層可以多放規則條件用到的特徵值，名字＝特徵名、值只能是數字或 null（PM 12/11，ROY-687）。後端要多輸出一個鍵，先開「合約變更」。
- **無影像**：所有字串超過 2000 字（報告的 `system1.text` 是 8000）、含 `base64,`、或以 `/9j/`、`iVBOR` 開頭就擋（照期中 `counting/session.py:82-99`）。影像只存相對路徑參照。
- **單位**：只用 `common.ts` 的 `Unit`（`deg`、`sec`、`deg_per_sec`、`pct`、`pct_of_first_rep`、`torso_len`、`count`、`ratio`）。沒有公尺、公分、毫米。不給總分。
- **時間**：ISO 8601，要帶時區（`Z` 或 `+08:00`）。
- **期中欄位只增不改**：session 的期中 10 鍵、每一下的期中 18 欄留在最前面、順序不變，新鍵接在後面。
- **JSON Schema 只驗形狀**。跨欄位的規則（例：`state` 是 failed 才有 `error`、事件 `seq` 要連續、關鍵幀的 `rep` 要在 `reps` 裡）寫在 Zod 的 refine，匯不進 JSON Schema。要連這些一起驗，用 `npm run validate`。
- 範例檔全是合成數值，不放真人影片路徑。各概念的範例各自示範，數字不保證彼此一致（例：`report/rule_model_disagree.json` 用另一個 session_id `demo-bicep-0003`）。範例裡的 MCP 名字（`judge_ask` 等）只是示意，正式名字看 MCP 命名表（C1g）。

## 欄位重點

**Session**（`src/session.ts`）＝期中 10 鍵＋`schema_version`、`user_id`、`created_at`、`keyframes[]`、`set_metrics`、`metrics_meta[]`、`framing`、`set_bounds`、`series_ref`、`media`。

- `framing`、`set_bounds`：那一站還沒產生時填 null。`series_ref`：沒有逐幀序列時填 null。
- `media`：物件一定在；`video_url`、`expires_at` 沒有時填 null。
- `perf`：期中 3 欄不變，後面接 `pose_ms_total`、`count_ms_total`（骨架、計次兩站的毫秒數）。這兩欄是選填：可以不出現（期中只輸出前 3 欄），出現時是數字或 null。
- `metrics_meta[]`：`label`、`description` 是英文，中文由前端照 `key` 對字串。`reps[].metrics` 和 `set_metrics` 裡的每個鍵都要在這裡有一筆。
- `reps[].rule_checks[]`：`threshold` 是門檻，`value` 是這一下量到的值（注意：期中規則檔用 `value` 放門檻）。`status` 是 unobservable 才有 `reason`；是 flagged 才有 `triggered_by`。flagged 那筆的 `feature`、`op`、`threshold`、`value` 記觸發的那個條件（`or` 條件觸發時是 `or` 的特徵）；其他狀態記主要條件；unobservable 的 `value` 是 null。
- `reps[]` 頂層的特徵值：看得到的規則（ok、flagged），每個條件用到的特徵都放一個同名欄位，值和 `rule_checks` 判定時用的一樣；看不到的規則不放。期中 18 欄已經有的（例 `trunk_swing_deg`）不重複放。

**Series**（`src/series.ts`，逐幀序列）＝`session_id`、`fps`、`sample_fps`、`duration_sec`、`keypoint_names`、`frames[]`、`angle_meta[]`、`reps[]`、`track`。

- `keypoint_names`：剛好是期中 17 點、順序不變。`frames[].kp`：17 個 `[y, x, score]`，y／x 是畫面相對座標 0–1（期中 `unletterbox` 沒夾，後端寫入前要夾到 0–1）。所有時間都不能超過 `duration_sec`（容許半幀誤差；`duration_sec` 不小於最後一幀的 `t_sec`）。
- 選填（可以不出現，是「不省略 key」的例外）：`frames[]` 的 `frame_idx`、`in_frame`、`counter_value`、`phase`，`reps[]` 的 `t_peak`。`angles` 裡的每個鍵都要在 `angle_meta` 有一筆。
- `reps[].phases[]`：名稱只有 ascent、top、descent、bottom（照動作的意思；期中狀態機的 TOP／BOTTOM 是照角度大小取名，後端要依動作方向對應）。每段照時間順序、不重疊、名稱不重複（`frames[].phase` 在兩段交界那一幀歸前一段）；`reps[]` 照 `t_start` 排、彼此不重疊；每段、`key_times`、`t_peak` 都要在這一下的起訖內。
- `track`：座標是畫面相對座標 0–1，不放公尺。還沒做好時 `available: false`＋`unavailable_reason`，`points`、`rep_times` 是空陣列；`available: true` 時至少要有一個點。
- 範例 `series/bicep_curl_6reps.json` 和 `session/bicep_curl.json` 是同一場（`demo-bicep-0001`）：每下起訖、關鍵幀時間、影片長度一致，測試會檢查。

**JobStatus、ProgressEvent**（`src/job.ts`）

- stage 的 `state` 沒有 timeout：總管回的 timeout 轉成 failed＋`error.code`＝timeout。
- 事件的 `kind`、`name`、`ok`、`stub` 只有 `phase`＝mcp_call 有值，其他 phase 填 null。mcp_call 成功時 `state` 是 done，失敗是 failed。
- mcp_call 的 `stub`：這次 MCP 回應的 meta 標了 `stub: true`（D1c 假站回的是合約範例）就是 true，沒標是 false。D1d 從回應 meta 帶進事件，D1e 照它填 JobStatus 的 `tool_calls[].stub`。呼叫失敗丟例外時沒有回應可讀，記 false；要確定是不是假站，另看 MCP 元件清單的 `meta.stub`。
- `ms`：只有 end 與 mcp_call 有值。`error`：`state` 是 failed／timeout 才有。

**Report**（`src/report.ts`）＝期中 coach 輸出 5 鍵＋`schema_version`、`session_id`、`user_id`、`exercise`、`trace`、`system1`、`removed`、`omitted`、`errors`、`meta`、`policy`、`sections`、`reps`。

- `sections`：`overview`（概況句＋次數、視角、時長、取景）、`to_fix`（句子 id，最多 3 個，也不能超過 `policy.max_to_fix`）、`did_well`（句子 id 或 null）、`next_set`（句子 id、`focus_rule_id`、`rest_sec`、`rest_basis`）。段落指到的句子，`section` 要和段落一致。
- 每句＝期中 7 鍵＋`section`、`check_ids`、`basis`、`keyframes`、`certainty`、`rank_reason`、`verifier`。form 類句子一定要有 `basis.rule` 或 `basis.model`。不是 verified 的句子要有 `reason_code`；rewritten 要留 `original_text`。
- `reps[]`：筆數等於 `sections.overview.reps_counted`。每列 `check_id`＝`r<第幾下>:<rule_id>`，全報告不重複；句子的 `check_ids` 要指得到。`n_issues`＝outcome 是 fix 的列數；有 fix 才是 `status: fix`。
- 檢查清單每列的 `rule.triggered_by`、句子的 `basis.rule.triggered_by` 和 session 的 `rule_checks` 一樣：`feature`、`value` 是主條件的；被「或」條件觸發時寫 `or:<feature>`，主條件觸發寫 `primary`，沒標要改時是 null。寫 `primary` 時 `value` 一定要過門檻。「或」條件觸發時，句子的 `basis.rule` 照樣寫主條件的 `feature`、`value`，`triggered_by` 寫 `or:<feature>`，實際觸發的值放在 `evidence`。
- `evidence[].field` 只用數據列頂層的欄位（PM 決定，查核 C5 只讀頂層），不用 `metrics.*` 這類巢狀路徑。頂層沒有的特徵值（例：離心秒數在 `metrics.tempo_eccentric_sec`）就引用 `flags`（`{"rep": 5, "field": "flags", "value": "eccentric_fast"}`）。form、count、tempo 句的 `evidence` 不能是空的（next_set 段也一樣）。合法範例裡 verified、rewritten 的句子，拿同 `session_id` 的 session 範例跑規則查核（C1–C7）要全過：`tests/verifier/test_contract_report_fixtures.py`。
- `verdict` 的意思是「有沒有這個錯」：yes＝有、no＝沒有。檢查清單的 `model.probability`＝「有這個錯」的機率：是非題（noul）就是 `probabilities.true`，`verdict` 照它和 `threshold_yes`／`threshold_no` 判；單選題（choice、score 題都算）是題庫標成「有」的選項機率加總（哪些選項算「有」、「沒有」由題庫定，D4 定格式、X5 填；cannot_tell 兩邊都不算）。選項是 none／slight／large／cannot_tell 這一型時，只有 large 算「有」，slight 算「沒有」（C8，PM 12/11）：`probability` 一定要等於 `probabilities.large`，合約會擋（例：slight 0.16＋large 0.15 不能寫成 0.31）。「有」的加總 ≥ 0.7 是 yes；「沒有」的加總 ≥ 0.7、而且「有」的加總 ≤ 0.3 是 no；其他是 uncertain。機率加總容許差 0.02，四捨五入後可能出現「沒有」≥ 0.7、「有」卻 > 0.3（例：「沒有」0.70、「有」0.31），這時填 uncertain。合約只檢查 yes ⇔ `probability` ≥ `threshold_yes`、寫 no 時 `probability` ≤ `threshold_no`，以及上面 large 那一條。
- 說出口的話要和檢查清單一致：`summary`、`next_set_tip` 照抄概況句、下一組句的 `text`；`focus_rule_id` 和 to_fix、next_set 段句子根據的規則，至少要有一列 outcome 是 fix；不是 undecidable 的句子，`check_ids` 指到的列都要 `can_say: true`；`basis.rule.value` 要是某一列同規則、同特徵的值（「或」條件觸發時檢查列記主條件，特徵不同就不比）；`rank_reason.n_reps`＝`check_ids` 涵蓋的下數。`reps[].rep`、`to_fix`、句子 id（含 `removed`）都不能重複；`removed`、`omitted` 的 `check_ids` 也要指得到。
- `meta`：`source`、`verified_by`、`prompt_ref`、`llm_fallback`、`model`。`model` 是寫這份報告的語言模型 id（實際回答的那一個，主用或備援模型都算，例 `qwen/qwen4-35b-a3b`），由 D6a 填；走備援、沒用語言模型（`llm_fallback: true`）時一定是 null。反方向合約不管：`llm_fallback` 是 false 時 `model` 也可以是 null（例：fixture 來源沒呼叫模型）。決策模型看檢查列的 `model`，姿勢後端看 session 的 `model.pose`，不放這裡。
- `system1`：沒帶 compare 時是 null；有的話 `text` 是 null 就要有 `error`。`text` 上限 8000 字（其他自由文字是 2000），超過時後端存 null＋`error`（ROY-666）。

**JudgeResult**（`src/judge.ts`，匯出檔與範例目錄叫 `judge_result`）

- `probabilities`：選項→機率（noul 的鍵是 `"true"`、`"false"`；score 的鍵是等級編號）。至少兩個選項，加總 1 ± 0.02。這是模型回傳的選項機率，沒有校準過。
- `choice`：noul、choice 是選項字串，score 是數字。`confidence` 可以是 null（有的模型 score 題回 0）。
- `verdict`：yes（≥0.7）、no（≤0.3）、uncertain、not_visible（不可判，`judgeable` 是 false）。0.7／0.3 是提案值、未校正。
- `status` 不是 ok（timeout、unavailable）時，`choice`、`probabilities`、`verdict` 填 null，`judgeable` 是 false。
- `used_frames`：用到的關鍵幀 id（session 的 `keyframes[].id`）。

## 端點

端點表不寫死在文件裡：`npm --prefix contracts run api:list` 從各概念的 `endpoints` 印出。`POST /api/jobs` 的 multipart 欄位見 `src/job.ts` 的 `UPLOAD_FIELDS`。錯誤一律回 `{error:{code,message}}`（`ErrorResponse`），代碼表在 `src/errors.ts` 與 [`api.md`](api.md)。

## 加一個概念

只加檔，不改腳本：

1. `src/<概念>.ts` 匯出 `schemas`（名稱→Zod）、`contractNames`（`--schema` 名→schema 名）、`endpoints`（mock、`api:check`、`api:list` 自動用）、`fixtures`（範例檔→schema 名；壞檔寫 `{schema, expect}`，`expect` 是擋下原因一定要出現的字）。
   概念名預設是檔名；要不同時另外匯出 `concept`（例：`judge.ts` 匯出 `concept = "judge_result"`）。
2. 範例檔放 `fixtures/<概念>/`，壞檔放 `fixtures/<概念>/invalid/`。`fixtures/` 底下沒列進 `fixtures` 的檔，`check` 會報 FAIL。
3. 跑 `export`，提交 `schema/<概念>.schema.json`。

## 合約變更

合併後要改欄位，一律開「合約變更」票：改 `src/`、改 `common.ts` 的 `SCHEMA_VERSION`、跑 `export`、補範例檔與壞檔。

`SCHEMA_VERSION` 是 session、報告和即時事件 `hello` 共用的一個值：只加欄位時改小版號（1.0 → 1.1），每個產生 `schema_version` 的地方都要跟著改。後端最好從 `schema/<概念>.schema.json` 讀 `schema_version` 的 `const`，不要寫死。合約只認目前這一版：版號一改，舊版存下來的檔（例：1.0 的 session、報告）就驗不過，要重新產生。

| 版本 | 票 | 改了什麼 |
| -- | -- | -- |
| 1.0 | ROY-618 | 期末合約第一版 |
| 1.1 | ROY-727 | 報告 `meta` 加 `model`（寫報告的語言模型 id；`llm_fallback` 是 true 時 null）；進度事件加 `stub`（mcp_call 的回應是不是假站，其他 phase 填 null） |
