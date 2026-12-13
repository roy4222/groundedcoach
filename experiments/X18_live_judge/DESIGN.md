# X18 設計：每一下即時判斷（規則＋決策模型經 MCP）

> 數字都來自 [RESULT.md](RESULT.md)（`raw/20261213T222550/`）。這頁只是設計，正式程式另開票做。

## 結論

- 兩條路共用同一個後端核心：這一下的關鍵幀放在 `$GC_RUNS_DIR/keyframes/<session_id>/rep<k>_<role>.jpg` →
  經 MCP 呼叫新工具 `judge_ask_live_rep` → 經 MCP 呼叫新工具 `verifier_check_rep` → 回這一下每條規則一列。
- 圖片不進 MCP 參數：只傳 session_id 和關鍵幀代號，和現在的 `judge_ask_rep` 一樣。稽核檔每次呼叫照樣一列。
- 模型用 Jev 1.14、每下 3 張（bottom、mid、top）、備援 Clef-flash（鎖 Cloudflare）、不重試。
- 時間預算：模型 p50 0.28 s／p90 0.31 s，MCP 加 service 6–8 ms，verifier 約 3 ms。合計約 0.3 s，一下 2.4–2.7 s，下一下做完前就到。

## 1. 共用核心（後端）

### 1.1 新 MCP 工具 `judge_ask_live_rep`（judge namespace，唯讀）

為什麼要新的：`judge_ask_rep` 先讀 `runs/sessions/<id>.json`。即時模式下，一組結束前這個檔還不存在（`LiveSet.save` 才寫）。

| 參數 | 型別 | 說明 |
|---|---|---|
| `session_id` | string | 這一組的 session_id。/stream：`LiveSet.session_id`；即時頁：後端發的 `web-<set_key>` |
| `exercise` | string | 動作 id |
| `rep` | integer ≥ 1 | 這一組第幾下 |
| `view` | string \| null | `front`／`side`／`34`；null 或 `unknown`＝不濾題（同 `service._rep_view`） |
| `keyframe_ids` | string[]，1–3 個 | `rep<k>_<role>`，k 要等於 `rep` |
| `question_ids` | string[]，選填 | 不給＝題庫全部 |

回傳：`judge_result[]`，格式和 `judge_ask_rep` 一樣。

做法：

- 把 `judge/service.py` 的 `ask_rep` 拆成兩段：找關鍵幀、問模型。
- 新的 `ask_live_rep` 用 `vision.keyframes.resolve_keyframe(runs_dir, session_id, kid)` 找圖。它已經擋掉 symlink 和跳出資料夾的路徑。
- 之後走同一段 `ask_frames`：同樣的題目篩選、門檻、`judge_calls.jsonl`。
- 模型設定讀 `GC_LIVE_JUDGE_*`（見 1.3），不讀 `GC_JUDGE_OPENROUTER_*`。一組結束後的報告（40_judge）和即時可以用不同家。

### 1.2 新 MCP 工具 `verifier_check_rep`（verifier namespace，唯讀）

| 參數 | 型別 | 說明 |
|---|---|---|
| `exercise` | string | 動作 id |
| `rep_row` | object（≤ 8 KB） | C1 的一下數據列：`rep`、`view`、`rule_checks`、`flags` 和特徵值；不含影像（`assert_no_image`） |
| `judge_results` | judge_result[] | 這一下的模型結果；空的＝只靠規則 |
| `pose_backend` | string \| null | 換門檻用（`rules_for_backend`），同 `session.model.pose` |

回傳：報告 `reps[]` 的一項 `{rep, status, n_issues, checks: CheckRow[]}`（contracts/src/report.ts）。

做法：把 `rep_row` 包成只有一下的 session，呼叫 `verifier.rep_checks.build_rep_checks`。裡面就是 C8 的 `cross_check`，和報告同一條規則。

量到的時間：程序內 p50 0.22 ms；經 MCP 的 `verifier_check_claim` p50 2.37 ms、p90 3.95 ms。

### 1.3 即時用的設定（新 `env.d/<票號>.env`）

