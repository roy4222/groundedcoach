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
| report | `contracts/schema/report.schema.json` | Report（步驟 2 加） |
| judge_result | `contracts/schema/judge_result.schema.json` | JudgeResult（步驟 2 加） |
| series | `contracts/schema/series.schema.json` | Series（`$defs.track`＝手腕軌跡） |
| user_profile | `contracts/schema/user_profile.schema.json` | UserProfile（另有 ProfileUpdate：PUT 的 body） |
| policy | `contracts/schema/policy.schema.json` | Policy |
| catalog | `contracts/schema/catalog.schema.json` | Catalog |
| standards | `contracts/schema/standards.schema.json` | Standards（＝MCP `gc://standards/rules/{exercise}`） |
| questions | `contracts/schema/questions.schema.json` | Questions（＝MCP `gc://standards/questions/{exercise}`） |
| history | `contracts/schema/history.schema.json` | History |
| weekly_stats | `contracts/schema/weekly_stats.schema.json` | WeeklyStats |
| rest_advice | `contracts/schema/rest_advice.schema.json` | RestAdvice |
| limits | `contracts/schema/limits.schema.json` | Limits |
| health | `contracts/schema/health.schema.json` | Health |

`validate` 也認 schema 名本身（例：`ProgressEventList`、`JobCreated`、`ErrorResponse`）。

## 規則

- **不適用填 null，不省略 key**（期中 `src/groundedcoach/schema/__init__.py:1` 的慣例）。例外只有合約明寫「選填」的鍵：stage 的 `name.zh`、session 的 `perf.pose_ms_total`、`perf.count_ms_total`，以及 series 的幾個選填鍵（見下面 Series）。
- **物件不收多餘的鍵**（匯出檔帶 `additionalProperties: false`）。「名稱→值」的表除外：`metrics`、`set_metrics`、series 的 `angles`。後端要多輸出一個鍵，先開「合約變更」。
- **無影像**：所有字串超過 2000 字、含 `base64,`、或以 `/9j/`、`iVBOR` 開頭就擋（照期中 `counting/session.py:82-99`）。影像只存相對路徑參照。
- **單位**：只用 `common.ts` 的 `Unit`（`deg`、`sec`、`deg_per_sec`、`pct`、`pct_of_first_rep`、`torso_len`、`count`、`ratio`）。沒有公尺、公分、毫米。不給總分。
- **時間**：ISO 8601，要帶時區（`Z` 或 `+08:00`）。
- **期中欄位只增不改**：session 的期中 10 鍵、每一下的期中 18 欄留在最前面、順序不變，新鍵接在後面。
- **JSON Schema 只驗形狀**。跨欄位的規則（例：`state` 是 failed 才有 `error`、事件 `seq` 要連續、關鍵幀的 `rep` 要在 `reps` 裡）寫在 Zod 的 refine，匯不進 JSON Schema。要連這些一起驗，用 `npm run validate`。
- 範例檔全是合成數值，不放真人影片路徑。範例裡的 MCP 名字（`judge_ask` 等）只是示意，正式名字看 MCP 命名表（C1g）。

## 欄位重點

**Session**（`src/session.ts`）＝期中 10 鍵＋`schema_version`、`user_id`、`created_at`、`keyframes[]`、`set_metrics`、`metrics_meta[]`、`framing`、`set_bounds`、`series_ref`、`media`。

- `framing`、`set_bounds`：那一站還沒產生時填 null。`series_ref`：沒有逐幀序列時填 null。
- `media`：物件一定在；`video_url`、`expires_at` 沒有時填 null。
- `perf`：期中 3 欄不變，後面接 `pose_ms_total`、`count_ms_total`（骨架、計次兩站的毫秒數）。這兩欄是選填：可以不出現（期中只輸出前 3 欄），出現時是數字或 null。
- `metrics_meta[]`：`label`、`description` 是英文，中文由前端照 `key` 對字串。`reps[].metrics` 和 `set_metrics` 裡的每個鍵都要在這裡有一筆。
- `reps[].rule_checks[]`：`threshold` 是門檻，`value` 是這一下量到的值（注意：期中規則檔用 `value` 放門檻）。`status` 是 unobservable 才有 `reason`；是 flagged 才有 `triggered_by`。

