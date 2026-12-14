# API 規則（C1d）

前端、mock、後端共同的 HTTP 規則。**端點表不寫在這裡**：跑 `npm --prefix contracts run api:list` 從程式印出（正本是各概念 `src/<概念>.ts` 的 `endpoints`），避免兩份漂移。後端照這份實作，用 `api:check` 自驗，不改合約；要改格式開「合約變更」票。

## 1. 分析一律非同步

Cloudflare 代理層單一請求上限 100 MB、回應逾時 125 秒（<https://developers.cloudflare.com/workers/platform/limits/>），分析跑不完一個請求：

1. `POST /api/jobs`（multipart，欄位見 `src/job.ts` 的 `UPLOAD_FIELDS`）→ 收完檔就回 **202** `{job_id}`，不等分析。
2. 輪詢 `GET /api/jobs/{job_id}`（建議每 1 秒）看 `state` 與每一站；或用 `GET /api/jobs/{job_id}/events?after=<上次最後的 seq>` 只拿新事件。
3. `state` 是 done 時用 `session_id` 拿 `GET /api/sessions/{session_id}`；failed 時看 `error.code`。
4. 要看這個工作用到哪些 MCP namespace：`GET /api/jobs/{job_id}/mcp`（`src/mcp_usage.ts` 的 `McpUsage`，ROY-762）。後端讀稽核檔 `runs/mcp_audit.jsonl`，依 namespace 分組回呼叫次數、失敗次數、總毫秒；主 MCP server 掛的 namespace 全列（目前 7 個：vision、standards、judge、verifier、profile、session、coach），沒用到的列 0。沒有這個工作回 404 `not_found`。只加端點，`JobStatus` 不變。
5. 要看這個工作的完整流程紀錄：`GET /api/jobs/{job_id}/mcp/calls`（`src/mcp_calls.ts` 的 `McpCalls`，ROY-787）。每次 MCP 呼叫照稽核檔順序（參數只給鍵名），加上決策模型（`runs/judge_calls.jsonl`）、語言模型（`runs/llm_calls.jsonl`，不給提示詞與原文）與查核結果（報告的 claims、removed）。決策模型那一下沒拿到回應（逾時、出錯、這個視角不問）時 `judge` 的那一列 `model` 是 null、`outcome` 不是 `ok`（ROY-795，範例 `live_timeout.json`）。`judge` 每一列的 `question_ids`（optional，ROY-798）是這一下實際問模型的題：這個視角不問的題不在裡面，整下都不問（`outcome` 是 `view_not_supported`）是空陣列；`answers` 照舊列題庫的每一題；舊紀錄沒有這欄時不給這個鍵。不給 user_id。沒有這個工作回 404 `not_found`。即時那組（ROY-781）的 `job_id` 是 `web-<set_key>`（set_key 是 UUID，大小寫都收）：不是工作，只用稽核檔裡這組的列（每一下 `judge_ask_live_rep`、`verifier_check_rep` 各一列，`step_id` 是 `live_rep`；Verifier 的 `rep` 取參數 `rep_row.rep`），`judge` 是 `runs/judge_calls.jsonl` 裡 `session_id` 是 `web-<set_key>` 的列（ROY-792，每一下的模型、耗時、花費、每題回答；沒有紀錄是空的），`llm` 是空的、`verifier` 是 null；`t_ms` 從只記到秒的稽核時間推算，是約略值，順序看 `seq`（ROY-792）；稽核裡沒有這組的列也回 404 `not_found`；回應帶 `Cache-Control: no-store`（流程紀錄頁每 2 秒重讀）。不屬於任何工作的呼叫（ROY-789）的 `job_id` 是保留字 `other`：只用稽核檔裡 `job_id` 是 null 的列（例：存背景的 `profile_save`），最近 50 列、最新的在前（`seq` 1 是最新的），`t_ms`、`started_at` 是 null（沒有工作可以當起點，畫面用每列的 `ts`）；沒有這種列也回 200、`calls` 是空陣列；回應帶 `Cache-Control: no-store`。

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
| `unsupported_media_type` | 415 | 即時每一下（`POST /api/live/reps`）的請求不是 `multipart/form-data` |
| `video_too_long` | 422 | 影片超過 `limits.max_duration_sec` |
| `decode_failed` | 422 | 影片檔壞掉、讀不出畫面 |
| `bad_image` | 422 | 即時每一下的關鍵幀不是 JPEG／PNG、解不開、超過 300 KB，或任一邊不在 256–1568 px |
| `rate_limited` | 429 | 太頻繁；附 `Retry-After` 標頭（秒） |
| `set_cap` | 429 | 即時每一下：同一組（`set_key`）問模型的下數到了上限（`GC_LIVE_JUDGE_MAX_REPS`） |
| `internal` | 500 | 後端自己出錯 |
| `busy` | 503 | 即時每一下：同時在問模型的下數滿了（`GC_LIVE_JUDGE_CONCURRENCY`），不排隊；附 `Retry-After` |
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
- mock 不要求示範碼：沒帶 `Authorization` 也回資料，帶了就要是 `Bearer <碼>` 的格式（格式錯回 401）；所以 mock 的 `/api/health` 照實回 `auth: "none"`，設定頁不顯示示範碼欄位（ROY-784）。真後端沒帶就回 401，所以前端從第一天就要帶；`?scenario=unauthorized` 可以試 401 的畫面。
- `api:check` 的寫入（PUT 背景、上傳）用 `--write-user`（預設 `apicheck_user`），不要拿真人的；`--read-only` 只打 GET。
- 只對 mock 跑綠，不代表後端符合合約；後端要自己對真入口跑一次 `api:check`，把輸出貼在 PR。

