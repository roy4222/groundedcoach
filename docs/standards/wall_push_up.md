# 扶牆挺身（`wall_push_up`）：規則、計次、出處

動作資料夾：`src/groundedcoach/exercises/wall_push_up/`（ROY-785 PR2）。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
「扶牆挺身」是站著、雙手貼牆往牆推，不是趴在地上的伏地挺身。拍法：側拍，牆在畫面一側，頭到腳都要入鏡。
測試：`uv run pytest tests/exercises/test_wall_push_up.py -q`（只用合成關鍵點，不算驗收證據）。

## 出處

2026-12-14 在 Mac mini 用 `curl -L` 取回，每一列的 HTTP 狀態寫在表裡。下面是引用的原句。

| 代號 | 網址 | HTTP | 引用的句子 |
|---|---|---|---|
| Illinois | https://eat-move-save.extension.illinois.edu/move/exercise/wall-push-ups | 200 | University of Illinois Extension 的 Eat.Move.Save.。Steps："Stand facing a wall, about an arm’s length away."、"Place your palms flat on the wall, shoulder-width apart and at shoulder height."、"Keep your body in a straight line from head to heels. Tighten your belly and keep your feet flat on the ground."、"Slowly bend your elbows and bring your chest toward the wall, keeping your elbows bent"、"Press through your palms to straighten your arms and return to the starting position."、"Don’t let your back arch or your hips sag; keep your body in a straight line from your head to your heels." |
| RJAH | https://ourspace.rjah.nhs.uk/exercise/wall-press/ | 不帶結尾斜線的網址回 301，轉到這個網址 200 | The Robert Jones & Agnes Hunt NHS Foundation Trust 的 OurSpace（員工健康頁，2024-04-12 發布）"Wall Press"："Take a couple of tiny steps back, engage your tummy muscles, and slowly bend your arms at the elbows. Keep your back and neck straight and look at the wall in front of you"、"Lower yourself until you are a couple of inches away from the wall, then push yourself back up to your starting position"、"Make sure you lead with your chest so your arms are doing the work. Do not allow your back to arch" |
| Columbia | https://www.columbiadoctors.org/health-library/multimedia/wall-push-ups/ | 200 | ColumbiaDoctors 健康資料庫（作者 WebMD Ignite Staff，"Current as of: May 1, 2026"）："Stand against a wall with your feet about 12 to 24 inches away from the wall."、"Place your hands on the wall slightly wider apart than your shoulders, and lean forward."、"Gently lean your body toward the wall. Then push back to your starting position. Keep the motion smooth and controlled." |
| ACE 伏地挺身 | https://www.acefitness.org/resources/everyone/exercise-library/41/push-up/ | 200 | 地上的伏地挺身（不是扶牆）。Step 3："Do not allow your low back to sag or your hips to hike upwards during this downward phase."、"Allow your elbows to flare outwards during the lowering phase."；Step 4："Continue pressing until the arms are fully extended at the elbows." |
| ACE 跪姿伏地挺身 | https://www.acefitness.org/resources/everyone/exercise-library/13/bent-knee-push-up/ | 2026-12-14 PR2 原本寫的 `…/education-and-resources/lifestyle/exercise-library/13/bent-knee-push-up/`（帶不帶結尾斜線都一樣）回 301，最後轉到這個網址 200（ROY-785 PR3 重新用 `curl` 確認，改成最終網址） | Step 3："Your elbows should remain close to the sides of your body or flare outwards slightly."；Step 4："Continue pressing until the arms are fully extended at the elbows." |
| Pūioio | https://arxiv.org/abs/2308.02420（全文 https://arxiv.org/pdf/2308.02420） | 摘要頁 200、全文 PDF 200 | Sinclair, Kautai & Shahamiri。3.2 Thresholding："From the raw pose detection points, the internal joint angles are calculated."；Table 2：Push-ups 的角度 "θ < Lower Threshold" 是 Bottom、"θ > Upper Threshold" 是 Top；Table 3 "Exercise Thresholds"：Push-ups 的 Lower Threshold Angle 130°、Upper Threshold Angle 150°；Table 5："Application pause timeout 1.5s" |

取不回、或沒有可引用文字的頁：