| 變數 | 預設 | 說明 |
|---|---|---|
| `GC_LIVE_JUDGE` | `off` | `on` 才每一下問模型；off 時兩條路都只有規則 |
| `GC_LIVE_JUDGE_MODEL` | `jev` | 3 張 p50 0.28 s、p90 0.31 s，和規則一致 90% |
| `GC_LIVE_JUDGE_FALLBACK` | `clef` | 主用逾時、429、5xx、404 才換；`none`＝不備援 |
| `GC_LIVE_JUDGE_FRAMES` | `3` | `1`＝只送 bottom（一致只剩 50–65%，不建議） |
| `GC_LIVE_JUDGE_TIMEOUT_S` | `3` | 整次（含備援）。每次請求約 1.35 秒，Jev 最慢 0.36 s，不會誤殺 |
| `GC_LIVE_JUDGE_MAX_REPS` | `30` | 一組最多問幾下（同 `GC_JUDGE_MAX_REPS`），擋費用失控 |
| `GC_LIVE_JUDGE_MAX_INFLIGHT` | `2` | 一場（一支手機）同時在問的下數；滿了這一下只給規則 |
| `GC_LIVE_JUDGE_CONCURRENCY` | `4` | 整個程序同時在問的下數 |
| `GC_RATE_LIVE_REPS_PER_MIN` | `40` | 即時頁端點，每個示範碼每分鐘（一下至少約 1.5 秒） |
| `GC_LIVE_REP_MAX_BYTES` | `1000000` | 即時頁端點的請求本體上限 |
| `GC_LIVE_JUDGE_KEEP_HOURS` | `24` | 即時頁上傳的關鍵幀（`web-*`）保留多久 |

重試固定 0：結果晚到就沒用。逾時直接換備援，比重打同一家快。

### 1.4 一組結束後不要再付一次

- /stream：一組結束後，固定流程的 40_judge 用同一個 session_id、同一批關鍵幀檔再問一次。
  - 快取是 `on`（預設）而且模型相同時，請求指紋相同，40_judge 讀快取，不花錢。指紋＝模型、題目、文字、圖片 sha256。
  - 現在 40_judge 預設是 gemini，和即時的 jev 不同家，指紋對不上。
  - 建議：即時的結果寫進 `runs/live_judge/<session_id>.jsonl`。40_judge 看到某一下已經有結果就直接用，不再問。
- 即時頁：一組結束時上傳整段影片，後端重新分析，關鍵幀不同，40_judge 會再付一次（10 下約 0.0016 美元）。先接受，要省再說。

## 2. /stream（後端引擎，`stream/engine/`）

每一下：

1. `_LiveRun._loop` 在工作執行緒裡跑 `cur.push(frame)`。完成一下的那一幀，`FrameProcessor` 會呼叫 `KeyframeObserver.on_rep`。
   它從自己的環形緩衝（`_SpanBuffer`＋TOP 預錄）挑出 bottom、mid、top，壓成 JPEG（長邊 768，≤ 200 KB），寫進 `keyframes/<session_id>/`。
   所以 `_on_rep` 執行時圖已經在檔案裡，不用再從緩衝拿。
2. `_on_rep(row, t_recv, t_done)` 照舊先送 `rep_counted` 和提示，再呼叫 `self.judge.submit(cur, row, t_recv, t_done)`。這一步不等結果，計次不受影響。
3. 新檔 `stream/engine/live_judge.py`，`class LiveRepJudge`：
   - 一場開一個 `fastmcp.Client(agents.runner.main_server())`，整場共用（`main()` 開、`finally` 關）。主 server 整個程序共用一個，不每組 `build_main()`。
   - `submit`：這一組已經問滿 `MAX_REPS`，或在問的已經有 `MAX_INFLIGHT` 個，就不問模型，只跑 verifier。`model.reason` 填 `skipped_cap`／`skipped_busy`。否則開一個 task。
   - task 依序做三件事：
     1. 關鍵幀代號＝`rep<k>_<role>`，只留 `resolve_keyframe` 找得到的。
     2. `call_tool("judge_ask_live_rep", …, meta={"job_id": cur.session_id}, timeout=GC_LIVE_JUDGE_TIMEOUT_S+0.5)`。
     3. `call_tool("verifier_check_rep", {"rep_row": row.to_dict(), …})`，然後送 `rep_judged`。
   - 一組結束（`_end_set`）不等這些 task。最後一下的 `rep_judged` 可以晚於 `set_end`，事件帶 set 和 count，前端照 set 對。
   - 引擎被取消時，在 `CANCEL_FINISH_SEC` 內取消還沒做完的 task。
   - 這一組被丟掉（`discard` 清關鍵幀）時，進行中的呼叫拿不到圖，降級成 `frame_not_found`，不丟錯。
