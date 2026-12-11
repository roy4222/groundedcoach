# API 規則（C1d）

前端、mock、後端共同的 HTTP 規則。**端點表不寫在這裡**：跑 `npm --prefix contracts run api:list` 從程式印出（正本是各概念 `src/<概念>.ts` 的 `endpoints`），避免兩份漂移。後端照這份實作，用 `api:check` 自驗，不改合約；要改格式開「合約變更」票。

## 1. 分析一律非同步

Cloudflare 代理層單一請求上限 100 MB、回應逾時 125 秒（<https://developers.cloudflare.com/workers/platform/limits/>），分析跑不完一個請求：

1. `POST /api/jobs`（multipart，欄位見 `src/job.ts` 的 `UPLOAD_FIELDS`）→ 收完檔就回 **202** `{job_id}`，不等分析。
2. 輪詢 `GET /api/jobs/{job_id}`（建議每 1 秒）看 `state` 與每一站；或用 `GET /api/jobs/{job_id}/events?after=<上次最後的 seq>` 只拿新事件。
3. `state` 是 done 時用 `session_id` 拿 `GET /api/sessions/{session_id}`；failed 時看 `error.code`。

工作結束時各站怎麼記（`src/job.ts` 的 `JobStatus` 會擋）：

- **done**（必要站都沒失敗）：不能有 running 或 pending 的站。完成的記 done、跳過的記 skipped、失敗的非必要站記 failed 並帶 `error`；job 仍是 done，照樣有報告，前端在那一站標失敗。範例：`job/done_optional_failed.json`。
- **failed**（有必要站失敗）：不能還有 running 的站。

進度的建議站名（`stages[].id`、事件的 `step_id`）：`upload`、`ingest`、`pose`、`count`、`standards`、`judge`、`coach`、`verify`、`persist`；API 自己另外發 `done`（整個工作結束）。站名不寫死，前端照回應畫。

## 2. 上傳限制

- `GET /api/limits` 回 `max_bytes`、`max_duration_sec`、`accepted_types`。前端上傳前先擋；後端照樣再擋。
- `max_bytes` 最多 99,000,000：Cloudflare 上限 100,000,000 再留 1,000,000 給 multipart 表頭（`src/limits.ts` 有檢查）。mock 回 95,000,000 位元組、60 秒。
- 超過 `max_bytes` 回 **413** `too_large`；超過秒數回 422 `video_too_long`。上傳時查得出來的回 HTTP 錯誤；分析途中才發現的（例：解碼失敗）放進 `JobStatus.error`，代碼相同。

## 3. 錯誤格式與代碼

錯誤一律回 `{"error": {"code": "<代碼>", "message": "<一行英文>"}}`（`ErrorResponse`）。代碼表的正本是 `src/errors.ts`（`api:list` 也會印），這裡是同一份：

| code | HTTP | 什麼時候 |
|---|---|---|
| `bad_request` | 400 | 參數、欄位或 JSON 格式不對（例：少了 exercise、after 不是整數、user_id 格式錯） |
| `unauthorized` | 401 | 沒帶或帶錯 `Authorization: Bearer <示範碼>` |
| `not_found` | 404 | job、session、關鍵幀、動作不存在；未知路徑 |
| `method_not_allowed` | 405 | 路徑存在但方法不對 |
| `media_expired` | 410 | 影片或關鍵幀過了 `media.expires_at`，已清掉 |
| `too_large` | 413 | 上傳超過 `limits.max_bytes` |
| `not_a_video` | 415 | 上傳的不是影片（MIME 或檔頭不對） |
| `unsupported_codec` | 415 | 是影片，但解不了這種編碼 |
| `video_too_long` | 422 | 影片超過 `limits.max_duration_sec` |
| `decode_failed` | 422 | 影片檔壞掉、讀不出畫面 |
| `rate_limited` | 429 | 太頻繁；附 `Retry-After` 標頭（秒） |
| `internal` | 500 | 後端自己出錯 |
| `interrupted` | — | 工作被中斷（重開機、取消）；只出現在 `JobStatus`／stage 的 `error` |
| `timeout` | — | 某一站超時；只出現在 `JobStatus`／stage 的 `error` |

