# 弓箭步（`lunge`）：規則、計次、出處

動作資料夾：`src/groundedcoach/exercises/lunge/`（ROY-785 PR3）。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
這裡的「弓箭步」是原地弓箭步：前後腳站定，上下蹲起，不往前跨步。拍法：側拍，頭到腳、兩隻腳都要入鏡。
測試：`uv run pytest tests/exercises/test_lunge.py -q`（只用合成關鍵點，不算驗收證據）。

## 出處

2026-12-14 在 Mac mini 用 `curl -L` 取回，每一列的 HTTP 狀態寫在表裡。下面是引用的原句。

| 代號 | 網址 | HTTP | 引用的句子 |
|---|---|---|---|
| ACE 94 | https://www.acefitness.org/resources/everyone/exercise-library/94/forward-lunge/ | 派工單給的 `https://acefitness.org/…`（沒有 www）回 301，轉到這個網址 200 | ACE 動作庫 "Forward Lunge"（往前跨一步的弓箭步，不是原地）。Step 3："As you lunge forward, focus more on dropping your hips towards the floor rather than driving your hips forward. This will help control the amount of forward movement of your shinbone (forward tibial translation) over your foot. Continue lowering your body to a comfortable position or until your front thigh becomes parallel with the floor and your tibia (shinbone) is in a slight forward lean. While lunging, simultaneously, bend forward at your hips, maintaining a flat back."；Step 4："Firmly push off with your front leg, activating both your quads and glutes (thighs and butt muscles) to return to your upright, starting position." |
| ACE 部落格 | https://www.acefitness.org/resources/everyone/blog/6971/5-lunge-variations-for-leaner-legs/ | 200 | 頁面標題 "5 Lunge Variations for Stronger Legs"（"Last updated on December 4, 2026 (originally published on March 15, 2018)"）。"Standard Lunge"："Step forward with the right foot (lead foot) while keeping the left foot in place. Bend the knees and drop the left knee (back leg) to the floor, creating a 90-degree angle with both the left and right knees. Be sure to keep your core engaged and your torso tall throughout the movement."；"Sets and Repetitions"："For body-weight lunges, aim for three to four sets of 15 to 20 repetitions per leg." |
| Farrokhi 2008 | https://pubmed.ncbi.nlm.nih.gov/18591759/（JOSPT 2008;38(7):403-9，doi 10.2519/jospt.2008.2634） | PubMed 頁面回 203（取不回）；摘要用 NCBI E-utilities `efetch.fcgi?db=pubmed&id=18591759&rettype=abstract&retmode=text` 取回 200 | 摘要："subjects performed 3 lunge exercises: normal lunge with the trunk erect (NL), lunge with the trunk forward (LTF), and lunge with trunk extension (LTE)."；"CONCLUSIONS: Performing a lunge with the trunk forward increased the hip extensor impulse and the recruitment of the hip extensors." |
| Fry 2003 | https://pubmed.ncbi.nlm.nih.gov/14636100/（J Strength Cond Res 2003;17(4):629-33） | PubMed 頁面回 203（取不回）；摘要用 E-utilities `efetch`（id=14636100）取回 200 | 量的是槓鈴深蹲，不是弓箭步。摘要："Some recommendations suggest keeping the shank as vertical as possible during the barbell squat, thus keeping the knees from moving past the toes."；"PRACTICAL APPLICATIONS: Although restricting forward movement of the knees may minimize stress on the knees, it is likely that forces are inappropriately transferred to the hips and low-back region. Thus, appropriate joint loading during this exercise may require the knees to move slightly past the toes." |
| Pūioio | https://arxiv.org/abs/2308.02420（全文 https://arxiv.org/pdf/2308.02420） | 摘要頁 200、全文 PDF 200 | Sinclair, Kautai & Shahamiri。3.2 Thresholding："From the raw pose detection points, the internal joint angles are calculated."；Table 3 "Exercise Thresholds"：Squats 的 Lower Threshold Angle 130°、Upper Threshold Angle 150°；Table 5："Application pause timeout 1.5s"。論文只做 Squats、Push-ups、Pull-ups，**沒有弓箭步** |