4. 新事件 `rep_judged`（C1f，`contracts/src/live.ts` 的 `LiveEvent` 加一種）：

   ```ts
   const RepJudged = z.strictObject({
     ...base("rep_judged"),
     set: RepNo,
     count: RepNo, // 同 rep_counted 的 count
     status: z.enum(["ok", "fix", "undecidable"]),
     checks: z.array(CheckRow), // report.ts 的 CheckRow：這一下每條規則一列（rule、model、cross_check、outcome）
     model: z.strictObject({
       model: z.string().nullable(), // 實際回答的模型
       judgeable: z.boolean(),
       reason: z.string().nullable(), // timeout、provider_error、not_visible、skipped_busy…
       latency_ms: z.number().nullable(),
     }),
     timing: Timing.nullable(), // t_recv＝這一下最後一幀，t_pose_done＝偵測到這一下，t_emit＝送出
   });
   ```

5. 手機端（`src/web/src/features/stream/`）：收到 `rep_judged` 就在那一下的列上標結果。

## 3. 即時頁（瀏覽器跑骨架，`src/web/src/features/live/`）

### 3.1 瀏覽器

1. 影格緩衝（新 `src/web/src/lib/live/frameRing.ts`）：
   - 留最近 6 秒、每秒最多 10 張。
   - 每張畫到 OffscreenCanvas，長邊縮到 768，`convertToBlob({type: "image/jpeg", quality: 0.8})`。
   - 每張約 16–19 KB（和後端關鍵幀同尺寸），最多 60 張，約 1.2 MB。
2. `analyze()` 多結算出一下（`Rep {start, top, end}`）時，照後端的角色挑最近的三張：

   | 角色 | 時間 | 對應後端（`vision/keyframes.py`） |
   |---|---|---|
   | `bottom` | `rep.top`（到位，主角度的極值） | 計次值到極值那一幀 |
   | `mid` | 出力段中點：`eccFirst` 是 false（彎舉、肩推、側平舉、划船）取 `(start+top)/2`；true（深蹲）取 `(top+end)/2` | 出力段的中點 |
   | `top` | `rep.end` | 計次器判定完成那一幀 |

3. 只有使用者同意送雲端（和 AI 教練上傳同一個同意）時才送。沒同意，這一下只顯示瀏覽器自己的規則結果。
4. 新 hook `useRepJudge.ts`：一次最多 2 個請求在路上，多的直接略過（結果晚到沒有意義），面板標「這一下沒問模型」。

### 3.2 端點 `POST /api/live/reps`（新檔 `src/groundedcoach/api/routes/live_reps.py`）

請求：`multipart/form-data`。用 multipart 不用 JSON＋base64：小 33%，影像也不會進任何 JSON 或紀錄。

| part | 型別 | 說明 |
|---|---|---|
| `meta` | application/json，≤ 8 KB | 見下 |
| `bottom`、`mid`、`top` | image/jpeg | 至少要有 `bottom`；part 名只收這三個 |

```json
{
  "set_key": "1b4e28ba-2fa1-11d2-883f-0016d3cca427",
  "exercise": "bicep_curl",
  "rep": 3,
  "view": null,
  "rules": [
    {"rule_id": "upper_arm_swing", "value": 10.6, "flagged": false},
    {"rule_id": "trunk_swing", "value": 2.9, "flagged": false},
    {"rule_id": "eccentric_fast", "value": 0.7, "flagged": true}
  ]
}
```

- `set_key`：瀏覽器每組產生一個 UUID v4。後端的 session_id＝`web-<set_key>`。
- `rules`：瀏覽器規則引擎這一下的結果，換成後端的規則 id。`exercises.ts` 每項檢查加一個 `ruleId`：
  - `upper_arm_still` → `upper_arm_swing`
  - `body_still` → `trunk_swing`
  - `slow_lower` → `eccentric_fast`
  - `reach_top`、`reach_bottom` 沒有對應的後端規則，不送。
- `view`：瀏覽器現在不算角度，先送 null。後端就不濾題，正面才適用的題目也會問。

回應 200：

```json
{
  "set_key": "1b4e28ba-2fa1-11d2-883f-0016d3cca427",
  "rep": 3,
  "status": "ok",
  "checks": ["CheckRow…"],
  "model": {"model": "typesafe/jev-1.14-20261014", "judgeable": true, "reason": null, "latency_ms": 281},
  "timing": {"model_ms": 281, "verifier_ms": 3, "total_ms": 302},
  "rule_source": "browser"
}
```

模型失敗也回 200：`model.judgeable` 是 false，`reason` 寫原因（同 judge service 的降級），`checks` 只靠規則。

守門、限流、大小（照 D7a1 的寫法，在端點函式上標屬性）：

