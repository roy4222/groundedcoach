# 啞鈴划船（`bent_over_row`）：規則、題目、出處

動作資料夾：`src/groundedcoach/exercises/bent_over_row/`（`rules.json`、`questions.json`、`features.py`、
`calibration.json`、`catalog.json`）。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
測試：`uv run pytest tests/exercises/test_bent_over_row.py -q`。

## 動作是什麼

俯身單手啞鈴划船：一手拿啞鈴，另一手（和同側膝蓋）撐在板凳上，或雙腳站著、膝蓋微彎；
從髖往前彎到上身接近水平，手臂從垂直往上拉到手肘比背高，再慢慢放下。

測試影片用 Mendeley 七動作資料集的 `back` 資料夾。ROY-609 已確認它就是划船
（`experiments/X0_mendeley/RESULT.md`「動作對照」，在 ROY-609 的分支 `roy-609-x0-mendeley-eval`，還沒合併進 main：
資料集說明原文 "bent-over dumbbell row (back)"）。授權 CC BY 4.0，DOI `10.17632/kgbb3yn47p.3`；影片不進 repo。
這次看過的幾支（subject_003 好、壞的側拍）是**站姿、兩手各拿一個啞鈴一起拉**，和出處的單手划船不同；
兩手都彎時計次取比較彎的那隻（見「計次」），四條規則一樣適用。

## 出處

2026-12-11 在 fenris-isaac 用 `curl` 取回三頁，都回 HTTP 200。引文照原文。

| 代號 | 來源 | 器材 | 網址 |
|---|---|---|---|
| ACE 12 | ACE：Bent-over Row（票上的參考連結） | 槓鈴 | https://www.acefitness.org/resources/everyone/exercise-library/12/bent-over-row/ |
| ACE 126 | ACE：Single-arm Row | 板凳、啞鈴 | https://www.acefitness.org/resources/everyone/exercise-library/126/single-arm-row/ |
| NFPT | NFPT（National Federation of Professional Trainers）：Proper Form for a One-Arm Dumbbell Row | 啞鈴 | https://nfpt.com/proper-form-for-a-one-arm-dumbbell-row/ |

引文：

- ACE 12："bend forward at the hips, and keep the back straight with a slight bend in the knees."
  "keep the back flat as the bar is pulled towards the belly button. Then slowly lower the bar to the starting position"
- ACE 126：Starting Position "Depress and retract your scapulae (pull your shoulders down and back) without arching
  your low back and maintain this shoulder position throughout the exercise."；Upward Movement "continue pulling the
  dumbbell upwards until you are unable to lift any further without rotating your torso. Avoid rotating your body or
  changing the position of your spine throughout the lift."
- NFPT：Proper Execution "Hinge at the hips so the torso is slightly above parallel to the floor"、
  "Pull the shoulders back and down away from the ears"、"Maintain the same stationary body position and do not use
  momentum."、"Continue pulling the dumbbell up until it touches the side of the outer chest or rib cage area. The
  elbow will be higher than the torso."；Common Errors "Rounding the back"、"Using momentum"、
  "Not using a full range of motion to perform the movement"、"Twisting the torso on the upward phase of the movement"、
  "Curling (flexing) the wrist on the way up."

### 出處缺口

- 票上原本只有 ACE 12，而且它是**槓鈴**版。補了 ACE 126（啞鈴、單手）和 NFPT（另一個機構、啞鈴、單手），
  所以不是「單一來源」：四條規則每條都有 ACE 和 NFPT 兩個機構的說法（見下表「另見」）。
- 三個出處都只講方向（要多彎、要拉多高、不要聳肩），沒有角度或距離。四條規則的門檻都是提案值
  （`value_status: proposed`），等 X2（ROY-610）用 Mendeley 資料校正。
- `docs/standards/README.md`「已知缺口」寫划船只有 ACE 一個來源：這張票不改那份（不在可改路徑），合併後請 D4 的負責人更新。

## 計次

計次角度是肘角（肩-肘-腕）。手臂垂下約 170 度，拉到頂約 70–100 度，先變小再變大，
所以 `counter.direction` 是 `down_then_up`、`features.py` 的 `CONCENTRIC` 是 `"decreasing"`，和彎舉一樣。
用的是 ROY-679 的計次引擎，沒改它。