- PubMed 文獻用 E-utilities 查 PMID：`esearch.fcgi?db=pubmed&term=Farrokhi[Author] AND lunge AND 2008` 只回 1 筆 18591759；`Fry[Author] AND knee position AND squat AND 2003` 只回 1 筆 14636100。
- `rules.json` 的 `source`：`lunge_depth`、`front_knee_forward` 是 ACE 94，`trunk_lean` 是 ACE 部落格。`source_read_at` 都是 2026-12-14。兩頁都是 ACE，同一個機構（「已知限制」）。
- Farrokhi、Fry 不在 `rules.json` 裡，用來定門檻寬嚴（下面「為什麼是這個值」）。
- Pūioio 不在 `rules.json` 裡（`counter` 沒有出處欄位）。它沒有弓箭步，計次門檻是**類比**它的深蹲值：弓箭步和深蹲一樣是膝蓋彎到底再伸直。

## 規則（`rules.json`，rules_version 0.1.0）

三條都是提案值（`value_status: proposed`），等真片校正。出處只寫動作要領，沒有給角度。

| 規則 | 量什麼 | 門檻 | 拍攝角度 | 出處 | 為什麼是這個值 |
|---|---|---|---|---|---|
| `lunge_depth` 弓步蹲不夠低 | `min_front_thigh_angle`：這一下前腿大腿（髖→膝）高於水平的最小角度（平行是 0） | > 20 度 | 側拍、斜拍 | ACE 94「蹲到舒服的位置，或前腿大腿和地面平行」 | 理由同 `goblet_squat.md`：出處講的是「大腿平行」，不是膝角；膝角會跟著小腿前傾變，大腿還高於平行時膝角就已經很小。高腳杯深蹲用 15 度；ACE 這頁還允許「蹲到舒服的位置」，弓箭步多是初學者做，放寬到 20。比計次嚴：大腿 20–50 度之間膝角已經低於 130，照算一下，但會標 |
| `trunk_lean` 上身前傾太多 | `max_trunk_tilt`：這一下肩-髖連線對垂直的最大角度（引擎算的共用特徵） | > 25 度 | 側拍、斜拍 | ACE 部落格「上身保持直立（torso tall）」 | 比深蹲 50、高腳杯 45 嚴：弓箭步的重心在兩腳之間，上身本來就該直（ACE 部落格、Farrokhi 的標準做法 "trunk erect"）；深蹲要往後坐，上身一定會前傾。不取 20：ACE 94 也寫「同時從髖往前彎一點、背保持平」，Farrokhi 的結論是前傾只是多用到髖伸肌，不是受傷動作，所以留 25 給一點前傾和 2D 的抖動 |
| `front_knee_forward` 前膝太往前 | `front_shin_tilt_deg`：這一下最低點那幀，前腿小腿（膝→踝）往前傾幾度，有正負號：膝在踝前面（人面向的那一邊）是正、膝在踝後面是負（ROY-785 PR5a） | > 35 度 | 側拍、斜拍 | ACE 94「控制小腿往前移的量」「小腿稍微前傾」 | COCO 17 點沒有腳尖，判不了「膝蓋超過腳尖」，改看小腿前傾。估算（不是出處的數字）：腳踝到腳尖約是小腿長的一半，膝蓋剛好在腳尖正上方時小腿前傾約 asin(0.5) = 30 度。取派工單建議範圍 30–35 的上緣 35：ACE 說小腿「稍微前傾」是正常的，Fry 2003 指出硬擋膝蓋前移會把負荷推到髖和下背，所以只標明顯超過腳尖的 |

`trunk_lean` 沿用深蹲、高腳杯深蹲的 id：量的特徵一樣（`max_trunk_tilt`），意思也一樣（上身往前傾太多）。
中文名稱（「上身前傾」「上身前傾太多」）和「做得好」的中性名稱（「上身角度」／torso angle）用在弓箭步也對，不另開 id（測試 `test_trunk_lean_is_stricter_than_the_squats`、`test_rule_ids_do_not_reuse_another_exercises_id_with_a_new_meaning`）。

每條的提示句（`message`）：