## 7. 即時（C1f）

正本是 `src/live.ts`（事件、控制訊息、HTTP 格式、端點表 `liveEndpoints`）；範例在 `fixtures/live_event/`；匯出檔 `schema/live_event.schema.json` 整個檔就是一則 `LiveEvent`，後端送出前可以直接拿它驗形狀；跨欄位的規則（例：提示的 `reps` 要連續、`dropped` 不大於 `received`、一組最多 3 則）是 Zod 的 refine，匯不進 JSON Schema，要連這些一起驗用 `npm --prefix contracts run validate -- LiveEvent <檔>`（時間軸用 `LiveEventTimeline`）。前端 import `@groundedcoach/contracts/live`。

即時端點不在 `api:list`、`api:check`、mock 裡：要先建立場次、靠 `live_id` 串起來，還有 WebSocket，無狀態的 HTTP 探測做不了。所以這一節自己列端點表（開頭「端點表不寫在這裡」的例外），表的每一欄由 `tests/live.test.ts` 和 `liveEndpoints` 比對。前端的假傳輸照 `fixtures/live_event/` 兩段時間軸的 `t` 重播。

### 端點（`liveEndpoints`）

| 方法 | 路徑 | 成功 | 驗證 | 請求 | 回應 | 範例檔 |
|---|---|---|---|---|---|---|
| POST | `/api/live/sessions` | 201 | 示範碼 | LiveSessionCreate | LiveSession | `session_created.json` |
| GET | `/api/live/sessions/{live_id}` | 200 | live_id | — | LiveSession | `session_live.json` |
| DELETE | `/api/live/sessions/{live_id}` | 200 | live_id | — | LiveSession | `session_closed.json` |
| GET | `/api/live/rtc/ice` | 200 | 示範碼 | — | IceServers | `ice_stun_only.json`、`ice_with_turn.json` |
| POST | `/api/live/rtc/offer` | 200 | live_id | RtcOffer | RtcAnswer | `rtc_answer.json` |
| WS | `/api/live/ws?live_id={live_id}` | 101 | live_id | LiveControl（文字）＋JPEG（二進位） | LiveEvent | `bicep_curl_10reps.json`、`ws_resume_discarded.json` |

`live_id` 不存在、過期或那一場已結束：HTTP 回 404 `not_found`；WebSocket 用關閉碼 4404。

WebSocket 的關閉碼（`WS_CLOSE_CODES`）：

| 關閉碼 | 什麼時候 | 手機要重連嗎 |
|---|---|---|
| 1000 | 這一場結束，`closed` 事件送完後 | 不要 |
| 1009 | 單則訊息超過 `GC_WS_MAX_BYTES` | `GC_LIVE_RESUME_SEC` 內可以用同一個 `live_id` 再連；不要重送那一幀 |
| 4404 | `live_id` 不存在、過期或那一場已結束 | 不要 |
| 4408 | 超過 `GC_WS_IDLE_SEC`（後端預設 30，要比手機 ping 的 10 秒長得多）沒收到手機的任何訊息（影格、控制訊息都算） | `GC_LIVE_RESUME_SEC` 內可以再連 |
| 4409 | 同一個 `live_id` 被新連線接走（先送 `closed`（superseded）） | 不要 |
| 其他 | 1001、1006、1011 這類網路或伺服器異常 | `GC_LIVE_RESUME_SEC` 內可以再連 |

