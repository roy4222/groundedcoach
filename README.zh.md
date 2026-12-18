# GroundedCoach

說話有根據的免費 AI 健身教練：瀏覽器即時畫骨架、數次數，一組做完交給 MCP 多代理寫建議，每一句都先查核過才給你看。

輔大資管「AI語言模型系統整合」（115-1）期末專案，Group_03。

**GitHub**：<https://github.com/roy4222/groundedcoach> · **Demo**：部署後補上 · **查核紀錄**：[VERIFICATION_LOG.md](VERIFICATION_LOG.md)（英文） · **授權**：MIT（[LICENSE](LICENSE)）

## 這是什麼

健身新手常遇到三個問題：

- 看不出自己的動作哪裡錯，姿勢不對容易受傷。
- 一般的 AI 教練會亂講：編造標準，或描述鏡頭根本看不到的部位。
- 真人教練貴，不是每個人都請得起。

GroundedCoach 的做法：

- **即時模式**（`/live`）：手機或筆電鏡頭拍你做動作，瀏覽器裡跑 MediaPipe 骨架、算角度、數次數、每下打分數；一組做完自動送給 AI 教練。
- **上傳模式**（`/upload`）：先選動作，選好一支一組的影片就開始分析；同一頁看進度，好了自動開報告。
- **每句建議都有根據**：規則來自 ACE、NASM、NSCA 等出處（[`docs/standards/`](docs/standards/)）。Coach 只能用查到的量測與規則寫句子；Verifier 逐句查核，查不過就改寫一次，再不過就換成「看不出來」的固定句。
- **5 個動作，各有 3D 示範**：啞鈴彎舉、肩推、側平舉、高腳杯深蹲、划船。
- 手機優先、中英雙語介面。

## 畫面

桌面 1440×900。即時頁和報告頁是 12/13 在 Mac mini 的 tailnet demo 用真後端、有頭 Chrome（Apple M4 GPU）拍的（右上角「真後端」）；動作庫和上傳頁用 mock 假資料，動作庫拍整頁，目錄照真後端的 5 個動作。重拍 mock 那兩張：`node docs/readme/shoot.mjs exercises upload`。

| 即時頁（範例片模式） | 動作庫 |
| --- | --- |
| ![即時頁：瀏覽器骨架、每下分數、手肘角度曲線](docs/readme/live.png) | ![動作庫：5 個動作各有 3D 小人](docs/readme/exercises.png) |
| 瀏覽器裡的骨架、每下小卡、手肘角度與曲線；查核前的分數標「即時估計（未查核）」。影片：David Kimmerle（CC BY） | 5 個動作各有 3D 小人、拍攝角度、常見錯誤，直接進即時或上傳；深蹲即將推出 |
| **上傳頁** | **報告頁** |
| ![上傳頁：選影片、同頁看進度](docs/readme/upload.png) | ![報告頁：轉播 HUD，AI 教練每句標查核](docs/readme/report.png) |
| 選好動作和影片就開始分析，進度在同一頁 | 轉播 HUD：檢查通過率、AI 教練每句標「已查核」或「查核攔下」（被攔下的劃掉）、小提醒、每一下的判定 |

## 架構

![GroundedCoach MCP & System 2 系統架構圖](docs/architecture.png)

高解析度架構圖，與 A3 海報（v2）相同。[向量 SVG](docs/architecture.svg)。

```mermaid
flowchart TB
  subgraph EDGE["Edge（裝置端）"]
    CAM["Laptop／phone camera<br/>瀏覽器 MediaPipe（WASM＋GPU）<br/>骨架、計次、即時提示"]
    PI["Raspberry Pi 5<br/>MediaPipe full"]
  end

  subgraph MAC["Mac mini server：MCP client＋MCP servers"]
    API["REST API（Starlette）"]
    subgraph AGENTS["MCP client／多代理"]
      ORCH["Orchestrator<br/>照站別順序呼叫 MCP"] --> JUDGE["Judge agent<br/>逐下判斷"]
      JUDGE --> COACH["Coach agent<br/>只用查到的事實寫建議"]
      COACH --> VER["Verifier agent<br/>逐句對規則查核"]
    end
    VER -->|查核過| KEEP["保留原句"]
    VER -->|查核不過| RW["改寫一次<br/>再不過換成「看不出來」固定句"]
    MCP["主 MCP server（FastMCP）<br/>7 個 namespace：vision、standards、judge、<br/>verifier、profile、session、coach"]
    AUDIT[("runs/mcp_audit.jsonl<br/>每次呼叫一列")]
  end

  OR["OpenRouter API<br/>Judge：google/gemini-decision-1<br/>Coach：qwen/qwen4-35b-a3b<br/>備援／System 1：deepseek/deepseek-v4.1-flash-1017"]

  CAM -->|一組的影片| API
  PI <-->|REST API| API
  API --> ORCH
  AGENTS <-->|MCP 呼叫| MCP
  MCP --> AUDIT
  JUDGE -->|關鍵幀| OR
  COACH -->|事實| OR
```