| 規則 | 中文 | 英文 |
|---|---|---|
| `lunge_depth` | 再蹲低一點，讓前腿大腿接近和地面平行 | Lower a bit more, until your front thigh is close to parallel with the floor |
| `trunk_lean` | 上身前傾太多，挺胸、上身保持直立 | Your torso leans too far forward; keep your chest up and your torso tall |
| `front_knee_forward` | 前膝不要往前推太多，往下蹲時讓前腿小腿接近直立 | Don't push your front knee too far forward; keep your front shin closer to upright as you lower |

提示句避開 Verifier C2「看不到的項目」的關鍵字（例「腳尖」「腳跟」「脊椎」「轉身」），不然規則自己的句子會被擋（測試 `test_rule_messages_avoid_unobservable_keywords`）。
所以 `front_knee_forward` 不寫「膝蓋不要超過腳尖」：「腳尖」是 `toe_alignment` 的關鍵字。

## 前腿怎麼判斷（`features.py`）

- **每一幀用幾何判斷，不看左右標籤**（MoveNet 會把左右認反）：小腿對垂直的角度比較小（比較直）的那條是前腿。
- 蹲下時後腿的小腿往後倒、接近水平（合成資料最低點約 97 度），前腿小腿接近直立（約 10 度），差很多。
  站起來時兩條小腿都斜（合成資料約 13、37 度），比較分不出來；但那時大腿角很大（約 60 度以上），不會變成「這一下最低」的值。
- 任一條腿的髖、膝、踝有一點信心不到 `conf_min`：分不出前後腿，這一幀前腿的特徵是 None。整下都是 None 時，
  `lunge_depth`、`front_knee_forward` 判成看不到（`low_confidence`），不標旗（測試 `test_far_leg_hidden_makes_the_front_leg_rules_low_confidence`）。
- 「最低點」＝這一下前腿大腿角最小的那一幀；`front_shin_tilt_deg` 取那一幀的前腿小腿前傾（有正負號）。
- **最低點要可信才量**（ROY-785 PR5a）：只在蹲低那段分不出前腿時，以前只能從站高的幀挑最低點，大腿角量得偏大，
  會誤標「蹲不夠低」（合成資料：蹲低那段右膝看不到，大腿實際 5 度量成 25.2 度）。現在這兩種情況兩條都判看不到（`low_confidence`）：
  - 分不出前腿的幀超過 `counter.max_invisible_ratio`（0.3，和計次判「看不清楚」同一個比例）；
  - 這一下蹲最低的地方（髖最低那一幀，前後各 2 幀）都分不出前腿。用髖、不用膝角找最低點：分不出前腿多半是某個膝點看不到，那時膝角也缺。
  測試 `test_front_leg_unseen_for_much_of_the_rep_is_low_confidence`、`test_front_leg_unseen_only_at_the_bottom_is_low_confidence`，
  只有一小段看不到時照量（`test_front_leg_unseen_briefly_still_measures`）。
- **前傾分正負**（ROY-785 PR5a）：以前用 `shin_tilt_deg`（對垂直的角度，不分前後），膝在踝後面 40 度也標旗、提示「前膝不要往前推」，方向講反。
  現在膝在踝前面是正、後面是負，只有往前傾超過 35 度才標。人面向哪邊看兩腳踝：前腳踝在後腳踝的哪一邊（弓箭步兩腳前後站定）；
  兩腳踝的水平距離不到前腿小腿長的一半（`FACING_MIN_SPLIT`，提案值）就判不出面向，這一幀的前傾是 None，`front_knee_forward` 判看不到。
  膝在踝前面時，值和以前一樣（測試 `test_front_knee_ahead_of_the_ankle_is_unchanged_either_facing`、`test_front_knee_behind_the_ankle_is_not_flagged`）。
- 測試：左腳在前、右腳在前各一次（`test_either_foot_in_front_gives_the_same_result`）；同一幀左右對調、每隔一幀左右對調，結果都不變
  （`test_front_leg_features_do_not_depend_on_left_right_labels`、`test_left_right_labels_flipping_every_other_frame_change_nothing`）。

## 沒有做的規則：後膝不夠低

