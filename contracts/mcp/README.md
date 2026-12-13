# MCP 命名表（C1g）

每個 namespace 掛載到主 MCP server 之後，tool、resource、prompt 叫什麼名字，以這個資料夾為正本。海報、前端、後端都照這裡寫。各 server 的票只實作，不改這裡；要改請開「合約變更」。

## 指令

```bash
node contracts/mcp/check.mjs                         # 檢查全部命名檔＋README 命名表沒漂移；結束碼 0＝全過
node contracts/mcp/check.mjs contracts/mcp/invalid/  # 壞檔示範；結束碼一定非 0
node contracts/mcp/check.mjs --markdown              # 重產下面的命名表，貼回標記之間
node contracts/mcp/check.mjs --strict                # 範例檔或 returns 的 schema 不存在也算錯（C1、C1c 都合併後改用這個）
```

零相依，Node 22 以上。結束碼：0 全過；1 有檔被擋；2 用法錯誤。

## 命名規則（fastmcp 4.0.3 原始碼）

主 server 用 `main.mount(server, namespace=NAMESPACE)` 掛子 server（D1a）。名字照下面的規則變，行號是鎖版 `fastmcp==4.0.3`（`mcp==2.2.0`）在 `.venv/lib/python3.13/site-packages/fastmcp/` 底下的位置：

| 種類 | 本地名 → 掛載後 | 原始碼 |
| --- | --- | --- |
| tool | `<名>` → `<namespace>_<名>` | `server/transforms/namespace.py:31,60-62,97-101` |
| prompt | `<名>` → `<namespace>_<名>` | `server/transforms/namespace.py:32,60-62,177-181` |
| resource | `scheme://路徑` → `scheme://<namespace>/路徑` | `server/transforms/namespace.py:25,33,74-80,119-124` |
| resource 模板 | 同 resource | `server/transforms/namespace.py:34,146-153` |
| 掛載入口 | `mount()` 把 namespace 交給 `add_provider` | `server/server.py:2308-2376` |

- 本地名不要再帶 namespace：`coach` 的 prompt 本地名是 `report`，不是 `coach_report`（不然掛載後變 `coach_coach_report`）。
- URI 一定要有 `://`：沒有的話 `_transform_uri` 原樣回傳（`namespace.py:80`），掛載後不會加 namespace，會和別的 server 撞名。
- mount 底下不用 `{?query}` 模板（4.0.3 已知問題）。
- 這些是讀原始碼得到的規則，還沒實跑；所以每筆 `verified` 都是 `false`（見下面「回填 verified」）。

## 檔案格式

一個 namespace 一個檔：`contracts/mcp/<namespace>.json`，檔名等於 `namespace`（小寫英數與底線）。頂層：`namespace`、`description`、`tools[]`、`resources[]`、`prompts[]`。

| 欄位 | tool | resource | prompt | 說明 |
| --- | --- | --- | --- | --- |
| `local_name` | 必填 | — | 必填 | 子 server 裡註冊的名字 |
| `mounted_name` | 必填 | — | 必填 | 掛載後的名字，必須等於 `<namespace>_<local_name>` |
| `local_uri`、`mounted_uri` | — | 必填 | — | 掛載前、後的 URI，`mounted_uri` 必須等於規則算出來的 |
| `template` | — | 必填 | — | URI 有 `{參數}` 就是 true |
| `params[]` | 必填 | — | 必填 | 每個參數 `name`、`type`、`required`、`description`；選填 `items`、`default`、`pattern`。prompt 的參數只能是 string（MCP 規定） |
| `returns` | 必填 | 必填 | — | 合約 schema 名（C1、C1c 的 `--schema` 名；陣列加 `[]`）。還沒有 schema 填 null |
| `read_only` | 必填 | — | — | 只讀 true、會寫檔 false。D1a 的守門照它標 `readOnlyHint` |
| `example` | 必填 | 必填 | — | 指到 `contracts/fixtures/` 的範例：`<概念>/` 資料夾（取檔名排序第一份）或 `<概念>/<檔>.json`，兩種都可加 JSON 指標（例 `#/reps`、`#/track`）。`returns` 是 null 時填 null |
| `owner_ticket` | 必填 | 必填 | 必填 | 實作的票（例 `ROY-606`）；還沒開票寫草稿代號（例 `D6b4`） |
| `verified` | 必填 | 必填 | 必填 | 名字有沒有實跑確認過。true 時要附 `verified_evidence`（連結） |
| `deferred` | 必填 | 必填 | 必填 | 延後項目（支線 B、選配）。不進 D1c 的名字比對、不起假站、不算進 D1g `--require-real`；格式照樣檢查 |
| `audit` | 選填 | — | — | `redact_args`：稽核只記參數鍵名（個資） |