一組影片到報告的六步：

| 步驟 | 做什麼 |
| --- | --- |
| 1. 骨架與計次 | 算角度、節奏、速度，切出每一下（`vision`） |
| 2. 背景與標準 | 讀使用者背景與動作規則（`profile`、`standards`） |
| 3. Judge | 每一下的關鍵幀問決策模型（`judge`） |
| 4. Coach | 只用前面查到的事實寫建議（`coach` 的提示詞） |
| 5. Verifier | 每一句對規則查核（`verifier`） |
| 6. 改寫或保留 | 查核過就保留；不過改寫一次，再不過換成「看不出來」 |

流程的站在 [`src/groundedcoach/agents/stations/`](src/groundedcoach/agents/stations/)；模型預設值在 [`src/groundedcoach/llm/settings.py`](src/groundedcoach/llm/settings.py)（Coach、備援）與 [`src/groundedcoach/judge/providers/openrouter.py`](src/groundedcoach/judge/providers/openrouter.py)（Judge）。

## 7 個 MCP server

7 個子 server 用 namespace 掛在同一個主 MCP server 上。名字以 [`contracts/mcp/*.json`](contracts/mcp/) 為準（命名表見 [`contracts/mcp/README.md`](contracts/mcp/README.md)）。

- 每個工具都標了唯讀（read-only）或寫入（write）；沒標的話主 server 不啟動（[`src/groundedcoach/mcp/guards.py`](src/groundedcoach/mcp/guards.py)）。Coach 與 Verifier 只能呼叫唯讀工具。
- 每次 tool、resource、prompt 呼叫都寫一列到 `runs/mcp_audit.jsonl`（[`src/groundedcoach/mcp/middleware/audit.py`](src/groundedcoach/mcp/middleware/audit.py)）；影像參數不記內容。

| namespace | 一句話 | 工具、resource、prompt |
| --- | --- | --- |
| `vision` | 骨架、計次、切每一下、挑關鍵幀 | write：`vision_analyze_set`<br>read-only：`vision_get_keyframes`<br>read-only：`vision_dumbbell_track`（延後） |
| `standards` | 動作規則、題目、出處，全部唯讀、都要有出處 | 沒有工具<br>resource：`gc://standards/rules/{exercise}`<br>resource：`gc://standards/questions/{exercise}`<br>resource：`gc://standards/sources/{exercise}` |
| `judge` | 某一下的關鍵幀 → 決策模型各選項的機率 | read-only：`judge_ask_rep`<br>read-only：`judge_classify_rep`（延後） |
| `verifier` | 逐句查核教練的說法，不過就改寫一次 | read-only：`verifier_check_claim`<br>prompt：`verifier_rewrite` |
| `profile` | 使用者背景（程度、傷病、身高體重）與推出的 policy；背景不改規則門檻 | read-only：`profile_get`<br>write：`profile_save`<br>read-only：`profile_get_policy`<br>resource：`user://profile/{user_id}` |
| `session` | 分析結果、報告、訓練紀錄、每週統計、休息建議 | read-only：`session_get_session`<br>read-only：`session_get_rep_table`<br>read-only：`session_list`<br>read-only：`session_get_report`<br>write：`session_save_report`<br>read-only：`session_weekly_stats`<br>read-only：`session_rest_advice` |
| `coach` | 報告四段與下一組建議的提示詞；數字、規則代號、休息秒數由程式填，模型只寫句子 | 沒有工具<br>prompt：`coach_report`<br>prompt：`coach_next_tip` |

## KPI

| 指標 | 數字 | 出處 |
| --- | --- | --- |
| 建議根據率 | TBD | repo 裡沒有完整一組的量測紀錄。fixture 檢查見 [VERIFICATION_LOG.md](VERIFICATION_LOG.md)：`grounding 1/1 = 100.0%` 與 `grounding 0/1 = 0.0%`（`tests/verifier/test_grounding.py`）。真實一組的量測還沒有。 |
| Pi 5 骨架速度 | 21.1 fps | [`experiments/X4c_pi_pose/RESULT.md`](experiments/X4c_pi_pose/RESULT.md)：Step 1 速度表 `MediaPipe full`、2 核 21.09 fps；Conclusion 的 Live mode model |
| 計次平均誤差 | 1.00 下／組 | [`experiments/D2b2_pose_backend_compare/RESULT.md`](experiments/D2b2_pose_backend_compare/RESULT.md)：對答案的表 `mediapipe_full` MAE 1.00 |