派工單明寫不做。後膝快碰地（ACE 部落格「把後膝降到地板」）是深度的另一種說法，已經由 `lunge_depth` 看前腿大腿；
後膝離地多高要知道地板在哪，2D 骨架點沒有地板。

## 計次（`counter`）

| 欄位 | 值 | 出處／狀態 |
|---|---|---|
| `mode`、`direction` | `hysteresis`、`down_then_up` | 雙門檻狀態機（`form_standards.md` 0.3 節）：先蹲到底、再站起來才算一下 |
| `feature` | `knee_angle`：髖-膝-踝的內角 | Pūioio 3.2 節用三個關節點的內角；同深蹲 |
| `enter_threshold` | 膝角 < 130 度算蹲到底 | 類比 Pūioio Table 3 的 Squats 下門檻 130°（論文沒有弓箭步） |
| `exit_threshold` | 膝角 > 150 度算站起來 | 類比 Pūioio Table 3 的 Squats 上門檻 150°；**沒有改**（理由見下） |
| `side_policy`、`side_conf_margin` | `deepest`、0.1 | 同深蹲（ROY-713）：兩條腿信心差 0.1 以內時取膝角比較小的那條；遠側那條信心低很多時只看近側 |
| `pause_sec` | 1.5 秒 | Pūioio 的暫停逾時 1.5 秒（Table 5） |
| `conf_min` | 0.3 | 提案值。分析時用姿勢後端給的 conf_min，後端沒給才用這個（ROY-684） |
| `min_frames_in_state`、`min_rep_sec`、`max_rep_sec` | 3 幀、0.5 秒、8.0 秒 | 同深蹲（提案值） |
| `max_invisible_ratio` | 0.3 | 提案值（同其他動作） |

蹲到底時兩膝都約 90 度（ACE 部落格「兩膝都是 90 度」），計次取比較彎的那條。一下只蹲到 130–140 度之間（中間值 140 是「開始蹲」ATTEMPT）不計入（`partial_range`），規則照跑（測試 `test_shallow_lunge_is_partial_range_and_lunge_depth`）。

### 放開門檻為什麼照 Pūioio 的 150、不像扶牆挺身改成 140

- 扶牆挺身改 140，是因為 2D 量手臂伸直常常不到 180 度（`wall_push_up.md`）。腿在側拍時就在拍攝平面上，站直時量得到真的膝角：
  合成資料兩膝站直 170 度時量到 170 度（`test_synthetic_model_measures_what_it_says`）。
  深蹲（`squat`、`goblet_squat`）也用 130／150 度，期中 4 支深蹲片 MediaPipe、MoveNet 都數得到（`goblet_squat.md` 的表）。
- 弓箭步要注意的是 `deepest`：站起來時看的是**兩膝裡比較彎的那個**，所以兩膝都要過 150 度才算站起來。
  2026-12-14 在 Mac mini 用真的 `RepCounter` 跑合成弓箭步（30 fps、每下 2.5 秒、前膝站起來 170 度，commit `5ffe58c6` 加上這個 PR 的外掛）：

  | 站起來時後膝 | 放開門檻 140 | 放開門檻 150 |
  |---|---|---|
  | 145 度 | 3 下 | 0 下（一下都結束不了，整組沒有任何一下） |
  | 148 度 | 3 下 | 0 下 |
  | 152 度 | 3 下 | 3 下 |
  | 160、170 度 | 3 下 | 3 下 |

- 結論：站起來兩膝都過 150 度時照 Pūioio 不改。真片若常見「站起來後膝還彎在 150 度以下」，校正（X2）時再看要不要降到 140。
  測試 `test_back_knee_left_bent_at_the_top_is_the_known_limit` 鎖住現況（後膝 145 度數到 0 下）。
- 降到 140 的代價：只站到 140–150 度就算一下（例如連續小幅度上下的「脈衝」也會被算），而且沒有規則判「沒站直」。

### 計次界線（`SET_BOUNDARY`）

`features.py` 寫 `SET_BOUNDARY = None`：不把關，和深蹲一樣。每一下肩膀本來就會大幅上下：合成資料肩膀上下約 0.17，
是上臂長（0.12）的 1.4 倍，超過預設做法（`counting/set_bounds.py`）的 0.5 個上臂長，分不出是蹲起還是彎腰拿放東西。