## check 擋什麼

- 名字沒帶 namespace、`mounted_name` 不等於規則算出來的、本地名重複帶 namespace。
- 寫入工具（`read_only: false`）沒有必填的 `user_id` 或 `session_id` 參數。新版 MCP 無狀態，寫入要指明寫給誰。
- resource 沒有 `://`、用了 `{?query}`、`mounted_uri` 不等於規則算出來的、`template` 標錯。
- tool 沒標 `read_only`。
- 少欄位、多欄位、型別不對；`user_id` 參數沒寫 C1c 的格式 `^[a-z0-9_-]{3,64}$`；`pattern` 寫在非 string 參數上；`default` 型別不合。
- `verified: true` 沒附連結；跨檔撞名（模板只看結構，`{id}` 和 `{user_id}` 算同一個）；檔名和 namespace 不一致。
- `example` 不在 `contracts/fixtures/` 底下；檔案存在時，JSON 壞掉或指標找不到值也擋。檔案還不存在只出 WARN（`--strict` 才擋）。
- `contracts/schema/` 存在時（C1 合併後），`returns` 要對得到匯出檔名、`title` 或 `$defs` 名（轉成蛇形）；對不到出 WARN（`--strict` 才擋），因為 schema 由 C1、C1c 分幾個 PR 陸續匯出。資料夾還不存在時印 SKIP。
- README 的命名表和 JSON 不一致。

`invalid/` 裡四份壞檔各示範一種錯（看檔內 `$comment`）：`judge.json` 名字沒帶 namespace、`profile.json` 寫入工具沒有 `user_id`／`session_id`、`standards.json` resource 沒有 `://`、`session.json` tool 沒標 `read_only`。

## 回填 verified

這張票不另跑探針。D1a（ROY-663）步驟 1 在鎖版環境實跑最小掛載範例（tool、resource、resource 模板、prompt 各一），把輸出貼在它的 PR。之後開一次合約變更：四種名字規則對上的，把對應項目改 `verified: true` 並在 `verified_evidence` 放那份輸出的連結；對不上的，照實跑的名字改 `mounted_name`／`mounted_uri`。

## 決定與待確認

- `vision_analyze_set` 標寫入：它用 D2a2 的寫檔函式存 session、關鍵幀，所以帶必填 `user_id`。session 不經 MCP 存，沒有 `save_session`。
- 逐幀序列只走 HTTP `GET /api/sessions/{session_id}/series`，不做 MCP tool。
- standards 的 URI 一律 `gc://standards/<rules|questions|sources>/{exercise}`，不用 `rules://standards/{exercise}`。網址寫法等 Boss 拍板；改的話開合約變更。
- `verifier_check_claim` 的前四個參數沿用期中（`mcp_server/server.py:70`），另加選填 `rule_id`、`joint`、`required_view`（PM 12/11）；回傳還沒有合約 schema（`returns: null`），由 D6b4 補。`verifier_rewrite` 加選填 `allowed_facts`（PM 12/11）。
- `verifier_check_claim` 再加選填 `section`、`check_ids`、`judge_results`（ROY-788）：上傳分析的 60 Verifier 逐句經這個工具查核，裁定和程序內直接呼叫 `rules_verifier.check_claim` 的一樣；三個都不給時和之前一樣。工具標 `audit: redact_args`：每一句都帶整組模型結果（10 下約 24 KB），稽核只記參數鍵名。
- `vision_analyze_set` 加選填 `session_id`（PM 12/11）：上傳工作帶 API 給的代號，vision 照它存檔，網頁查 `GET /api/sessions/{session_id}` 才找得到。格式 `^[A-Za-z0-9_-]+$`（拿來當檔名）。`gc://standards/sources/{exercise}` 的格式由 ROY-605 定。
- `rep_row`、`keyframe`、`track` 預期是 C1 匯出檔裡的 `$defs`（RepRow、Keyframe、Track）。C1 合併後 check 會自動比對；名字不同就開合約變更改這裡。