### 流程

**WebRTC（主）**

1. `POST /api/live/sessions`（body `{exercise, user_id, lang?}`）→ 201，拿到 `live_id`（`state` 是 waiting）。`lang` 選填（en｜zh，和上傳的 `lang` 一樣），這一場的報告用它寫；沒給用後端預設 `GC_LANG`。前端帶目前的介面語言。
2. `GET /api/live/rtc/ice` → `iceServers`，原樣交給 `new RTCPeerConnection({iceServers})`。預設只有 STUN；TURN 金鑰先不建，直連不通再請 Boss 建，憑證由後端發短效的，金鑰不進前端。
3. 先建 DataChannel `gc-events`，再加鏡頭軌（不收音），然後 `createOffer`、`setLocalDescription`，**等 `iceGatheringState` 變 complete** 才 `POST /api/live/rtc/offer`（body `{live_id, type, sdp, rotate}`，整份 SDP）→ `{type: "answer", sdp}`。aiortc 不支援 trickle，沒有 `a=candidate` 的 offer 會被擋。
4. DataChannel 開了，後端先送 `hello`，之後的事件都走它；手機的 `ping`、`end_set` 也走它。
5. 停止：`DELETE /api/live/sessions/{live_id}` → 後端送 `closed`（stopped）。

**WebSocket（備援）**

1. 同上建立場次。
2. 開 `WS /api/live/ws?live_id=<id>`，後端先送 `hello`。
3. 上行：一則二進位訊息＝一張 JPEG（`FF D8` 開頭，沒有前綴）；文字訊息＝`LiveControl`。建議長邊 480、每秒 10 張；超過 `GC_WS_MAX_BYTES` 關閉碼 1009；不是 JPEG 回 `error`（bad_frame），丟這一幀，不斷線。
4. 下行：文字訊息＝`LiveEvent`。

### 規則

- **同時一場**：建立新場次時，舊的那場收到 `closed`（superseded）後關掉，不回 429。
- **同一個 `live_id` 再接上**（續接、換傳輸、另一個分頁）：舊連線收到 `closed`（superseded）後結束（WebSocket 關閉碼 4409；WebRTC 沒有關閉碼，靠這則事件），這一場沒結束，在新連線上繼續，新連線拿到 `resumed` 是 true 的 `hello`。收到 `closed` 的一律不要重連。
- **驗證（第 4 節的例外）**：建立場次和拿 ICE 照第 4 節帶示範碼；其他四個（GET、DELETE 場次、送 offer、WebSocket）只認 `live_id`，不帶 `Authorization`（128 位元隨機值，過了 `expires_at` 失效；瀏覽器的 WebSocket 帶不了標頭），守門要放行這四個。
- **跨來源**：結束場次用 `DELETE`，CORS 允許的方法要多列 `DELETE`。
- **錯誤**：照第 3 節的代碼表。body 不對、`user_id` 不合第 4 節的格式、`exercise` 不在動作目錄（是 body 的欄位，不是路徑，所以不回 404）都回 400 `bad_request`；`live_id` 不存在、過期或那一場已結束回 404 `not_found`。
- **事件**：一則一個 JSON。`seq` 從 1 起每則加 1，續接後接著編，斷線期間的事件不補送（會跳號）；`t` 是從建立場次起算的秒數（後端時鐘）。
- **hello**：接上或續接後的第一則，前端收到才算連上。續接時 `resumed` 是 true，帶目前的 `set`、`count`，畫面以它為準。
- **計次**：`rep_counted` 的 `count` 從 1 起每則加 1。一組結束（`set_end` 或 `set_discarded`）後 `set` 加 1、`count` 從 0 重來。
- **一組結束**：`set_end`（存成一場，帶 `session_id`；`reason` 是 idle、end_set 或 closed）→ 稍後 `report_ready`（同一個 `session_id`，用 `GET /api/sessions/{session_id}` 拿）。一下都沒有或太少下 → `set_discarded`，不存檔。手機送 `end_set` 可以提早結束，重複送只算一次。
- **重大錯誤提示 `cue`**（D14b 產生）：只報規則算得出的；同一個錯連續 2 下才報；一組最多 3 則，後端擋，前端也守一次。根據攤平在最外層（不另包物件）：連續的那幾下 `reps`，觸發的條件 `feature`、`op`、`threshold`、`value`、`unit`；`rep` 是觸發的那一下，`n_in_set` 是這一組的第幾則。沒有模型機率：決策模型等一組做完才問。`text` 有 en、zh（規則檔原文，不經 LLM），照介面語言選。
- **被擋下的提示**：`set_end` 帶 `cues_suppressed`（`rule_id`、`reason`、`reps`），事後報告可以補講。`reason` 有 set_limit、below_min_hits、not_major、duplicate、unknown_rule、view_mismatch、unobservable、no_value、stale。
- **心跳**：手機每 10 秒送 `ping`，後端回 `pong`（帶回 `t_client`）；後端至少每 15 秒送一則 `stats`（收幀數、丟幀數、每秒幀數）。手機 30 秒什麼都沒收到就當斷線、重連。
- **斷供**：接著但 `GC_LIVE_STALL_SEC` 秒沒有影格 → `stalled`；超過 `GC_LIVE_IDLE_CLOSE_SEC` → `closed`（idle）。
- **續接**：斷線後 `GC_LIVE_RESUME_SEC` 內用同一個 `live_id` 再接（WebSocket 重連，或重新送 offer）。
- **延遲量測**：`GC_LIVE_TIMING=1` 時 `rep_counted`、`cue`、`keypoints` 帶 `timing`（`t_recv`、`t_pose_done`、`t_emit`），其他時候是 null。
- **keypoints**：17 點，期中的 COCO 順序，每點 `[y, x, score]`、0–1（關節出畫面時模型會給超出 0–1 的值，後端送出前要夾）；給疊圖用，後端可以不送，前端不靠它計次。
- **error**：bad_frame、bad_message 不斷線；engine_error 之後接 `closed`（error）。

