# 動作標準：規則、題目、出處（D4）

每個動作一個資料夾：`src/groundedcoach/exercises/<exercise>/`。

| 檔案 | 必有 | 誰填內容 |
|---|---|---|
| `rules.json` | 是 | 期中已有；新動作由 D12a–d 填 |
| `questions.json` | 否（沒有＝題目清單是空的） | X5（彎舉）、D12a–d |
| `calibration.json` | 否（沒有＝照 `rules.json` 的門檻） | 校正的票（X2、ROY-714） |

這份文件定這三個檔的格式（`calibration.json` 一節是 ROY-714 補的）。其他票只填內容，不改格式。
檢查一律跑：

```bash
uv run pytest tests/standards -q
```

repo 裡每個動作資料夾都要過這個檢查（`tests/standards/test_loader.py` 的
`test_repo_exercise_files_pass_the_format_check`）。少一個欄位、出處不是網址、題目對到不存在的規則，
都會失敗，訊息會寫出是哪個檔、第幾條、哪個 id。

## 出處怎麼寫

每條規則、每一題都要有出處，由兩個欄位組成：

| 欄位 | 格式 | 例 |
|---|---|---|
| `source` | http(s) 網址 | `"https://arxiv.org/abs/2006.11718"` |
| `source_read_at` | 讀取日期 `YYYY-MM-DD` | `"2026-10-29"` |

`source` 沿用期中的網址字串，不改成物件：期中的計次程式還在讀它（只增不改）。
經 MCP 輸出時會合成一個物件：`"source": {"url": …, "read_at": …}`。

## `rules.json`

上層欄位沿用期中：`exercise`（要等於資料夾名稱）、`rules_version`、`counter`、`form_checks`、
`unobservable`。`counter` 的檢查在 `counting/rules.py`，這裡不管。

`form_checks` 的每一條：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | 字串，`^[a-z][a-z0-9_]*$` | 規則編號；同一個檔不能重複。MCP 輸出叫 `rule_id` |
| `feature` | 字串 | 量哪個特徵，例 `upper_arm_range_deg` |
| `op` | `>`、`<`、`>=`、`<=` | 跟 `value` 比 |
| `value` | 數字 | 門檻。這張票不改任何門檻（X2 校正） |
| `value_status` | `source`、`proposed`、`calibrated` | 門檻是出處給的、提案值、還是校正過 |
| `source`、`source_read_at` | 見上一節 | 必填；缺了就載入失敗 |
| `applicable_views` | `front`、`side`、`34` 的非空清單 | 哪些拍攝角度適用 |
| `required_view` | 同上 | 期中欄位，計次與 Verifier 在讀。必須和 `applicable_views` 一樣（順序不拘） |
| `required_joints` | 關節名的非空清單 | `nose`、`eye`、`ear`、`shoulder`、`elbow`、`wrist`、`hip`、`knee`、`ankle` |
| `message` | `{"zh": …, "en": …}` | 兩種語言都不能空 |

其他欄位（例 `trunk_swing` 的 `or`、`hip_rise_first` 的 `min_duration_sec`）可以有，
經 MCP 輸出時放在 `extra`。

## `questions.json`

```json
{
  "exercise": "bicep_curl",
  "questions_version": "0.1.0",
  "questions": [ … ]
}
```

每一題：

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | 字串，`^[a-z][a-z0-9_]*$` | 題號；同一個檔不能重複。MCP 輸出叫 `question_id` |
| `type` | `noul`、`choice`、`score` | OpenRouter Decisions API 的三種題型 |
| `instructions` | 非空字串 | 問什麼 |
| `criteria` | 依 `type`，見下表 | |
| `maps_to_rule` | 規則 id 或 `null` | 要對到同一個動作 `rules.json` 裡的 `id`；拍攝提醒這類不是規則的題目寫 `null` |
| `source`、`source_read_at` | 見「出處怎麼寫」 | 必填 |
| `applicable_views` | `front`、`side`、`34` 的非空清單 | 哪些拍攝角度問這題 |

`criteria` 的形狀（和 Decisions API 一致）：

| `type` | `criteria` | 例 |
|---|---|---|
| `noul`（是非） | `null`，或只有 `true`、`false` 兩個鍵的物件 | `{"true": "三個關節都看得到", "false": "有關節被擋住"}` |
| `choice`（單選） | 至少 2 個選項的物件；鍵是選項代號（`^[a-z][a-z0-9_]*$`），值是說明或 `null` | `{"none": null, "slight": null, "large": null, "cannot_tell": null}` |
| `score`（等級） | 至少 2 個非空字串的清單，由低到高 | `["沒控制", "部分控制", "完全控制"]` |