**Series**（`src/series.ts`，逐幀序列）＝`session_id`、`fps`、`sample_fps`、`duration_sec`、`keypoint_names`、`frames[]`、`angle_meta[]`、`reps[]`、`track`。

- `keypoint_names`：剛好是期中 17 點、順序不變。`frames[].kp`：17 個 `[y, x, score]`，y／x 是畫面相對座標 0–1（期中 `unletterbox` 沒夾，後端寫入前要夾到 0–1）。所有時間都不能超過 `duration_sec`（容許半幀誤差；`duration_sec` 不小於最後一幀的 `t_sec`）。
- 選填（可以不出現，是「不省略 key」的例外）：`frames[]` 的 `frame_idx`、`in_frame`、`counter_value`、`phase`，`reps[]` 的 `t_peak`。`angles` 裡的每個鍵都要在 `angle_meta` 有一筆。
- `reps[].phases[]`：名稱只有 ascent、top、descent、bottom（照動作的意思；期中狀態機的 TOP／BOTTOM 是照角度大小取名，後端要依動作方向對應）。每段照時間順序、不重疊、名稱不重複（`frames[].phase` 在兩段交界那一幀歸前一段）；`reps[]` 照 `t_start` 排、彼此不重疊；每段、`key_times`、`t_peak` 都要在這一下的起訖內。
- `track`：座標是畫面相對座標 0–1，不放公尺。還沒做好時 `available: false`＋`unavailable_reason`，`points`、`rep_times` 是空陣列；`available: true` 時至少要有一個點。
- 範例 `series/bicep_curl_6reps.json` 和 `session/bicep_curl.json` 是同一場（`demo-bicep-0001`）：每下起訖、關鍵幀時間、影片長度一致，測試會檢查。

**JobStatus、ProgressEvent**（`src/job.ts`）

- stage 的 `state` 沒有 timeout：總管回的 timeout 轉成 failed＋`error.code`＝timeout。
- 事件的 `kind`、`name`、`ok` 只有 `phase`＝mcp_call 有值，其他 phase 填 null。mcp_call 成功時 `state` 是 done，失敗是 failed。
- `ms`：只有 end 與 mcp_call 有值。`error`：`state` 是 failed／timeout 才有。

## 端點

端點表不寫死在文件裡：`npm --prefix contracts run api:list` 從各概念的 `endpoints` 印出。`POST /api/jobs` 的 multipart 欄位見 `src/job.ts` 的 `UPLOAD_FIELDS`。錯誤一律回 `{error:{code,message}}`（`ErrorResponse`），代碼表在 `src/errors.ts` 與 [`api.md`](api.md)。

## 加一個概念

只加檔，不改腳本：

1. `src/<概念>.ts` 匯出 `schemas`（名稱→Zod）、`contractNames`（`--schema` 名→schema 名）、`endpoints`（mock、`api:check`、`api:list` 自動用）、`fixtures`（範例檔→schema 名；壞檔寫 `{schema, expect}`，`expect` 是擋下原因一定要出現的字）。
2. 範例檔放 `fixtures/<概念>/`，壞檔放 `fixtures/<概念>/invalid/`。`fixtures/` 底下沒列進 `fixtures` 的檔，`check` 會報 FAIL。
3. 跑 `export`，提交 `schema/<概念>.schema.json`。

## 合約變更

合併後要改欄位，一律開「合約變更」票：改 `src/`、改 `common.ts` 的 `SCHEMA_VERSION`、跑 `export`、補範例檔與壞檔。
