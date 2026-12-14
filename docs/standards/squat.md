# 徒手深蹲（`squat`）：規則、計次、出處

動作資料夾：`src/groundedcoach/exercises/squat/`。這是期中做的徒手深蹲外掛，ROY-785 沿用，門檻、計次都不改。
上架前（ROY-785 PR5a）改了兩處：`knee_valgus` 的提示句（見「每條的提示句」下面）、`hip_rise_first` 算速度比前先平滑（見規則表）。
格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
測試：`uv run pytest tests/test_counting_rules.py tests/counting/test_squat_side.py tests/exercises/test_squat_hip_rise.py -q`（門檻鎖在 `test_squat_thresholds_match_table`）。

## 出處

2026-12-14 用 `curl` 取回，每一列的 HTTP 狀態寫在表裡。下面是引用的原句。

| 代號 | 網址 | HTTP | 引用的句子 |
|---|---|---|---|
| ACE | https://www.acefitness.org/resources/everyone/exercise-library/135/bodyweight-squat/ | 200 | Step 2："Hold your chest up and out, tilt your head slightly up, shift your weight back into your heels while pushing your hips towards the wall behind you."；Step 4："Continue to lower yourself until your thighs are parallel or almost parallel with the floor, until your heels begin to lift off the floor, or until your torso begins to round or flex forward."、"the knees remain aligned over the second toe"；Step 5："From the side, the position of the tibia (shinbone) and torso should be parallel with each other and the low back should appear flat or showing the beginning of some rounding."；Step 6："While maintaining your back, chest and head-up position, exhale and extend the hips and knees by pushing your feet into the floor through your heels. The hips and torso need to rise together while keeping the heels flat on the floor and knees aligned over the second toe." |
| JOSPT | https://pubmed.ncbi.nlm.nih.gov/29895235/ | 頁面取不回：203，回的是「Cookies must be enabled」頁。摘要改用 NCBI E-utilities 取回：200（`https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=29895235&rettype=abstract&retmode=text`） | Lopes et al., *J Orthop Sports Phys Ther* 2018;48(10):812-822。摘要 RESULTS："there was poor agreement between the 2-D and 3-D methods, with no correlation between 2-D knee frontal plane projection angle and 3-D knee frontal plane angles (r = 0.127, P = .094) for the single-leg squat"；CONCLUSION："The current evidence does not support the use of 2-D video analysis for measuring trunk and lower extremity frontal plane kinematics when accurate measures are required." |
| Pūioio | https://arxiv.org/abs/2308.02420（全文 https://arxiv.org/pdf/2308.02420） | 摘要頁 200、全文 PDF 200 | Sinclair, Kautai & Shahamiri。3.2 Thresholding："From the raw pose detection points, the internal joint angles are calculated."；Table 3 "Exercise Thresholds"：Squats 的 Lower Threshold Angle 130°、Upper Threshold Angle 150°；第 3 節開頭："If the pose detection model remains insufficiently confident for longer than a predetermined length, initially 1.5s, state transitions are paused till confidence is regained."；Table 5："Application pause timeout 1.5s" |

- `rules.json` 的 `source` 欄位：前四條規則是 ACE 這頁，`knee_valgus` 是 JOSPT 這頁。`source_read_at` 都是 2026-10-29（期中 `form_standards.md` 的撰寫日，D4 補的日期）。這次重新取回只核對原句，`rules.json` 不動。
- Pūioio 不在 `rules.json` 裡（`counter` 沒有出處欄位），計次門檻引用它，期中 `form_standards.md` 0.3、2.3 節也引用它。
- Pūioio 用的姿勢模型是 BlazePose；本專案用 MediaPipe（預設）和 MoveNet（備援），130／150 度沒有重新校正。

## 規則（`rules.json`，rules_version 0.2.0）

五條都是提案值（`value_status: proposed`），等 X2 用資料校正。ACE 只寫動作要領，沒有給角度，數字都是期中的提案值（`form_standards.md` 2.3 節）。