## 只提醒、不判定的項目（`unobservable`）

五個都是現有的代號（深蹲、划船用過），沒有新造。

| 代號 | 為什麼看不到 |
|---|---|
| `knee_valgus_from_side` | 側拍看不出膝蓋往內夾。弓箭步沒有正面拍的規則 |
| `heel_lift` | 前腳腳跟有沒有離地，骨架點沒有腳跟（後腳腳跟本來就會離地） |
| `toe_alignment` | 沒有腳尖點，看不出腳尖朝哪 |
| `spine_flexion` | 沒有脊椎點。ACE 94 的「背保持平」判不了 |
| `torso_rotation` | 側拍看不出上身繞自己的軸轉 |

Verifier C2（看不到的項目）用 `verifier/checks/c2_unobservable.py` 的關鍵字表比對句子：

- `heel_lift`、`toe_alignment`、`spine_flexion` 原本就有中英文關鍵字。
- `torso_rotation` 原本不在表上，C2 退回用英文片語「torso rotation」比對，中文「轉身」「扭轉」擋不到。這個 PR 補上
  rotate／rotating／rotation／twist／twisting、旋轉／扭轉／轉身／扭身（也會作用在划船，划船的提示句沒有這些字，測試 `test_rule_messages_avoid_their_own_unobservable_keywords`）。
- `knee_valgus_from_side` 在全域表故意沒有關鍵字（表上的註解，AC-36）：深蹲有正面判的 `knee_valgus`，給了關鍵字會把正面拍時講膝內夾的句子也擋掉。
  弓箭步只側拍、一定看不出膝內夾，所以關鍵字放在弓箭步自己的 `rules.json`（選填欄 `unobservable_keywords`，優先於全域表；ROY-785 PR5a 起
  `counting/rules.py` 的 `load_exercise` 會讀、會檢查型別）：valgus、cave／caves／caved／caving、knock-kneed、knees inward、collapse inward…，
  中文「內夾」「內扣」「膝外翻」。只作用在弓箭步：深蹲、高腳杯深蹲講膝內夾照樣不擋（測試 `test_c2_knee_valgus_keywords_are_the_lunges_own`）。
  ROY-785 PR5b-1 補審查實測擋不到的說法：fall／drift 配 inward（falling inward、drifting inward…）、knees fall in、knee collapsed 這類
  （collapse 一定配 knee／knees），中文「內倒」「膝往內」「膝蓋往內」「膝向內」「膝蓋向內」。取捨：不放單獨的「往內」和 collapse——
  「肚臍往內收」「Don't let your chest collapse forward」是弓箭步能講的正確句子，會被誤擋；所以「往內」要帶「膝」，collapse 要帶 knee。
  英文只寫 in 的說法也會誤擋（C2 是整個詞片語比對，不能排除後面接的字）：drift in／fall in 會吃到 "drifts in front of your ankle"
  （前膝太前，`front_knee_forward` 判得到）、"let your hips fall in line…"；單數 knee collapse 原形和 knee collapsing 會吃到
  "Don't let your back knee collapse onto the floor"、"Avoid your back knee collapsing onto the floor"（後膝控制下放）。
  所以 drift 只留 inward；fall in 只留複數 knees 開頭（弓箭步只有一個前膝，複數不會是在講前膝太前）；單數 knee 配 collapse 只留描述毛病的
  collapses／collapsed／is collapsing。代價（擋不到，接受）：沒提膝、也沒有「內倒」的說法（例「腿往內飄」）；單數又沒寫 inward 的
  "Don't let your front knee fall in／drift in／collapse"、"Watch for knee collapse"。接受的理由：這些句子漏擋，教練只是多講一句側拍判不了的話；
  反過來誤擋，會把前膝太前、控制下放這類判得到的正確提示刪掉。還會誤擋的：描述後膝砸地的 "your back knee collapsed onto the floor"、
  "knees fall in line with…"——前者不是弓箭步判得到的規則，後者通常接 toes，本來就被 `toe_alignment` 擋
  （測試 `test_c2_does_not_block_correct_lunge_cues`）。

## 題目（沒有 `questions.json`）