沒資料不是錯誤：紀錄、每週回空陣列；沒填背景回預設值（`is_default: true`）。這些都回 200，不回 404。

## 4. 守門與跨來源

- 除了 `GET /api/health`，每個 `/api/*` 都要帶 `Authorization: Bearer <示範碼>`；沒帶或不對回 401 `unauthorized`（D7a1 實作）。示範碼不進 repo、不印在 log。
- 網站在 Cloudflare、真資料直接打 Pi 的入口，所以後端要回 CORS：允許網站的來源、`Authorization` 與 `Content-Type` 標頭、`GET POST PUT OPTIONS`。
- 瀏覽器的 `OPTIONS` 預檢不會帶 `Authorization`：守門要放行 `OPTIONS`，不然網站打 Pi 全部卡在預檢的 401。
- 回 `Access-Control-Expose-Headers: Retry-After`：這個標頭不在 CORS 預設讀得到的清單裡，沒有這行，跨來源時前端讀不到 429 要等幾秒（mock 有回）。
- `user_id` 一律照 `^[a-z0-9_-]{3,64}$` 檢查（`src/user_profile.ts`），不合回 400 `bad_request`。
- 影片端點要支援 `Range`（iPhone Safari 播影片要 206）。

## 5. `/api/health`

不用示範碼。回 `status`、`version`、`commit`、`hostname`、`runner`、`namespaces`（每個掛載的 MCP namespace 有幾個工具；主 MCP server 還沒起來時是 `{}`）。格式見 `src/health.ts`，欄位照 D1e 的 `routes/health.py`。

## 6. mock 與檢查

```bash
npm --prefix contracts run mock                                     # http://127.0.0.1:8787；沒有測試影片會先用 ffmpeg 產生
npm --prefix contracts run api:check -- --base http://localhost:8787 # 逐一列出每個端點 PASS／FAIL／SKIP
npm --prefix contracts run api:check -- --base <Pi 的入口> --token <示範碼>   # 同一支驗真後端（或設 GC_API_TOKEN）
npm --prefix contracts run api:list                                 # 端點表、錯誤代碼、mock 情境
npm --prefix contracts run mock:assets                              # 只產生測試影片（mock/assets/pattern.mp4，不進 repo）
```

- `mock/handler.ts` 的 `mockFetch(request, {modules, loadFixture})` 只用 Web 標準的 Request／Response；本機 server（`mock/server.ts`）和前端 Worker 都用它。前端 dev 時 `/api/*` 由 Worker 回 mock；正式資料直接打 Pi。
- `?scenario=<情境>` 選範例（情境清單見 `api:list`）：`broken`、`failed`、`unreachable`、`empty`、`one_exercise`、`no_video`、`disagree`，以及任何有 HTTP 狀態的錯誤代碼（例 `too_large`）。`?delay=<毫秒>` 模擬慢。
- mock 的工作進度由 `job_id` 裡的起始時間推算（約 10 秒跑完），不存狀態；關鍵幀回 SVG 占位圖（真後端回 JPEG）。
- mock 不擋沒給 `user_id` 的上傳（方便隨便一個檔就能試），但給了就要合格式。真後端照 `UPLOAD_FIELDS` 要求 `user_id`。
- mock 不要求示範碼：沒帶 `Authorization` 也回資料，帶了就要是 `Bearer <碼>` 的格式（格式錯回 401）。真後端沒帶就回 401，所以前端從第一天就要帶；`?scenario=unauthorized` 可以試 401 的畫面。
- `api:check` 的寫入（PUT 背景、上傳）用 `--write-user`（預設 `apicheck_user`），不要拿真人的；`--read-only` 只打 GET。
- 只對 mock 跑綠，不代表後端符合合約；後端要自己對真入口跑一次 `api:check`，把輸出貼在 PR。