| 網址 | HTTP | 結果 |
|---|---|---|
| https://www.acefitness.org/resources/everyone/exercise-library/220/push-up/ | 302，轉到 ACE 動作庫首頁（200） | 不是伏地挺身那頁，沒有引用。改用上表的 ACE 41 號頁（`form_standards.md` 3.5 節引用的就是這頁） |
| https://www.nhs.uk/live-well/exercise/strength-and-flexibility-exercises/strength-and-flex-exercise-plan-how-to-videos/ | 301，轉到 `…/live-well/exercise/strength-and-flex-exercise-plan-how-to-videos/`（200） | 頁面只有影片標題 "Video: NHS Strength and flexibility - standing press-up" 和一句 "shows you how to do a standing press-up"，沒有文字要領，沒有引用 |

- `rules.json` 的 `source`：`shallow_bend` 是 RJAH，`body_line_break` 是 Illinois。`source_read_at` 都是 2026-12-14。兩條來自兩個機構，不是單一來源。
- Pūioio 不在 `rules.json` 裡（`counter` 沒有出處欄位），計次門檻引用它。論文正文只說用三個關節點的內角（"exercise-specific angles"），沒寫伏地挺身量哪個關節；本專案量肘角（肩-肘-腕），和 `form_standards.md` 3.3 節相同。
- Pūioio 量的是地上的伏地挺身、用 BlazePose；本專案用 MediaPipe（預設）和 MoveNet（備援），門檻沒有重新校正。

## 規則（`rules.json`，rules_version 0.1.0）

兩條都是提案值（`value_status: proposed`），等真片校正。出處只寫動作要領，沒有給角度。

| 規則 | 量什麼 | 門檻 | 拍攝角度 | 出處 | 為什麼是這個值 |
|---|---|---|---|---|---|
| `shallow_bend` 手肘彎不夠 | `min_elbow`：這一下（計次那隻手）肩-肘-腕的最小肘角 | > 110 度 | 側拍、斜拍 | RJAH「降到離牆幾英吋」；Illinois「彎手肘、胸口靠向牆」 | 地上的伏地挺身提案是最低肘角 ≤ 90 度（`form_standards.md` 3.3 節）；扶牆幅度較小、做的人多是初學者，放寬到 110。比計次的 130 嚴：彎到 110–130 度之間照算一下，但會標 |
| `body_line_break` 身體沒成一直線 | `min_body_line`：這一下 angle(肩, 髖, 踝) 的最小值（一直線是 180 度）；rep row 的期中欄位 `body_line_deg` 填同一個數 | < 160 度 | 側拍、斜拍 | Illinois「頭到腳跟一直線」「背不要拱、髖不要塌」；RJAH「背不要拱」 | `form_standards.md` 3.3 節的提案「160–195 度算 OK」。髖往牆塌、或臀部往後翹，這個角都會變小，所以只判 < 160、不分方向 |

每條的提示句（`message`）：

| 規則 | 中文 | 英文 |
|---|---|---|
| `shallow_bend` | 手肘再彎深一點，讓胸口更靠近牆 | Bend your elbows more and bring your chest closer to the wall |
| `body_line_break` | 身體從頭到腳跟保持一直線，臀部不要往前塌或往後翹 | Keep your body in a straight line from head to heels; don't let your hips sag or stick out |

提示句避開 Verifier C2「看不到的項目」的關鍵字（例「腰」「下背」「脊椎」「肩胛」），不然規則自己的句子會被擋（測試 `test_rule_messages_avoid_unobservable_keywords`）。

## 沒有做的規則：沒推回手臂伸直（`arms_not_straight`）

派工單要第 3 條規則「推回去手臂沒伸直」（`max_elbow` < 約 155 度）。**這條先不做**：現在的計次引擎量不到。

- 計次是 `down_then_up`。狀態機在「上面」（TOP）時，每一幀肘角高於放開門檻就把這一下的幀清掉重來（`counting/state_machine.py` 的 `_update_hysteresis`）；
  推回去時肘角連續 3 幀（`min_frames_in_state`）高於放開門檻就結束這一下。所以撐直的那段不在任何一下的幀裡。
- 這一下的 `max_elbow` 其實是「回到放開門檻以上第 3 幀的肘角」，和推得多直幾乎無關。
  2026-12-14 在 Mac mini 用真的 `RepCounter` 跑合成肘角（30 fps、每下 2.5 秒，commit `26ec2f52`）：

  | 放開門檻 | 頂端真的到 152 度 | 160 度 | 170 度 |
  |---|---|---|---|
  | 140 | `max_elbow` 144.7 | 145.5 | 147.8 |
  | 150（Pūioio） | 151.5 | 155.2 | 156.0 |

  門檻 155 的話，放開門檻 140 時每一下都會被標，連推到 170 度的也會。