## `calibration.json`（校正紀錄，可沒有）

PM 12/11：**校正值只寫 `calibration.json`，`rules.json` 不動**（`value` 永遠是提案值，`value_status` 照舊）。

```json
{
  "exercise": "bicep_curl",
  "rules_version": "0.1.0",
  "rules": [
    {"rule_id": "upper_arm_swing", "proposed_value": 35, "calibrated": null},
    {
      "rule_id": "elbow_flare", "proposed_value": 0.35, "calibrated": null,
      "by_backend": {
        "mediapipe": {"value": 0.35, "value_status": "proposed", "evidence": null},
        "movenet":   {"value": 0.35, "value_status": "proposed", "evidence": null}
      }
    }
  ]
}
```

- `rules`：`rules.json` 的每條規則一筆，順序一樣；`proposed_value` 要等於 `rules.json` 的 `value`。
- `calibrated`：不分後端的校正值（X2 寫的），`null` 或 `{"value": 數字, …}`。目前只是紀錄，分析時不換門檻。
- `by_backend`（ROY-714，可沒有）：每個姿勢後端自己的門檻，**分析時會換**。
  - 鍵是後端名（`GC_POSE_BACKEND` 的值）或完整的 pose 名（例 `mediapipe_heavy`），要對得到 `vision.backends.pose_names()`，打錯字會報錯。用 session 的 `model.pose` 找：先找完全相同的鍵，再找「鍵_」開頭的（`mediapipe_full` → `mediapipe`）。找不到（例：假後端）就用 `rules.json`。
  - 每筆：`value`、`value_status`（`proposed` 或 `calibrated`）、`evidence`（`calibrated` 時必填：結果頁、commit、日期）。
  - `calibrated` 時還要有 `n`：對真值算命中的下數，至少 20。不到 20 門檻可以改，但維持 `proposed`（PM 12/11，ROY-714）。
  - 規則有 `or` 條件時，每筆也要有 `or`：`[{"feature": …, "value": …}]`，特徵和順序和 `rules.json` 一樣。
  - 同一條規則可以同時有 `calibrated` 和 `by_backend`（X2 只換 `calibrated`，其他鍵照留），分析時以 `by_backend` 為準；`rules.json` 的門檻是出處給的（`value_status: source`）就不能分後端。
  - 換門檻的地方：計次標旗標（`FrameProcessor`，上傳和即時共用）、上傳流程的查核（`agents/stations/60_verify.py`）、經 MCP 查一句話（`verifier_check_claim`，`mcp/servers/verifier.py`），三處用同一組。查核的兩處都呼叫 `rules_for_session`（依 `session.model.pose` 換）。
  - 還沒跟著換（已知缺口）：Coach 挑證據（`agents/claims.py`）和報告逐下清單的 `value_status`（`verifier/rep_checks.py`）都讀 `gc://standards/rules` 的 `rules.json` 原值。現在 `by_backend` 的值都等於 `rules.json`，所以沒有差別；改 `by_backend` 的值之前要先補上。
- 檢查在 `src/groundedcoach/counting/calibration.py`：版本、規則順序、提案值對不上，或格式不對，分析時就報錯（結束碼 2）。
  `uv run pytest tests/counting/test_calibration.py -q` 會檢查 repo 裡每個 `calibration.json`。

## 經 MCP 讀

`src/groundedcoach/mcp/servers/standards.py` 只有 Resource、沒有工具。
子 server 寫本地 URI，主 server 用 `namespace=standards` 掛上後變成右欄。正本是命名表 `contracts/mcp/standards.json`（C1g），`tests/standards/test_server.py` 會比對兩邊：

| 內容 | 本地 URI | 掛載後 URI |
|---|---|---|
| 規則 | `gc://rules/{exercise}` | `gc://standards/rules/{exercise}` |
| 題目 | `gc://questions/{exercise}` | `gc://standards/questions/{exercise}` |
| 出處總表 | `gc://sources/{exercise}` | `gc://standards/sources/{exercise}` |

三個都回 JSON（`application/json`）。每次讀都重新載入並檢查；不合格就回錯誤，訊息指出是哪一條。
動作資料夾跟著 `GC_EXERCISES_DIR`（預設 `src/groundedcoach/exercises/`）。