| 設定 | 值 | 為什麼 |
|---|---|---|
| `enter_threshold` | 120 度 | 拉到頂那端。前臂垂直時肘角＝180－上臂往後抬的角度；上身前傾 70 度時，手肘和背齊平是 110 度。拉得不夠高（手肘在背下方幾度）也還數得到，交給 `short_pull` 判 |
| `exit_threshold` | 140 度 | 放下那端。手臂垂直約 170 度，但真影片 2D 量起來垂下時只有 150–165 度；原本 150 會讓幾下黏成一下（測試 `test_hanging_arm_that_reads_148_degrees_still_counts`） |
| `side_policy` | `min` | 和彎舉一樣：撐著或垂著的那隻手是直的，兩側都看得到時取彎的那隻＝拉的手。不用 `best`（信心高的那側）：拉的手在動、會被身體擋，信心常比不動的那隻低，會讀到直的手而數不到；拉到頂時信心掉 2 幀還會換讀直的手、把一下拆成兩下（測試 `test_pulling_arm_with_lower_confidence_still_counts`、`test_confidence_dip_at_the_top_does_not_split_a_rep`） |
| `min_frames_in_state` | 2 | 拉得快的人（約 1 秒一下）15 fps 下肘角低於 130 度只有 4–5 幀；3 的話 TOP→ATTEMPT、ATTEMPT→BOTTOM 各要 3 幀，會判成 `partial_range`（測試 `test_quick_pull_at_15_fps_still_counts`） |

其他（`min_rep_sec` 0.5、`max_rep_sec` 8、`conf_min` 0.3…）和彎舉、深蹲一樣。
`exit_threshold`、`min_frames_in_state` 是 12/11 照 Mendeley 真影片改的（Mac mini 驗收少算之後），每一項都有量得到的原因和
對應的合成測試，數字見「真影片抽查」；只看數得對不對，不看資料集的好壞標籤。`side_policy` 也試過 `best`：
40 支片裡 29 支數得和 `min` 一樣，其他 11 支差 1–4 下、兩邊各有多有少；`best` 又有上面說的拆成兩下的風險，所以維持 `min`。

已知限制：

- **拿啞鈴的手要靠近手機**。拉的手在遠側被身體擋住（信心低於 0.3）時，只看得到撐著或垂著的那隻手，一下都數不到
  （不會亂數；測試 `test_far_working_arm_counts_nothing_rather_than_guessing`）。目錄的拍攝提醒有寫。
- 撐著的那隻手如果一直彎在 140 度以下（例：手肘彎著撐在膝蓋上），`min` 會讀到它，放下時回不到 140 度，
  幾下會黏成一下。兩手一起拉（Mendeley）時遠側的手被擋、偶爾讀成 140 度上下，也是這個原因少算一兩下。
- 資料集的臉部馬賽克蓋到手臂的那幾下，肘角讀不準，會變成 `partial_range` 或 `low_confidence`（壞的側拍有 5 下）。
- 只拉到一半（肘角低於 130 度、但沒低於 120 度）的那一下記成 `partial_range`、不計入；規則照樣對它跑，
  所以 `flags` 是 `partial_range` 加 `short_pull`（測試 `test_half_pull_is_partial_range_and_short_pull`）。

## 規則（`rules.json`）