- 測試 `test_rep_window_closes_before_the_top_so_lockout_is_not_a_rule` 鎖住這個現況：引擎改成看得到頂端以後，這支會紅，提醒回頭補規則。
- 要做這條，要改共用的計次引擎（例：這一下結束前多留到肘角不再變大、或把兩下之間撐直那段記下來），每個 `down_then_up` 的動作都會受影響，不在這個 PR。
- `form_standards.md` 3.3 節「推到底：頂端肘角 ≥ 160°」維持期中原稿，不代表這個動作有判。

## 計次（`counter`）

| 欄位 | 值 | 出處／狀態 |
|---|---|---|
| `mode`、`direction` | `hysteresis`、`down_then_up` | 雙門檻狀態機（`form_standards.md` 0.3 節）：先彎到底、再推回去才算一下 |
| `feature` | `elbow_angle`：肩-肘-腕的內角 | Pūioio 3.2 節用三個關節點的內角；`form_standards.md` 3.3 節伏地挺身用肘角 |
| `enter_threshold` | 肘角 < 130 度算彎到底 | Pūioio Table 3（Push-ups 下門檻 130°） |
| `exit_threshold` | 肘角 > 140 度算推回去 | **改過**：Pūioio 是 150°，這裡用 140（理由見下） |
| `side_policy`、`side_conf_margin` | `deepest`、0.1 | 同深蹲（ROY-713）：兩手信心差 0.1 以內時取彎得深的那隻；遠側那隻信心低很多時只看近側 |
| `pause_sec` | 1.5 秒 | Pūioio 的暫停逾時 1.5 秒（Table 5） |
| `conf_min` | 0.3 | 提案值。分析時用姿勢後端給的 conf_min，後端沒給才用這個（ROY-684） |
| `min_frames_in_state`、`min_rep_sec`、`max_rep_sec` | 3 幀、0.5 秒、8.0 秒 | 同深蹲（提案值） |
| `max_invisible_ratio` | 0.3 | 提案值（同其他動作） |

### 放開門檻為什麼用 140、不用 Pūioio 的 150

- 2D 量手臂伸直常常不到 180 度：啞鈴划船在 Mendeley 真片上，垂著的手只量到 150–165 度（`docs/standards/bent_over_row.md`），所以划船的放開門檻也是 140。
- 放開門檻 150 時，頂端只量到 150 度上下的人，這一下結束不了，會和下一下黏成一下（少算）。
- 合成資料（`test_arms_that_read_152_degrees_at_the_top_still_count`）：頂端肘角 152 度。
  沒有抖動時 140、150 都數到 3 下；每幀加減 3 度的抖動（模擬 2D 關鍵點）時，150 一下都數不到（頂端從來沒有連續 3 幀高於 150），140 照數 3 下。
- 代價：推回 140–150 度就算一下，而「沒推直」又判不了（上一節）。等真片校正（X2）時一起看。
- `enter_threshold` 130 和放開門檻差 10 度，中間 135 是「開始彎」（ATTEMPT）。只彎到 130–135 度之間的那一下不計入（`partial_range`），規則照跑（測試 `test_half_bend_is_partial_range_and_shallow_bend`）。

### 計次界線（`SET_BOUNDARY`）

`features.py` 沒寫，用預設做法（`counting/set_bounds.py`：一下裡肩膀上下移動超過半個上臂長、而且離整組的肩高遠，才當成組外的動作）。
扶牆挺身肩膀主要是前後移動；合成資料裡肩膀上下只移動約 0.24 個上臂長，`analyze_video` 的測試沒有一下被判成組外。真片還沒驗。

## 只提醒、不判定的項目（`unobservable`）

| 代號 | 為什麼看不到 |
|---|---|
| `spine_flexion`、`lower_back_rounding` | 姿勢模型沒有脊椎點。「背不要拱」（Illinois、RJAH）只能用肩-髖-踝的直線間接看（`body_line_break`） |
| `scapular_elevation_detail` | 肩胛的細節沒有關鍵點。這一輪不判聳肩 |
| `elbow_flare_from_side`（新） | 側拍時手肘往外張是朝鏡頭或背向鏡頭，2D 看不出來。ACE 伏地挺身頁甚至寫 "Allow your elbows to flare outwards"，跪姿頁寫 "flare outwards slightly"，扶牆的出處都沒提 |