**風險**：事件走 DataChannel 是提案。D7b2 第一步若發現不穩，改成另開一條 WebSocket 收事件（訊息格式不變），並開合約變更。

## 8. 即時頁每一下問模型（ROY-781 prototype）

正本是 `src/live_rep.ts`（`LiveRepMeta`、`LiveRepResult`、`LiveRepPeak`、`LIVE_REP_LIMITS`、`LIVE_REP_ERRORS`）；範例在 `fixtures/live_rep/`；匯出檔 `schema/live_rep.schema.json` 整個檔就是一則 `LiveRepResult`（peak 的回應用 `$defs/LiveRepPeak`）。後端要 `GC_LIVE_JUDGE=on` 才開這個端點，而且會真的呼叫付費模型，所以不在 `api:list`、`api:check`、mock 裡。

| 方法 | 路徑 | 成功 | 驗證 | 請求 | 回應 |
|---|---|---|---|---|---|
| POST | `/api/live/reps` | 200 | 示範碼（`GC_API_OPEN=1` 或 `GC_API_NO_CODE=1` 時不用） | multipart：`meta`（LiveRepMeta 的 JSON，≤ 8 KB）＋`bottom`（必填）、`mid`、`top` | LiveRepResult |
| POST | `/api/live/reps`（`meta.phase` 是 `peak`） | 200 | 同上 | multipart：`meta`＋`bottom`（必填）、`mid`、`top`；`rules` 可不給 | LiveRepPeak |
| POST | `/api/live/reps`（`meta.phase` 是 `final`） | 200 | 同上 | multipart：只有 `meta`（要有 `rules`，不帶圖） | LiveRepResult |

- 圖：JPEG 或 PNG（看檔頭），每張 ≤ 300,000 bytes，每邊 256–1568 px；整個請求 ≤ 1,000,000 bytes（`GC_LIVE_REP_MAX_BYTES`）。
- 後端把圖存成 `keyframes/web-<set_key>/rep<k>_<role>.jpg`，經 MCP 依序呼叫 `judge_ask_live_rep`、`verifier_check_rep`（`mcp_audit.jsonl` 每一下兩列，`job_id` 是 `web-<set_key>`）。
- 模型失敗（逾時、出錯、看不到）也回 200：`model.judgeable` 是 false、`reason` 寫原因，`checks` 只靠規則。
- `checks` 只列 `meta.rules` 送了的規則；規則一方是瀏覽器算的（`rule_source: "browser"`），報告用後端的規則，兩邊可能不一樣。瀏覽器的旗標和規則檔門檻對不上時，那一列的 `rule.value` 填 null。
- 錯誤：400 `bad_request`（part 或 meta 不對；phase 和 part 對不上）、401 `unauthorized`、404 `not_found`（`GC_LIVE_JUDGE` 沒開）、413 `too_large`、415 `unsupported_media_type`（不是 multipart）、422 `bad_image`（解碼前先看檔頭的寬高；檔頭讀不出寬高也擋）、429 `rate_limited`（每個示範碼每分鐘 40 下，附 `Retry-After`；final 另一個窗）、429 `set_cap`（同一個 `set_key` 最多 30 個請求，同一下重送也算一次；final 不算）、503 `busy`（同時 4 下在問，不排隊，附 `Retry-After: 1`；final 不佔）、500 `internal`（設定壞了、關鍵幀寫不進去、verifier 出錯；寫不進去時不扣額度）。三個上限在驗圖之前先查（滿了不解碼）。每分鐘、每組、同時三個上限是擋費用的，`GC_API_OPEN=1`、`GC_API_NO_CODE=1` 時照樣有效。