| 項目 | 怎麼擋 | 回什麼 |
|---|---|---|
| 示範碼 | `live_reps.gc_auth = "code"`（同上傳） | 401／403（守門既有） |
| 開關 | `GC_LIVE_JUDGE` 不是 on | 404 `not_found` |
| 本體大小 | 端點自己邊讀邊數，上限 `GC_LIVE_REP_MAX_BYTES`（1 MB）。全域的 `BodyLimit` 是 95 MB 的影片上限，不夠嚴 | 413 `too_large` |
| 格式 | 不是 multipart；part 名不對；超過 3 張 | 400 `bad_request`／415 `unsupported_media_type` |
| 圖 | 看檔頭只收 JPEG、PNG；每張 ≤ 300 KB（Clef 上限）；每邊 256–1568 px（Jev）。用 `judge.imageprep.prepare_image` 驗 | 422 `bad_image` |
| meta | `set_key` 要是 UUID；`rep` 1–999；`exercise` 在 `list_exercises`；`rule_id` 在規則檔 | 400 `bad_request` |
| 每分鐘 | 每個示範碼 `GC_RATE_LIVE_REPS_PER_MIN`（40） | 429 `rate_limited`＋`Retry-After` |
| 每組 | 同一個 `set_key` 最多 `GC_LIVE_JUDGE_MAX_REPS`（30）下 | 429 `set_cap` |
| 同時 | 程序內 `asyncio.Semaphore(GC_LIVE_JUDGE_CONCURRENCY)`，拿不到不排隊 | 503 `busy` |

後端處理：

1. 圖寫到 `keyframes/web-<set_key>/rep<k>_<role>.jpg`，先寫 tmp 再 `os.replace`（同 `KeyframeObserver._save`）。
2. 用 meta 的 `rules` 組 `rep_row`：`rule_checks` 照 `counting/rule_checks` 的格式，`flags`＝有旗標的規則。
3. 經 `Client(main_server())` 依序呼叫 `judge_ask_live_rep`、`verifier_check_rep`，`meta={"job_id": "web-<set_key>"}`。整段時限 `GC_LIVE_JUDGE_TIMEOUT_S`＋1 秒。
4. 保存：`web-*` 沒有 session 檔，D7a3 的清理看不到。`ingest/retention.py` 加一條：超過 `GC_LIVE_JUDGE_KEEP_HOURS` 就清。

已知差異：即時頁每一下用的是瀏覽器的規則，報告用後端的規則，兩邊可能不一樣。
例：後端的 `trunk_swing` 在 `shoulder_shift_norm > 0.1` 時也會觸發；瀏覽器的 `body_still` 只看軀幹角度。RESULT 裡模型和規則不一致的就是這種情況。
要完全一致，得讓瀏覽器送這一下的骨架點（約 75 幀 × 33 點，約 30 KB），後端用同一套規則重算。但後端現在沒有「只餵骨架點」的入口，要另外做。

## 4. `mcp_audit.jsonl` 看得到即時的呼叫嗎

看得到。兩條路都經 `Client(main_server())`，主 server 上裝了稽核 middleware。每次呼叫寫一列：

- name：`judge_ask_live_rep`／`verifier_check_rep`
- args：session_id、rep、關鍵幀代號；沒有影像
- ms、namespace
- job_id＝`meta` 帶的 session_id

證據：這次實驗 80 次經 MCP 的呼叫，稽核檔剛好 80 列 `judge_ask_rep`，都帶 job_id。

要注意三件事：

- 模型失敗時工具會降級成「判不了」，不會丟錯，所以稽核的 `ok` 還是 true。
  - 這次 4 次 GPT 回 400 都是這樣。
  - 模型有沒有失敗要看 `judge_calls.jsonl` 的 `outcome`、`error_type`。
- `GET /api/jobs/{job_id}/mcp` 只認 JobStore 裡的工作，用 session_id 當 job_id 的即時呼叫查不到。
  - 報告頁要顯示的話，加 `GET /api/sessions/{session_id}/mcp`。
  - 實作同一個 `job_usage(path, session_id)`。
- 現在的 `mcp_set_context` 每組自己 `build_main()` 一次。改用 `agents.runner.main_server()`，整個程序共用一個主 server 和一份稽核。

## 5. 每一下的時間預算