主 server（D1a）啟動時自動掛上，不用另外註冊。從 repo 根：

```bash
uv run python -m groundedcoach.mcp --list               # 列出掛載後的名稱，看得到上表三個模板
uv run python -m groundedcoach.mcp --transport stdio    # 給 MCP client（例 MCP Inspector）連
```

- 規則：`{exercise, rules_version, rules: [{rule_id, feature, op, value, value_status, source: {url, read_at}, applicable_views, required_joints, message, extra}], unobservable}`
- 題目：`{exercise, questions_version, questions: [{question_id, type, instructions, criteria, maps_to_rule, source: {url, read_at}, applicable_views}]}`；沒有 `questions.json` 時 `questions_version` 是 `null`、`questions` 是空清單。
- 出處總表：`{exercise, sources: [{url, read_at, rule_ids, question_ids}]}`，列出這個動作的規則與題目引用的每個出處。

## 出處總表

### 各動作的參考頁（給內容票引用）

2026-12-11 在桌機用 `curl` 逐一取回：都回 HTTP 200，頁面標題和下表相符。
這只確認連結活著、是那一頁；內容要不要引用、引用哪一段，由填內容的票判斷。

| 動作 | 來源 | 網址 | 讀取日期 |
|---|---|---|---|
| 啞鈴彎舉 | ACE：4 Upper-body Movements for Beginners | https://www.acefitness.org/resources/everyone/blog/5241/4-upper-body-movements-for-beginners/ | 2026-12-11 |
| 啞鈴彎舉 | NASM：Barbell Bicep Curl（槓鈴版） | https://www.nasm.org/resource-center/exercise-library/barbell-bicep-curl | 2026-12-11 |
| 高腳杯深蹲 | ACE：Goblet Squat | https://www.acefitness.org/resources/everyone/exercise-library/362/goblet-squat/ | 2026-12-11 |
| 高腳杯深蹲 | NASM：Goblet Squat | https://www.nasm.org/resource-center/exercise-library/goblet-squat | 2026-12-11 |
| 啞鈴肩推 | ACE：Seated Shoulder Press（坐姿） | https://www.acefitness.org/resources/everyone/exercise-library/186/seated-shoulder-press/ | 2026-12-11 |
| 啞鈴划船 | ACE：Bent-Over Row | https://www.acefitness.org/resources/everyone/exercise-library/12/bent-over-row/ | 2026-12-11 |
| 側平舉 | ACE：Lateral Raise | https://www.acefitness.org/resources/everyone/exercise-library/26/lateral-raise/ | 2026-12-11 |
| 徒手深蹲 | ACE：Bodyweight Squat | https://www.acefitness.org/resources/everyone/exercise-library/135/bodyweight-squat/ | 2026-12-14 |
| 徒手深蹲 | JOSPT 2018（Lopes et al.，2D 額狀面效度） | https://pubmed.ncbi.nlm.nih.gov/29895235/ | 2026-12-14 |
| 徒手深蹲 | Pūioio（計次門檻 130／150 度） | https://arxiv.org/abs/2308.02420 | 2026-12-14 |
| 扶牆挺身 | University of Illinois Extension：Wall Push-Ups | https://eat-move-save.extension.illinois.edu/move/exercise/wall-push-ups | 2026-12-14 |
| 扶牆挺身 | RJAH NHS Foundation Trust（OurSpace）：Wall Press | https://ourspace.rjah.nhs.uk/exercise/wall-press/ | 2026-12-14 |
| 扶牆挺身 | ColumbiaDoctors（WebMD Ignite）：Wall push-ups | https://www.columbiadoctors.org/health-library/multimedia/wall-push-ups/ | 2026-12-14 |
| 扶牆挺身 | ACE：Push-Ups（地上的伏地挺身，對照用） | https://www.acefitness.org/resources/everyone/exercise-library/41/push-up/ | 2026-12-14 |
| 扶牆挺身 | ACE：Bent-Knee Push-Up（對照用） | https://www.acefitness.org/resources/everyone/exercise-library/13/bent-knee-push-up/ | 2026-12-14 |
| 扶牆挺身 | Pūioio（計次門檻：伏地挺身 130／150 度） | https://arxiv.org/abs/2308.02420 | 2026-12-14 |
| 弓箭步 | ACE：Forward Lunge | https://www.acefitness.org/resources/everyone/exercise-library/94/forward-lunge/ | 2026-12-14 |
| 弓箭步 | ACE 部落格：5 Lunge Variations for Stronger Legs | https://www.acefitness.org/resources/everyone/blog/6971/5-lunge-variations-for-leaner-legs/ | 2026-12-14 |
| 弓箭步 | JOSPT 2008（Farrokhi et al.，軀幹前傾改變前腿負荷，PMID 18591759） | https://pubmed.ncbi.nlm.nih.gov/18591759/ | 2026-12-14 |
| 弓箭步 | JSCR 2003（Fry et al.，限制膝蓋前移把負荷推到髖和下背，PMID 14636100） | https://pubmed.ncbi.nlm.nih.gov/14636100/ | 2026-12-14 |
| 弓箭步 | Pūioio（計次門檻：類比深蹲 130／150 度，論文沒有弓箭步） | https://arxiv.org/abs/2308.02420 | 2026-12-14 |