### 分兩段送：最高點先送幀（ROY-796，`meta.phase`）

目的：模型在使用者放下時就開始判斷，不用等結算（規則引擎固定約 600 ms）之後才送圖。不給 `phase` 就是上面一次做完，舊前端照樣能用。

1. **peak**：動作到位（最高點）時送 `meta`（`phase: "peak"`，`rules` 可不給、空陣列或目前知道的幾條，後端不用；送了照樣驗）＋`bottom`（必填）、`mid`、`top`。後端存圖、只呼叫 `judge_ask_live_rep`，把結果暫存在記憶體，回 `LiveRepPeak`：`{set_key, rep, phase: "peak", model, timing: {model_ms, total_ms}}`，沒有 `checks`。模型失敗也回 200（`model.reason` 寫原因）。算進每分鐘、每組、同時三個上限；同時名額佔到模型問完（peak 的連線斷了，模型照樣問完、暫存）。
2. **final**：這一下結算時只送 `meta`（`phase: "final"`，最終的 `rules` 1–16 條），**不帶圖**（帶了回 400）。後端找同一下（`set_key`＋`rep`，`exercise` 也要一樣）peak 的結果：peak 還在跑就等，最多 `GC_LIVE_JUDGE_TIMEOUT_S`（預設 3 秒，不會取消 peak）；再呼叫 `verifier_check_rep`，回完整的 `LiveRepResult`。`model` 就是 peak 那次的摘要；`checks[].keyframes` 是 peak 送的圖。
   - 沒有 peak（沒送、被 429／503 擋掉、過期、被擠掉）→ `model.reason` 是 `no_peak`；等超過 `GC_LIVE_JUDGE_TIMEOUT_S` → `timeout`；peak 的模型失敗 → 照它的原因。以上都只靠規則（`cross_check` 是 `no_model_result`）。
   - `timing.model_ms` 是這次請求等 peak 的時間（peak 早就問完或沒有 peak 是 0）；模型本身多久看 `model.latency_ms`。
   - final 不呼叫模型：不算每組上限（不然一下算兩次）、不佔同時名額；每分鐘另外一個窗，數字和 peak 一樣（`per_min`），超過回 429 `rate_limited`（訊息寫 final）。
3. **暫存**：key 是 `set_key`＋`rep`，從 peak 開始問起算 `peak_ttl_s`（60 秒）過期，整個後端最多 512 下（滿了丟最舊的），重啟就沒了。同一下再送 peak，換成後到的。final 拿了不刪：final 重送拿得到一樣的模型結果（會多一列 verifier 稽核）。
4. **稽核**：peak 寫一列 `judge_ask_live_rep`、final 寫一列 `verifier_check_rep`，`job_id` 都是 `web-<set_key>`，所以流程紀錄頁照舊每一下兩列（兩列中間可能夾著下一下的 peak）。
5. `phase` 只收 `peak`、`final`；其他值（含 null）回 400。peak 沒有 `bottom` 回 400，final 少 `rules` 回 400。
6. **順序**：後端只等「已經收到」的 peak（peak 的整個請求讀完、圖驗完存好才登記）。上傳慢時，很小的 final 可能比帶圖的 peak 先到，後端就當沒有 peak（`no_peak`），peak 那次的模型照樣花錢。前端要避免的話，final 等 peak 的請求有結果（回應、錯誤或自己放棄）再送；只想省一次來回的話可以直接送，後端會等已登記、還在問的 peak。peak 被 429／503 擋掉時照樣送 final（只靠規則），或改送不給 `phase` 的整包。