## 命名表

下面由 `node contracts/mcp/check.mjs --markdown` 產生，不要手改。

<!-- names:begin -->
| namespace | 種類 | 掛載後名稱 | 本地名 | 唯讀 | 回傳 | 負責票 | 狀態 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| coach | prompt | `coach_report` | `report` | — | — | ROY-654 | 未實跑 |
| coach | prompt | `coach_next_tip` | `next_tip` | — | — | ROY-654 | 未實跑 |
| judge | tool | `judge_ask_rep` | `ask_rep` | 是 | `judge_result[]` | ROY-606 | 未實跑 |
| judge | tool | `judge_ask_live_rep` | `ask_live_rep` | 是 | `judge_result[]` | ROY-781 | 未實跑 |
| judge | tool | `judge_classify_rep` | `classify_rep` | 是 | `judge_result[]` | X14 | 未實跑、延後 |
| profile | tool | `profile_get` | `get` | 是 | `user_profile` | ROY-675 | 未實跑 |
| profile | tool | `profile_save` | `save` | 否 | `user_profile` | ROY-675 | 未實跑 |
| profile | tool | `profile_get_policy` | `get_policy` | 是 | `policy` | ROY-647 | 未實跑 |
| profile | resource 模板 | `user://profile/{user_id}` | `user://{user_id}` | 是 | `user_profile` | ROY-675 | 未實跑 |
| session | tool | `session_get_session` | `get_session` | 是 | `session` | ROY-675 | 未實跑 |
| session | tool | `session_get_rep_table` | `get_rep_table` | 是 | `rep_row[]` | ROY-675 | 未實跑 |
| session | tool | `session_list` | `list` | 是 | `history` | ROY-675 | 未實跑 |
| session | tool | `session_get_report` | `get_report` | 是 | `report` | ROY-675 | 未實跑 |
| session | tool | `session_save_report` | `save_report` | 否 | `report` | ROY-675 | 未實跑 |
| session | tool | `session_weekly_stats` | `weekly_stats` | 是 | `weekly_stats` | ROY-667 | 未實跑 |
| session | tool | `session_rest_advice` | `rest_advice` | 是 | `rest_advice` | ROY-647 | 未實跑 |
| standards | resource 模板 | `gc://standards/rules/{exercise}` | `gc://rules/{exercise}` | 是 | `standards` | ROY-605 | 未實跑 |
| standards | resource 模板 | `gc://standards/questions/{exercise}` | `gc://questions/{exercise}` | 是 | `questions` | ROY-605 | 未實跑 |
| standards | resource 模板 | `gc://standards/sources/{exercise}` | `gc://sources/{exercise}` | 是 | — | ROY-605 | 未實跑 |
| verifier | tool | `verifier_check_claim` | `check_claim` | 是 | — | D6b4 | 未實跑 |
| verifier | tool | `verifier_check_rep` | `check_rep` | 是 | — | ROY-781 | 未實跑 |
| verifier | prompt | `verifier_rewrite` | `rewrite` | — | — | ROY-673 | 未實跑 |
| vision | tool | `vision_analyze_set` | `analyze_set` | 否 | `session` | ROY-662 | 未實跑 |
| vision | tool | `vision_get_keyframes` | `get_keyframes` | 是 | `keyframe[]` | D2a3 | 未實跑 |
| vision | tool | `vision_dumbbell_track` | `dumbbell_track` | 是 | `track` | D10 | 未實跑、延後 |
<!-- names:end -->