這個動作沒有題庫：`gc://standards/questions/lunge` 回空清單（D4）。上傳流程的決策模型那站遇到空題庫標「跳過」（ROY-785 PR1），報告只用規則那一欄。

## 動作目錄、3D 示範、組間休息

- 還沒有 `catalog.json`：動作庫列成「即將推出」（`coming_soon`），沒有即時、上傳按鈕；卡片名稱用前端字串 `ex_lunge`（弓箭步／Lunge）。上架是 ROY-785 PR5。
- 還沒有 3D 示範動作檔：小人卡片寫「示範準備中」。
- 組間休息：`src/groundedcoach/store/rest_table.json` 的 `lunge` 是基本 90 秒（範圍 60–120 秒），提案值，依據 ACSM 2009（6–12 RM 組間 1–2 分鐘）：
  徒手，但多關節、大肌群，一次主要練前腿，同徒手深蹲取中間值。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`，順序和 `rules.json` 的 `form_checks` 一樣，`proposed_value` 等於 `rules.json` 的 `value`。
3 筆的 `calibrated` 都是 `null`，沒有 `by_backend`，所以每個姿勢後端的門檻都和 `rules.json` 一樣（測試 `test_calibration_is_only_a_record_and_changes_no_threshold`）。
改 `rules.json` 的 `rules_version` 或門檻時，這個檔要一起改，不然分析會報錯（`counting/calibration.py`）。

## 中文對照（規則 id 是全域的鍵）

規則 id 在 `verifier/templates.py` 的 `TOPIC_NAMES_ZH`、`CHECK_NAMES`，和前端 `lib/coach/zh.ts` 的 `ZH.rule` 都不分動作。兩個新 id 和現有的規則、看不到的項目都不撞名。

| 代號 | 報告裡的名字（`TOPIC_NAMES_ZH`） | 「做得好」的中性名稱（`CHECK_NAMES`） | 前端短名（`ZH.rule`） |
|---|---|---|---|
| `lunge_depth` | 弓箭步蹲得不夠低 | 弓箭步深度／lunge depth | 弓步蹲不夠低 |
| `trunk_lean`（沿用） | 上身前傾 | 上身角度／torso angle | 上身前傾太多 |
| `front_knee_forward` | 前膝太往前 | 前膝位置／front knee position | 前膝太往前 |

前端特徵名（`ZH.metric`／`EN.metric`）：`min_front_thigh_angle` 前腿大腿最低角度／lowest front-thigh angle、`front_shin_tilt_deg` 前腿小腿前傾角度／front shin forward lean。
計次值 `knee_angle_left`／`knee_angle_right`、五個 unobservable 的中英文名稱都已經有，沒有改。

前端 `lib/coach/joints.ts` 的 `FOCUS`（都用最低點那張關鍵幀）：`lunge_depth` 圈髖、膝，畫大腿；`trunk_lean` 圈肩、髖，畫軀幹；
`front_knee_forward` 圈膝、踝，畫小腿。前腿是哪條由後端判斷，前端不分左右、兩條腿都畫。

## 已知限制

- 門檻都還沒校正（X2），也還沒有真片：計次和規則只用合成關鍵點驗過。
- 規則的出處只有 ACE 一個機構（兩頁）；ACE 94 是往前跨步的弓箭步，不是原地弓箭步，要領（前腿大腿平行、小腿稍微前傾）兩者相同。
- 遠側那條腿被擋（MoveNet 側拍常見）時，前後腿分不出來，深度和前膝兩條都判不了（`low_confidence`）；上身前傾照判、計次用看得到的那條腿照數。
- 前腿判斷只比兩條小腿的傾角。合成資料裡最難分的組合（前腿大腿 40 度、前腿小腿 45 度）後腿小腿仍倒到約 65 度，分得出來；
  真片若淺蹲又前膝很往前、兩條小腿斜得差不多，可能認錯。
- 站起來時後膝彎在 150 度以下，那一下結束不了（見「放開門檻」）。
- 每一下的腿是「這一下裡最多幀選到的那條」（共用的 `RepCounter`）；`min_knee` 只是期中欄位，可能是後腿的膝角（後腿常常比前腿彎）。
