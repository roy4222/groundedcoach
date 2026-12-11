## 7. 即時（C1f）

正本是 `src/live.ts`（事件、控制訊息、HTTP 格式、端點表 `liveEndpoints`）；範例在 `fixtures/live_event/`；匯出檔 `schema/live_event.schema.json` 整個檔就是一則 `LiveEvent`，後端送出前可以直接拿它驗形狀；跨欄位的規則（例：提示的 `reps` 要連續、`dropped` 不大於 `received`、一組最多 3 則）是 Zod 的 refine，匯不進 JSON Schema，要連這些一起驗用 `npm --prefix contracts run validate -- LiveEvent <檔>`（時間軸用 `LiveEventTimeline`）。前端 import `@groundedcoach/contracts/live`。

即時端點不在 `api:list`、`api:check`、mock 裡：要先建立場次、靠 `live_id` 串起來，還有 WebSocket，無狀態的 HTTP 探測做不了。前端的假傳輸照 `fixtures/live_event/` 兩段時間軸的 `t` 重播。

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
| 1009 | 單則訊息超過 `GC_WS_MAX_BYTES` | `GC_LIVE_RESUME_SEC` 內可以用同一個 `live_id` 再連 |
| 4404 | `live_id` 不存在、過期或那一場已結束 | 不要 |
| 4408 | 超過 `GC_WS_IDLE_SEC` 沒收到手機的任何訊息（影格、控制訊息都算） | 同 1009 |
| 4409 | 同一個 `live_id` 被新連線接走（先送 `closed`（superseded）） | 不要 |

### 流程

**WebRTC（主）**

1. `POST /api/live/sessions`（body `{exercise, user_id}`）→ 201，拿到 `live_id`（`state` 是 waiting）。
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
- **驗證**：建立場次和拿 ICE 要示範碼；其他只認 `live_id`（128 位元隨機值，過了 `expires_at` 失效；瀏覽器的 WebSocket 帶不了標頭）。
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