| 規則 | 量什麼（`features.py`） | 門檻 | 出處（另見） | 為什麼是這個值 |
|---|---|---|---|---|
| `torso_upright` 上身太直 | `trunk_tilt_median`：這一下肩-髖連線對垂直的角度（引擎的 `trunk_tilt`）取中位數 | < 45 度 | NFPT「上身略高於與地面平行」（ACE 12「從髖往前彎」） | 出處要接近水平（約 70 度以上）；取一半，留 2D 誤差和斜拍的空間：斜拍時軀幹的水平分量被壓扁，看起來更直，只會更嚴 |
| `trunk_swing` 擺動身體借力 | `trunk_swing_deg`：這一下軀幹角度的最大減最小（引擎算） | > 20 度 | NFPT「身體保持不動，不要用慣性」、常見錯誤「借力」（ACE 126「不要轉身或改變脊椎位置」） | 原本 15（彎舉 10，加上拉到頂時肩點會動）。Mendeley 抽查（train 組）：上身不動的 13 支（每支中位數 4–11.5 度）有 11 支的 p90 在 14 度以內，其他 2 支 16–18 度；有起伏的片中位數 13.5–63 度。15 落在雜訊裡，改 20。計次視窗從肘角最後一次高於 140 度那幀開始，量不到拉之前的起伏；門檻和雜訊是用同一個視窗量的。合成資料的上身從拉的一開始就抬，視窗只量到約六成，所以合成測試用 40 度 |
| `short_pull` 拉得不夠高 | `max_elbow_lift`：這一下手肘高出軀幹線（肩-髖連線）最多多少，以軀幹長為單位；正＝在背那側 | < 0 | NFPT「拉到啞鈴碰到胸側或肋骨，手肘會比軀幹高」、常見錯誤「幅度不完整」（ACE 126「拉到不轉身就拉不上去為止」） | 肩、髖點在身體厚度的中間，背面比這條線高；手肘連這條線都沒過，一定沒拉到「比軀幹高」 |
| `shrug` 聳肩 | `shrug_norm`：耳-肩沿軀幹方向的距離，比這一下開頭（前 3 幀中看得到的取中位數；都看不到就不判）少了多少，以軀幹長為單位 | > 0.25 | ACE 126「肩膀往下往後收，整組保持」（NFPT「肩膀往下往後、遠離耳朵」） | 出處沒有數字。原本估 0.08（肩到耳約 0.25–0.35 個軀幹長，明顯聳肩少約 1/4）。Mendeley 抽查量不出聳肩：好片每下中位數 0.13、壞片 0.10（好的還比較高），資料集的臉打了馬賽克、耳朵點是猜的。先提高到好片的 p90（0.22）和 p95（0.28）之間（0.25），只抓極端的：**中等的聳肩（0.10–0.15）抓不到**，好片仍約 8% 的下被標（雜訊）。PM 12/11 定：保留規則、0.25、維持 `proposed`，現在不改成只提醒；用沒打馬賽克的影片重定是另一張票（不在 X2）。只取沿軀幹的分量：拉到頂時肩膀往背收（和軀幹垂直）不算聳肩 |

「背在哪一側」：俯身時背朝上，所以取軀幹線兩個法向量中影像上朝上的那一個，人面向左或右都一樣
（測試 `test_elbow_lift_sign_follows_the_back`）。上身對垂直不到 20 度時分不出上下，`max_elbow_lift` 是 `null`，
這種情況由 `torso_upright` 處理。

### 正面、側面各能判哪幾條

| 規則 | 正面 | 側面 | 斜側面（`34`） | 原因 |
|---|---|---|---|---|
| 四條都是 | 不能 | 能 | 能 | 正面看，俯身的上身朝著鏡頭、長度被壓短，看起來是直的（硬判就會說「上身太直」）；手肘往後拉是朝遠離鏡頭的方向，高度看不出來 |

規則檔的 `applicable_views`（＝`required_view`）都是 `side`、`34`。正面拍的那一下：

- 計次照數，`flags` 是空的（規則不評，不是「做得好」）。
- Form Judge（ROY-606）只問可見性題，四題判斷題回 `judgeable: false`、`reason: "view_not_supported"`。
- Verifier 的 C3 對講到任何一條規則的句子回 `unobservable`（`view_unobservable`：「規則要求的視角不含這一場的視角」），
  報告只能寫「無法判斷」。報告的句子由 D6a（ROY-654）產生，這張票不改。

已知限制（視角判定）：視角只看「肩寬÷軀幹長」（`vision/view.py`）。俯身時軀幹在畫面上變短，
所以鏡頭從側面往正面轉超過約 40 度就會判成 `front`、整場不評（測試 `test_view_classifier_on_a_bent_over_torso`：
側拍 `side`、斜 30 度 `34`、斜 45 度就是 `front`）。這是偏保守的錯（不評，不是評錯）；目錄要使用者側身拍。

## 只提醒、不判定的項目

- **脊椎有沒有彎（拱背）**：2D 單鏡頭、17 個關鍵點沒有脊椎點，看不到（票上「不做什麼」）。
  不寫規則、不出題，列在 `unobservable`（`spine_flexion`、`lower_back_rounding`），Verifier 會擋講到「脊椎、下背、腰」的句子；
  目錄的要領裡只提醒「不要拱背」。
- **轉身**（NFPT 常見錯誤、ACE 126）：側拍看不出身體繞自己的軸轉，列在 `unobservable`（`torso_rotation`），目錄只提醒。
- 其他 `unobservable`：`wrist_flexion`（NFPT 常見錯誤「手腕往上捲」，看不清楚）、`grip_type`、
  `scapular_elevation_detail`（肩胛的細節；`shrug` 量的是肩關節整個往耳朵靠，不是肩胛骨怎麼動）、`load_kg`。