| 規則 | 量什麼 | 門檻 | 拍攝角度 | 出處 | 為什麼是這個值 |
|---|---|---|---|---|---|
| `depth_shallow` 蹲得不夠深 | `min_knee`：這一下（計次那條腿）髖-膝-踝的最小膝角 | > 100 度 | 側拍、斜拍 | ACE Step 4「大腿和地面平行或接近平行」 | 大腿平行時膝角約 90 度；「接近平行」加上 2D 關鍵點誤差，放寬到 100 度 |
| `trunk_lean` 上身前傾太多 | `max_trunk_tilt`：肩-髖連線對垂直的最大角度（引擎算） | > 50 度 | 側拍、斜拍 | ACE Step 2「挺胸」、Step 6「背、胸、頭保持向上」 | ACE 沒給角度，50 度是提案值；高腳杯深蹲收緊到 45 度（`goblet_squat.md`） |
| `trunk_shin_parallel` 軀幹和小腿不平行 | `trunk_shin_diff_deg`：膝角最小那一幀，軀幹傾角（肩-髖對垂直）和小腿傾角（膝-踝對垂直）差的絕對值 | > 15 度 | 側拍、斜拍 | ACE Step 5「從側面看，小腿和軀幹應該互相平行」 | 「平行」換成角度差，15 度是提案值 |
| `hip_rise_first` 髖先抬 | `hip_shoulder_rise_ratio`：最低點之後每幀「髖上升速度／肩上升速度」。髖、肩高度先前後各 2 幀平均（同前端 `engine.ts` 的 `smooth`），再算相鄰兩幀的速度（ROY-785 PR5a） | > 1.5，連續至少 0.2 秒（`min_duration_sec`） | 側拍、斜拍 | ACE Step 6「髖和軀幹要一起上升」 | 髖升得比肩快 1.5 倍＝臀部先抬、胸口落後；0.2 秒擋掉單幀雜訊。兩個數都是提案值。不先平滑的話，骨架每點抖 ±3 像素，相鄰兩幀的速度比常掉到 0，連續 0.2 秒幾乎不會成立（合成資料：屁股先抬的那下改前判通過，前端判要改），測試 `tests/exercises/test_squat_hip_rise.py` |
| `knee_valgus` 膝蓋內夾（只提醒） | `knee_ankle_ratio_min`：這一下「兩膝水平距離／兩踝水平距離」的最小值 | < 0.8 | 只有正面 | JOSPT 2018（2D 量額狀面效度差）；要領是 ACE Step 4「膝蓋對準第二根腳趾」 | 膝蓋往內夾時兩膝比兩踝近；0.8 是提案值。JOSPT 說 2D 量不準，所以訊息寫「僅提醒，正面 2D 量測不精確」 |

每條的提示句（`message`）：

| 規則 | 中文 | 英文 |
|---|---|---|
| `depth_shallow` | 蹲得不夠深，試著蹲到大腿接近平行地面 | Squat deeper; aim for thighs about parallel to the floor |
| `trunk_lean` | 上身前傾太多，挺胸 | Your torso leans too far forward; keep your chest up |
| `trunk_shin_parallel` | 最低點時軀幹和小腿盡量保持平行 | At the bottom, keep your torso roughly parallel to your shins |
| `hip_rise_first` | 起身時髖和胸口一起上升，不要臀部先抬 | Rise with hips and chest together; don't lead with your hips |
| `knee_valgus` | 膝蓋不要往內夾，兩膝保持和兩腳踝差不多寬（僅提醒，正面 2D 量測不精確） | Don't let your knees cave in; keep them about as wide apart as your ankles (reminder only; 2D front view is imprecise) |

`knee_valgus` 原本寫「膝蓋對準腳尖」／"Keep your knees in line with your toes"（ACE Step 4 的說法）。ROY-785 PR5a 改掉：
`unobservable` 有 `toe_alignment`（沒有腳尖點），Verifier C2 的關鍵字有「腳尖」「toes」，這條自己的提示句會被當成講看不到的項目擋掉
（測試 `test_rule_messages_avoid_their_own_unobservable_keywords` 現在每個動作都跑）。
沒有改成「深蹲自己的 `toe_alignment` 關鍵字拿掉腳尖」：那樣模型講「腳尖朝外」這種真的看不到的話也擋不到。
新句子講的就是量的東西（兩膝距離÷兩踝距離 < 0.8），也和前端 `lib/coach/cues.ts` 的 `knee_valgus`（「膝蓋不要往內夾」）一致；前端沒有引用這句，不用改。

## 計次（`counter`）

| 欄位 | 值 | 出處／狀態 |
|---|---|---|
| `mode`、`direction` | `hysteresis`、`down_then_up` | 雙門檻狀態機（`form_standards.md` 0.3 節）：先蹲到底、再站起來才算一下 |
| `feature` | `knee_angle`：髖-膝-踝的內角 | Pūioio 3.2 節用三個關節點的內角判斷 |
| `enter_threshold`／`exit_threshold` | 膝角 < 130 度算蹲到底、> 150 度算站起來 | Pūioio Table 3（Squats 130°／150°） |
| `side_policy`、`side_conf_margin` | `deepest`、0.1 | ROY-713（rules_version 0.1.0 → 0.2.0）。兩腿信心差 0.1 以內時，每幀選膝角較小的那條；0.1 是提案值 |
| `pause_sec` | 1.5 秒 | Pūioio 的暫停逾時 1.5 秒（Table 5） |
| `conf_min` | 0.3 | 提案值。分析時用姿勢後端給的 conf_min，後端沒給才用這個（ROY-684，`vision/calibration.py`） |
| `min_frames_in_state`、`min_rep_sec`、`max_rep_sec` | 3 幀、0.5 秒、8.0 秒 | 提案值（期中） |
| `max_invisible_ratio` | 0.3 | 提案值（期中） |