建議根據率在完整一組的報告被量到之前維持 TBD。[VERIFICATION_LOG.md](VERIFICATION_LOG.md) 記的是 System 1 的失敗案例、查核裁定，和上面這個 fixture 指令的輸出，不是拿來填這一格的實測值。

怎麼量：

- **建議根據率**：報告 `to_fix`、`did_well` 兩段裡 form／tempo 的句子中，帶規則代號或模型機率、而且有證據的比例。算法：`uv run python -m groundedcoach.verifier.grounding <報告檔>`（[`src/groundedcoach/verifier/grounding.py`](src/groundedcoach/verifier/grounding.py)）。案例與 fixture 輸出寫在 [VERIFICATION_LOG.md](VERIFICATION_LOG.md)。
- **Pi 5 骨架速度**：Raspberry Pi 5、MediaPipe full、2 核、1080×1920 的片。只算推論（影格進、關鍵點出），不含解碼與計次。端到端的即時負載（目標 15 fps）也撐得住：14.92／15.0 fps（同一份 RESULT.md 的 Step 2）。
- **計次平均誤差**：9 支 CC BY 公開片（彎舉 5、深蹲 4），MediaPipe full 數到的次數和答案的平均絕對誤差，一支片算一組。答案是 AI 判讀的（ROY-712），不是人工標註。

## 快速開始