徒手深蹲三列是 ROY-785 在 Mac mini 用 `curl` 取回的，不是上面那次。ACE、arXiv 回 HTTP 200。
PubMed 頁面回 203（要開 cookie 的頁，取不回），摘要改用 NCBI E-utilities 取回（200）。引用的原句見 `docs/standards/squat.md`。

扶牆挺身六列是 ROY-785 PR2 在 Mac mini 用 `curl -L` 取回的，最後都回 HTTP 200（RJAH 那頁先 301 轉到上表的網址）。
ACE 跪姿那列 PR2 原本寫 `…/education-and-resources/lifestyle/exercise-library/13/bent-knee-push-up/`，帶不帶結尾斜線都 301，最後轉到上表的網址（200）；
ROY-785 PR3 在 2026-12-14 重新用 `curl` 確認後改成最終網址。
另外兩頁沒有列：ACE 的 `exercise-library/220/push-up/` 回 302 轉到動作庫首頁（不是伏地挺身那頁）；NHS 的 Strength and Flex 影片頁只有影片標題，沒有文字要領。
引用的原句和規則用了哪幾頁見 `docs/standards/wall_push_up.md`。

弓箭步五列是 ROY-785 PR3 在 Mac mini 用 `curl -L` 取回的：ACE 兩頁回 200（Forward Lunge 不帶 www 的網址先 301 轉到上表的網址）；
PubMed 兩頁回 203（取不回），PMID 用 E-utilities `esearch` 查、摘要用 `efetch` 取回（都 200）；arXiv 摘要頁、全文 PDF 都 200。
引用的原句和規則用了哪幾頁見 `docs/standards/lunge.md`。

### 現有規則引用的出處

| 動作 | 網址 | `source_read_at` | 引用的規則 |
|---|---|---|---|
| bicep_curl | https://arxiv.org/abs/2006.11718（Pose Trainer；上臂晃動 35 度） | 2026-10-29 | upper_arm_swing、trunk_swing、elbow_flare、eccentric_fast |
| squat | https://www.acefitness.org/resources/everyone/exercise-library/135/bodyweight-squat/ | 2026-10-29 | depth_shallow、trunk_lean、trunk_shin_parallel、hip_rise_first |
| squat | https://pubmed.ncbi.nlm.nih.gov/29895235/（JOSPT 2018，2D 膝內夾效度） | 2026-10-29 | knee_valgus |

期中 9 條規則的讀取日期，取 `docs/standards/form_standards.md` 的撰寫日（2026-10-29）：
這些網址都在那份文件裡引用過。D4 只補日期，沒改網址和門檻。

### 已知缺口

- 彎舉的 NASM 頁是槓鈴版，不是啞鈴。
- 肩推的 ACE 頁是坐姿，不是站姿。
- 肩推、划船、側平舉只有 ACE 一個來源。
- 現有的 `squat` 是期中的徒手深蹲，規則引用 ACE 的 Bodyweight Squat；高腳杯深蹲是 D12a 的新動作，用上表的兩個參考頁。
- 彎舉的 4 條規則只引用 Pose Trainer 論文；只有 `upper_arm_swing` 的門檻是論文給的（`value_status: source`），其他 3 條是提案值。
- 扶牆挺身的出處都只寫要領、沒有角度，兩條規則的門檻都是提案值；「推回去手臂沒伸直」計次引擎量不到，先不做（`docs/standards/wall_push_up.md`）。
- 弓箭步的三條規則只引用 ACE（兩頁），門檻都是提案值；ACE 的 Forward Lunge 是往前跨步，不是原地。Fry 2003 量的是槓鈴深蹲，只用來定前膝門檻的寬嚴（`docs/standards/lunge.md`）。