### 期中影片的計次

ROY-713 在 Mac mini 用期中的 4 支深蹲片量過（`experiments/D2b_squat_side/RESULT.md`）。參考次數是 AI 判斷（Claude 看縮圖表數的，不是人工），
來自 `experiments/D2b2_pose_backend_compare/truth_counts.csv`。影片是 YouTube CC BY，不進 repo，出處見 `docs/standards/SOURCES.md`。

| 影片 | 參考（AI 判斷） | MediaPipe（`deepest`） | MoveNet（`deepest`） |
|---|---|---|---|
| barbelllogic（側面） | 8 | 7 | 7 |
| coachmisch（側面） | 3 | 2 | 2 |
| kimmerle（3/4 前） | 10 | 10 | 10 |
| sandburg（3/4 前） | 26 | 26 | 25 |

- 和參考差的下數加總：MediaPipe 2、MoveNet 3（改 `deepest` 前是 5、4）。
- coachmisch 少的那下是 `deepest` 造成的：要兩條腿看起來都伸直才算站起來，這下一直沒結束（`goblet_squat.md`「MediaPipe 與計次選腿」有細節）。
- barbelllogic 少的那下不是選腿：最低點停約 9 秒，超過 `max_rep_sec` 8 秒。

## 只提醒、不判定的項目

- **膝蓋內夾**：只有正面拍才判（`knee_valgus` 的 `applicable_views` 只有 `front`），而且訊息寫明只是提醒（JOSPT：2D 量額狀面不準）。側面看不出來，列在 `unobservable`（`knee_valgus_from_side`）。
- 計次和深度、前傾都要側拍或斜拍；膝蓋內夾要正面。兩者不能同時看，建議以側拍為主（`form_standards.md` 2.3 節）。
- `unobservable` 其他項目：`spine_flexion`、`lower_back_rounding`（姿勢模型沒有脊椎點）、`heel_lift`、`toe_alignment`（沒有腳跟、腳尖點）。

## 題目（沒有 `questions.json`）

這個動作沒有題庫：`gc://standards/questions/squat` 回空清單（D4）。
上傳流程的決策模型那站（`agents/stations/40_judge.py`）遇到空題庫標「跳過」，不呼叫模型（ROY-785）。報告只用規則那一欄。

## 動作目錄、3D 示範、組間休息

- 還沒有 `catalog.json`：動作庫把它列成「即將推出」（`coming_soon`），沒有即時、上傳按鈕。上架是 ROY-785 另一個 PR 的事。
- 還沒有 3D 示範動作檔（`motions/squat.json`）：小人卡片寫「示範準備中」。
- 組間休息：`src/groundedcoach/store/rest_table.json` 的 `squat` 是基本 90 秒（60–120 秒），提案值，依據 ACSM 2009（同高腳杯深蹲）。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`，順序和 `rules.json` 的 `form_checks` 一樣，`proposed_value` 等於 `rules.json` 的 `value`。
5 筆的 `calibrated` 都是 `null`（格式只收 `null` 或物件，見 `docs/standards/README.md`），沒有 `by_backend`。
所以分析時每個姿勢後端的門檻都和 `rules.json` 一樣（測試 `test_squat_record_is_only_a_record_and_changes_no_threshold`）。
改 `rules.json` 的 `rules_version` 或門檻時，這個檔要一起改，不然分析會報錯（`counting/calibration.py`）。

## 和高腳杯深蹲（`goblet_squat`）的差別

見 `docs/standards/goblet_squat.md`「和徒手深蹲（`squat`）的差別」。兩個動作的計次門檻相同（膝角 130／150 度、`deepest`），深度和前傾的判法不同。

## 已知限制

- 每一下的腿是「這一下裡最多幀選到的那條」（共用的 `RepCounter`）。`deepest` 每幀重選，`min_knee` 可能用到不是最低點那條腿（`experiments/D2b_squat_side/RESULT.md` 的 Limits）。
- 門檻都還沒校正（X2）。