- 規則的說法避開這些關鍵字（例：不寫「彎腰」，寫「從髖往前彎」），測試 `test_rule_messages_do_not_hit_unobservable_words`。

## 題目（`questions.json`）

1 題可見性＋每條規則 1 題判斷（ROY-599：每個動作 1 題可見性＋3–5 題判斷）。
可見性題是「是非題、不對到規則」（PM 12/11 定）；判斷題都是單選、含 `cannot_tell`，出處和對到的規則相同，
第一個選項是「沒毛病」。

關鍵幀的角色照 D2a3（ROY-656）：`bottom` 是計次值最小的那一幀，划船是**手肘最彎、拉到頂**的那一刻；
`top` 是這一下結束、手臂垂下；`mid` 是出力那一段（往上拉）的中點，在 `bottom` 之前（拉起途中）。題目文字直接寫清楚是哪一刻，不只寫角色名。

| 題號 | 題型 | 對到的規則 | 看哪張關鍵幀 | 選項 |
|---|---|---|---|---|
| `row_side_visible` | 是非 | （可見性） | 全部 | 拉的那側的耳、肩、肘、髖都看得到（手和啞鈴被擋沒關係：判斷題用不到手腕） |
| `torso_upright` | 單選 | `torso_upright` | top（手臂垂下） | `near_parallel`、`about_45`、`upright`、`cannot_tell` |
| `trunk_swing` | 單選 | `trunk_swing` | bottom 和 top 比較 | `still`、`slight`、`swings`、`cannot_tell` |
| `short_pull` | 單選 | `short_pull` | bottom（拉到頂） | `above_back`、`level_with_back`、`below_back`、`cannot_tell` |
| `shrug` | 單選 | `shrug` | bottom 和 top 比較 | `stays_down`、`toward_ear`、`cannot_tell` |

可見性題適用三個角度（正面也問，才知道是不是根本沒拍到人）；判斷題只適用側面、斜側面。

## 動作目錄（`catalog.json`）

格式照 C1c（ROY-650）`catalog` 的一筆，D5c（ROY-689）讀它。

- 鏡頭：`views` 是 `side`、`34`；`must_include` 是頭和髖（腳不用入鏡）。提醒拿啞鈴的手靠近手機、正面拍判斷不了。
- 要領：照上面三個出處（撐板凳或站姿、從髖往前彎、肩膀往下往後、手肘貼身拉到比背高、上身不動、慢慢放下）；
  「不要轉身、不要拱背」只提醒。