| 段 | p50 | p90 | 來源 |
|---|---|---|---|
| 關鍵幀 | /stream：0（`push` 裡已寫好）；即時頁：上傳 3 × 約 18 KB | TBD（手機到後端沒量） | — |
| MCP＋service 開銷 | 6–8 ms | ≤ 11 ms | RESULT「How much MCP adds」 |
| 模型（Jev，3 張） | 0.28 s | 0.31 s | RESULT Q1 |
| 備援（Clef，3 張，只在主用失敗時） | 0.42–0.49 s | 0.67–0.69 s | RESULT Q1 |
| verifier | 約 3 ms（經 MCP） | 約 4 ms | RESULT「Verifier per rep」 |
| 合計（不含手機到後端） | 約 0.29 s | 約 0.33 s | 一下 2.4–2.7 s |

## 6. 要改的檔案

| 檔案 | 改什麼 |
|---|---|
| `src/groundedcoach/judge/service.py` | `ask_rep` 拆出共用的 `ask_frames`；加 `ask_live_rep`（用 `resolve_keyframe` 找圖） |
| `src/groundedcoach/judge/providers/openrouter.py` | 加 `load_live_openrouter_settings()` 讀 `GC_LIVE_JUDGE_*`；（選配）整個程序共用一個 `httpx.AsyncClient`，每次省約 12 ms 連線 |
| `src/groundedcoach/mcp/servers/judge.py` | 新工具 `ask_live_rep`（掛載後 `judge_ask_live_rep`，唯讀） |
| `src/groundedcoach/mcp/servers/verifier.py` | 新工具 `check_rep`（掛載後 `verifier_check_rep`，唯讀） |
| `src/groundedcoach/verifier/rep_checks.py` | 加 `build_one_rep(rep_row, rules, judge_results, pose_backend)` |
| `contracts/mcp/judge.json`、`contracts/mcp/verifier.json` | 命名表加兩個工具（`scripts/mcp_names_check.py` 會對） |
| `src/groundedcoach/stream/engine/live_judge.py`（新） | `LiveRepJudge`：MCP client、上限、task、送 `rep_judged` |
| `src/groundedcoach/stream/engine/__init__.py` | `_on_rep` 呼叫 `judge.submit`；`main()` 開關 client；取消時收 task；`mcp_set_context` 改用共用主 server |
| `src/groundedcoach/stream/engine/settings.py` | 讀 `GC_LIVE_JUDGE_*` |
| `contracts/src/live.ts`、`contracts/fixtures/live_event/` | 新事件 `rep_judged` 和範例 |
| `src/groundedcoach/api/routes/live_reps.py`（新） | `POST /api/live/reps`：驗證、寫圖、經 MCP 呼叫、回結果 |
| `src/groundedcoach/api/guard_settings.py` | `GC_RATE_LIVE_REPS_PER_MIN` |
| `contracts/src/live.ts`（或新 `live_rep.ts`）、`contracts/api.md` | 端點的請求與回應格式 |
| `src/groundedcoach/ingest/retention.py` | 清 `keyframes/web-*` |
| `src/groundedcoach/agents/stations/40_judge.py` | 有 `runs/live_judge/<session_id>.jsonl` 的下就不再問 |
| `src/groundedcoach/api/routes/mcp_usage.py` | （選配）`GET /api/sessions/{session_id}/mcp` |
| `src/web/src/lib/live/frameRing.ts`（新）、`src/web/src/lib/live/exercises.ts` | 影格緩衝；每項檢查加 `ruleId` |
| `src/web/src/features/live/useRepJudge.ts`（新）、`session.ts`、`LivePanel.tsx`、`LivePage.tsx` | 每結算一下送出、顯示結果 |
| `src/web/src/features/stream/` | 顯示 `rep_judged` |
| `env.d/<票號>.env` | 1.3 的變數 |
| `tests/judge/`、`tests/mcp/`、`tests/stream_engine/`、`tests/api/`、`tests/ingest_retention/`、web 測試 | 每個新入口的測試（假模型，不連網） |

## 7. 還沒定

| 問題 | 建議 |
|---|---|
| 即時頁每一下用瀏覽器的規則還是後端的規則 | 先用瀏覽器的（已經即時），回應標 `rule_source: "browser"`；報告照舊用後端的 |
| 40_judge 要不要改讀即時結果（不重付） | 要：/stream 先做；即時頁的整段上傳先照舊再付一次 |
| `trunk_swing` 的 `shoulder_shift_norm > 0.1` 在軀幹 3° 時觸發，三家模型都說沒有 | 請 PM 看第 4、9 下，決定規則要不要調 |
| judge 的文字說關鍵幀「照時間順序」，但彎舉的 mid 比 bottom 早 | 另開小票：依時間排序關鍵幀，或改文字。改了請求指紋會變，舊快取不再命中 |