需要：Node 22.22 以上、Python 3.13、[uv](https://docs.astral.sh/uv/)。

```bash
git clone https://github.com/roy4222/groundedcoach.git
cd groundedcoach
```

**前端**（mock 模式：`/api/*` 由 dev server 裡的 Worker 回假資料，不用後端、不用金鑰）

```bash
npm --prefix src/web ci
npm --prefix src/web run dev      # 開 http://localhost:5173；換埠：npm --prefix src/web run dev -- --port 5174
```

**後端**（fixture 模式：回合約裡的範例報告，不用模型、不用金鑰）

```bash
uv sync --frozen
GC_API_OPEN=1 GC_API_RUNNER=fixture uv run python -m groundedcoach.api   # 只綁 127.0.0.1，預設埠 8080；換埠加 GC_API_PORT=8081
curl -i http://127.0.0.1:8080/api/health                                # 另開一個終端機，回 200
```

- `GC_API_OPEN=1` 關掉示範碼與限流，只給本機開發用。
- 鏡頭、範例片模式要瀏覽器端的 MediaPipe 檔（不進 git）：`scripts/fetch_pose_models.sh lite full` 下載模型，再 `node src/web/scripts/pose-assets.ts` 放進 `src/web/public/pose/`。
- 跑整條流程（orchestrator）要 OpenRouter 金鑰與模型檔：照 [`.env.example`](.env.example) 設 `OPENROUTER_API_KEY`、`GC_MODEL_DIR` 等（說明見 [`src/groundedcoach/config.py`](src/groundedcoach/config.py)），再拿掉 `GC_API_RUNNER=fixture`。

## 部署

**前端**：部署到 Cloudflare Workers（靜態資產加 mock 用的 Worker）。由維護者在自己登入 Cloudflare 的機器上執行：

```bash
cd src/web
node scripts/pose-assets.ts --sample   # wasm＋lite＋full 模型＋Kimmerle 範例片（範例片從 GC_VIDEO_DIR 讀，不進 repo）
npm run build
npx wrangler deploy
```

- Cloudflare Workers 的靜態資源**單檔上限 25 MiB**（[Workers limits](https://developers.cloudflare.com/workers/platform/limits/#static-assets)）。wasm 14.1、full 9.0、lite 5.5 MiB 放得下；heavy 29.2 MiB 放不下，所以**部署版只放 lite＋full**。
- 即時頁的齒輪選單只列建置時 `src/web/public/pose/models/` 實際有的模型，部署版不會出現 heavy。
- `npm run deploy` 一次做完上面三步（`predeploy` 跑 `pose-assets.ts --sample`，找不到檔就中止）。

**後端**：Pi 上的安裝與日常操作見 [`deploy/pi/INSTALL.md`](deploy/pi/INSTALL.md)、[`deploy/pi/RUNBOOK.md`](deploy/pi/RUNBOOK.md)；對外入口（Cloudflare Tunnel，只放行 `/api/`）見 [`deploy/tunnel/README.md`](deploy/tunnel/README.md)。

## 開發

```bash
uv sync                      # Python 3.13（.python-version）；依賴見 pyproject.toml
scripts/verify               # ruff ＋ pytest；--quick 跳過需要真影片的測試
scripts/scan_public.sh       # 公開前掃描內網位址、帳號、金鑰、影片檔；--history 連 git 歷史一起掃
uv run python scripts/gen_env_example.py   # 從 env.d/*.env 重產 .env.example；--check 只比對
gh pr checks <PR 編號>       # 看 CI（.github/workflows/backend.yml，跑的就是 scripts/verify）
npm --prefix src/web test    # 前端 vitest；typecheck、lint、e2e 見 src/web/README.md
```

- 新的檢查放 `scripts/verify.d/`、環境變數放 `env.d/`、實驗結果放 `experiments/`：見 [`docs/dev/README.md`](docs/dev/README.md)。前端見 [`src/web/README.md`](src/web/README.md)。
- 資料與模型路徑用環境變數（或 `.env`）指定，不寫死：`GC_DATA_DIR`、`GC_VIDEO_DIR`、`GC_MODEL_DIR`、`GC_RUNS_DIR`、`OPENROUTER_API_KEY`…，完整清單見 `src/groundedcoach/config.py`。
- 動作標準（ACE／NASM／NSCA）：[`docs/standards/form_standards.md`](docs/standards/form_standards.md)；測試影片授權：[`docs/standards/SOURCES.md`](docs/standards/SOURCES.md)；動作規則檔：`src/groundedcoach/exercises/<動作>/rules.json`。

### 查核（Verifier，ROY-673）

- 流程第 60 站 `agents/stations/60_verify.py`：Coach 草稿的每一句都用規則查（`verifier/checks/`）；不過、而且錯在文字本身（次數、講到看不到的項目、稱讚）就請語言模型改寫一次（提示詞經 MCP 取 `verifier_rewrite`；規則代號、證據這類程式填的欄位錯了，改文字救不了，直接換固定句），再查還不過、或改寫帶了事實裡沒有的數字，就換成固定句（`verifier/templates.py`）。
- 規則查過了，還要看句子引用的每條檢查（`check_ids`）在裁定表上能不能講（`can_say`）；有一條不能講就不算過，直接換固定句。這和合約 Report 的規則是同一條（ROY-759）。
- 固定句、改寫的句子照報告的 `lang`；中文報告的固定句用 `TOPIC_NAMES_ZH` 稱呼項目，改寫或 Coach 的句子帶英文字就不收。
- 改寫失敗的句子整句移到報告的 `removed`（原句不改），固定句放 `cannot_judge`；概況句也一樣，合約必填的概況段改指一句新 id（`<原 id>_undecidable`）的固定句。`summary`、`next_set_tip` 照合約跟著換成查核後的概況句、下一組句。不是 verified 的句子各寫一列 `runs/verification_log.csv`（19 欄，mode＝system2）。
- 建議根據率：`uv run python -m groundedcoach.verifier.grounding <報告檔>`。分母只算 `to_fix`、`did_well` 兩段裡 type 是 form 或 tempo 的句子（次數句、稱讚句、概況、下一組建議都不算；`removed`、`cannot_judge` 也不算）；分子是其中帶 `rule_id` 或模型機率（`basis.model`）、而且 `evidence` 不是空的句子。不是 100% 結束碼 1；出站時不是 100% 這個工作失敗。

## 團隊分工

| 組員 | 學號 | 負責模組 | 貢獻度 |
| --- | --- | --- | --- |
| 盧柏宇 (Po-Yu Lu) | 412401355 | 核心系統架構設計、MCP Server/Client 整合、Multi-Agent 協調、網頁介面與 Live Demo | 60% |
| 李政廣 (Cheng-Kuang Li) | 412401329 | 動作偵測實驗、動作標準規則整理與海報簡報 | 20% |
| 劉惟恩 (Wei-En Liu) | 412401496 | 系統驗證測試、動作標準文件整理與海報簡報 | 20% |

指導老師：王冠云。

## 授權

MIT，見 [LICENSE](LICENSE)。測試影片各有自己的授權，見 [`docs/standards/SOURCES.md`](docs/standards/SOURCES.md)；範例片與截圖裡的影片：David Kimmerle（CC BY）。