- 常見錯誤：四條規則。
- 組間休息 90／75／60 秒（初／中／高）：三個出處都沒寫，先和彎舉（ROY-689）、高腳杯深蹲一樣。
- `motion_id`：`"bent_over_row"`，指向 3D 示範的動作檔 `motions/bent_over_row.json`（ROY-641 填上）。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`（PM 12/11 定，ROY-612 留言），順序和 `form_checks` 一樣。
還沒校正時 `calibrated` 是 `null`（X2 會在旁邊寫 `not_calibrated_reason`）。X2 校正後**只**把 `calibrated` 填成物件
（至少有數字 `value`；X2 另記 `value_status`、`n_train_reps`、`method`），**`rules.json` 不動**：門檻一直等於 `proposed_value`、
狀態一直是 `proposed`（PM 12/11 定，ROY-610 留言）。分析還不讀 `calibration.json`，要改用校正值得另開票。
格式和 `experiments/X2_rule_baseline/RESULT.md`「`calibration.json`」、高腳杯深蹲一樣；測試 `test_calibration_record_matches_the_rules`、
`test_x2_fills_only_calibration_json` 檢查（校正值寫進 `rules.json` 會擋）。

12/11 照下面的 Mendeley 抽查改了兩條的提案值：`trunk_swing` 15 → 20、`shrug` 0.08 → 0.25（`rules_version` 0.1.0 → 0.2.0）。
照肩推 0.2.0 的做法（PM 12/11 同意）：真片驗收失敗後用資料定的新門檻寫進 `rules.json` 當新的提案值，仍是 `proposed`、
`calibrated` 仍是 `null`，正式校正還是 X2（ROY-610）。

## 真影片抽查與驗收（2026-12-11，fenris-isaac）

Mac mini 先照舊設定驗過（PR #39 @ `74b7bbe`，結果在 PR 和 ROY-614）：好的側拍數 12、人眼約 19；壞的側拍 0 下；
好片每下都標 `trunk_swing`；正面四條都回 `view_unobservable`、計次 16／16。之後在 fenris 改了三個計次設定和兩條門檻，再驗一次。

### 抽查：資料和原則

- Mendeley `back` 的側拍，subject 001–022 的好、壞各一支（007、013 沒跑），共 40 支。姿勢模型 MoveNet Thunder（`115T`），
  每支跑一次存關鍵點，改設定時用同一份 `frame_features`、`RepCounter`、`rep_features` 離線重算。
- 定門檻只看 X0 `videos.csv` 的 train 組（有計入的：15 支好片 194 下、15 支壞片 170 下）；驗收片（subject_003）在 test 組。
- **只照量測雜訊改門檻，不照資料集的好壞標籤改標準。** Mendeley 的「好」不等於出處的標準：subject_004 好的側拍上身幾乎直立
  （每下中位數約 16 度），照 NFPT 是上身太直；subject_003 好的側拍每拉一下上身抬起約 30 度（縮圖貼在 ROY-614），
  照 NFPT 是借力。

| 規則 | 門檻（舊 → 新） | 好片被標的下（舊 → 新） | 壞片被標的下（舊 → 新） | 說明 |
|---|---|---|---|---|
| `trunk_swing` | 15 → 20 | 35% → 23% | 55% → 43% | 上身不動的 13 支有 11 支 p90 在 14 度以內，15 是雜訊；有起伏的片中位數 13.5–63 度 |
| `shrug` | 0.08 → 0.25 | 78% → 8% | 63% → 2% | 好片比壞片高，量不出聳肩（耳朵被馬賽克蓋住）；只留極端值 |
| `torso_upright` | 45（不變） | 52% | 55% | 好壞差不多：資料集的好壞不是看上身角度。門檻照出處 |
| `short_pull` | 0（不變） | 13% | 29% | 分得開，不改 |

PM 12/11 定：不照資料集的「好」標籤放寬，規則照出處，門檻只照量測雜訊調；標籤和規則不一致的片另列在下面。

### 資料集標籤和規則不一致的片

全部 40 支側拍（含 test 組）、用現在的設定；只列計入 5 下以上的片。「看過縮圖」的是逐格看過，其他支只有數字。

| 片 | 組 | 計入 | 被標的規則（下數，每下特徵的中位數） | 原因 |
|---|---|---|---|---|
| subject_002 好 | train | 9 | `trunk_swing` 9/9（37.6 度） | 上身每下起伏大，照 NFPT 是借力 |
| subject_003 好（驗收片） | test | 17 | `trunk_swing` 17/17（32.4 度） | 看過縮圖：每拉一下上身從 74–90 度抬到 49–55 度 |
| subject_004 好 | test | 14 | `torso_upright` 14/14（15.9 度）、`short_pull` 9/14 | 看過縮圖：上身幾乎直立，照 NFPT 不夠彎；直立時手肘也不會比背高 |
| subject_005 好 | test | 14 | `torso_upright` 14/14（39.0 度） | 上身前傾不到 45 度 |
| subject_006 好 | train | 20 | `short_pull` 20/20（-0.10） | 看過縮圖：拉到頂時手肘約和軀幹線齊平、沒有比背高 |
| subject_008 好 | train | 11 | `torso_upright` 11/11（31.0 度）、`trunk_swing` 11/11（29.3 度） | 上身前傾不到 45 度，每下又起伏 |
| subject_009 好 | train | 13 | `torso_upright` 11/13（41.9 度） | 上身前傾不到 45 度 |
| subject_010 好 | train | 17 | `torso_upright` 14/17（39.9 度） | 同上 |
| subject_014 好 | train | 13 | `torso_upright` 13/13（33.3 度） | 同上 |
| subject_015 好 | train | 8 | `torso_upright` 8/8（29.0 度） | 同上 |
| subject_016 好 | train | 12 | `torso_upright` 12/12（37.3 度） | 同上 |
| subject_017 好 | train | 23 | `torso_upright` 23/23（36.0 度） | 同上 |
| subject_019 壞 | train | 9 | 只有 4/9 下有規則 | 資料集沒寫壞在哪；四條規則量到的都不明顯 |
| subject_020 壞 | train | 12 | 只有 1/12 下有規則 | 同上 |

`torso_upright` 那幾支：Mendeley 的「好」包含上身前傾 30–45 度的划船，NFPT 要「略高於與地面平行」（約 70 度以上），門檻 45 已經取一半。
沒逐支看縮圖的，也可能有一部分是斜拍讓上身看起來比較直（見「正面、側面各能判哪幾條」）。

### 驗收片

挑法：X0 清單裡 `mean_kp_conf` ≥ 0.5、沒被排除（低信心、內容重複）、**人眼數得出來**、編號最小。

- 好的側拍：`back/good/side/subject_003_back_good_side.mp4`（0.599，和 Mac mini 同一支）。
  （`mean_kp_conf` 是 fenris 跑出來的值，和 Mac mini 用的 X0 數字相同。）
- 壞的側拍：`subject_001_back_bad_side`（0.541）整段被臉部馬賽克蓋住手臂、人眼數不出（Mac mini 和這裡都看過）；
  `subject_002` 0.458 不到 0.5；所以用 `back/bad/side/subject_003_back_bad_side.mp4`（0.576）。
- 正面：`back/good/front/subject_001_back_good_front.mp4`（0.709，和 Mac mini 同一支）。

人眼計次：裁到人、每秒 5 格排縮圖，數「啞鈴拉到身體旁」幾次。

| 片 | 程式計入 | 沒計入 | 人眼 | 規則 |
|---|---|---|---|---|
| 好、側 | 17 | `partial_range` 2、`low_confidence` 1 | 約 19 | 17 下都有 `trunk_swing`（每下 24–44 度，上身真的有起伏：手臂垂下時對垂直 74–90 度、拉到頂 49–55 度，縮圖在 ROY-614）、2 下 `shrug` |
| 壞、側 | 21 | `partial_range` 3（3–6 秒）、`low_confidence` 2（12、15 秒）：都在馬賽克蓋到手臂的時段 | 26 下完整（片尾 30.7 秒的第 27 下沒放下片就結束） | 21 下裡 20 下有規則：`trunk_swing` 20、`short_pull` 3、`shrug` 1 |
| 好、正 | 17 | 0 | 16，加上開頭拿啞鈴那一下＝17 | 每下 `flags` 空；Verifier 四條都回 `view_unobservable` |

正面那支每下的 `trunk_tilt_median` 只有 2–6 度（俯身的上身朝著鏡頭、被壓短）：硬判就會每下都說「上身太直」，所以正面不評。

好的側拍在舊規則（0.1.0）：Mac mini 數到 12 下，fenris 用同一份舊規則跑 `gc analyze` 是 15 下（另 1 下 `partial_range`）。
程式和規則一樣，差在兩台的姿勢模型輸出。新設定請 Mac mini 也跑一次下面的 slow 測試。

### 怎麼重跑

```bash
export GC_MENDELEY_DIR="<含 back/ 的資料夾>"   # 例：~/gc-public-data/mendeley/extracted/Dataset Exercise Quality-wise
export GC_POSE_BACKEND=movenet GC_MOVENET_VARIANT=thunder GC_MODEL_DIR="<放 115T/ 的資料夾>"
uv run pytest tests/exercises/test_bent_over_row.py -q -s -k mendeley
```

三支一支一支跑（fenris 約 70 秒）。`-s` 會印每下的 `rep_features`（四條規則看的值）和正面那支的 Verifier 輸出。
沒設 `GC_MENDELEY_DIR`、找不到片、或沒有姿勢模型就 skip。資料集只讀，不改、不進 repo。

要自己看 session 或排縮圖：

```bash
D="${GC_MENDELEY_DIR:-$HOME/gc-mendeley/extracted/Dataset Exercise Quality-wise}/back"
for v in good/side/subject_003_back_good_side bad/side/subject_003_back_bad_side good/front/subject_001_back_good_front; do
  uv run gc analyze "$D/$v.mp4" --exercise bent_over_row
  ffmpeg -loglevel error -i "$D/$v.mp4" -vf "fps=2,scale=160:-1,tile=8x8" -frames:v 1 "/tmp/$(basename "$v")_sheet.png"
done
```

D6a（ROY-654）合併後，再用它產生的報告句子當正面「無法判斷」的原文附上（它的樣板是「{topic}要{views}視角，這支影片是{view}。」）。
真影片數不對、或壞的那支一條都沒觸發：照實記下，回報到 ROY-614。