Verifier C2：PR2 時 `elbow_flare_from_side` 不在 C2 的關鍵字表，C2 退回用英文片語「elbow flare from side」比對，中文「手肘外張」擋不到
（當時 `load_exercise` 不讀規則檔的 `unobservable_keywords`；ROY-785 PR5a 起會讀、載入時檢查型別，優先於全域表，例：弓箭步的膝內夾關鍵字放在自己的 `rules.json`）。
ROY-785 PR3 在 `verifier/checks/c2_unobservable.py` 的關鍵字表補上 flare／flares／flared／flaring／elbows out、外張／外開／外飄：
「手肘不要外張，貼近身體」「手肘往外開了」"Keep your elbows tucked; don't let them flare out" 都會被擋。只作用在 unobservable 有這個代號的動作（目前只有扶牆挺身），
彎舉判得到的 `elbow_flare` 不受影響（測試在 `tests/verifier/test_checks_registry.py`）。

## 題目（沒有 `questions.json`）

這個動作沒有題庫：`gc://standards/questions/wall_push_up` 回空清單（D4）。上傳流程的決策模型那站遇到空題庫標「跳過」（ROY-785 PR1），報告只用規則那一欄。

## 動作目錄、3D 示範、組間休息

- 還沒有 `catalog.json`：動作庫列成「即將推出」（`coming_soon`），沒有即時、上傳按鈕；卡片名稱用前端字串 `ex_wall_push_up`（扶牆挺身／Wall push-up）。上架是 ROY-785 PR5。
- 還沒有 3D 示範動作檔：小人卡片寫「示範準備中」。
- 組間休息：`src/groundedcoach/store/rest_table.json` 的 `wall_push_up` 是基本 60 秒（範圍 60–120 秒），提案值，依據 ACSM 2009（6–12 RM 組間 1–2 分鐘）：徒手扶牆負荷較輕，取下緣。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`，順序和 `rules.json` 的 `form_checks` 一樣，`proposed_value` 等於 `rules.json` 的 `value`。
2 筆的 `calibrated` 都是 `null`，沒有 `by_backend`，所以每個姿勢後端的門檻都和 `rules.json` 一樣（測試 `test_calibration_is_only_a_record_and_changes_no_threshold`）。
改 `rules.json` 的 `rules_version` 或門檻時，這個檔要一起改，不然分析會報錯（`counting/calibration.py`）。

## 中文對照（規則 id 是全域的鍵）

規則 id 在 `verifier/templates.py` 的 `TOPIC_NAMES_ZH`、`CHECK_NAMES`，和前端 `lib/coach/zh.ts` 的 `ZH.rule` 都不分動作。兩個新 id 和現有的都不撞名（測試 `test_rule_ids_do_not_reuse_another_exercises_id_with_a_new_meaning`）。

| 代號 | 報告裡的名字（`TOPIC_NAMES_ZH`） | 「做得好」的中性名稱（`CHECK_NAMES`） | 前端短名（`ZH.rule`） |
|---|---|---|---|
| `shallow_bend` | 手肘彎得不夠 | 下壓深度／push-up depth | 手肘彎不夠 |
| `body_line_break` | 身體沒成一直線 | 身體直線／body line | 身體沒成一直線 |
| `elbow_flare_from_side` | 從側面看手肘外張 | （不是規則） | （`TOPIC`：從側面看手肘外張） |

前端 `lib/coach/joints.ts` 的 `FOCUS`：`shallow_bend` 圈手肘、畫上臂和前臂，用最低點那張關鍵幀；`body_line_break` 圈肩、髖、踝，畫軀幹和髖-踝，用最低點那張。

## 已知限制

- 門檻都還沒校正（X2），也還沒有真片：計次和規則只用合成關鍵點驗過。
- 「沒推回手臂伸直」判不了（見「沒有做的規則」）。
- 每一下的手是「這一下裡最多幀選到的那隻」（共用的 `RepCounter`）；`deepest` 每幀重選，`min_elbow`、`min_body_line` 可能用到另一側的點（同深蹲）。
- 身體直線用的是計次那一側的肩、髖、踝。腳踝出畫面或信心不夠時這條規則是「看不到」（`low_confidence`），不標（測試 `test_hidden_ankles_make_the_body_line_rule_low_confidence`）。
