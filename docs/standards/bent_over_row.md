# 啞鈴划船（`bent_over_row`）：規則、題目、出處

動作資料夾：`src/groundedcoach/exercises/bent_over_row/`（`rules.json`、`questions.json`、`features.py`、
`calibration.json`、`catalog.json`）。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
測試：`uv run pytest tests/exercises/test_bent_over_row.py -q`。

## 動作是什麼

俯身單手啞鈴划船：一手拿啞鈴，另一手（和同側膝蓋）撐在板凳上，或雙腳站著、膝蓋微彎；
從髖往前彎到上身接近水平，手臂從垂直往上拉到手肘比背高，再慢慢放下。

測試影片用 Mendeley 七動作資料集的 `back` 資料夾。ROY-609 已確認它就是划船
（`experiments/X0_mendeley/RESULT.md`「動作對照」：資料集說明原文 "bent-over dumbbell row (back)"；
抽 subject_001 good/side 四幀目視：彎腰、單手往上拉）。授權 CC BY 4.0，DOI `10.17632/kgbb3yn47p.3`；
影片不進 repo。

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
| `exit_threshold` | 150 度 | 放下那端：手臂垂直約 170 度，留 20 度給關鍵點誤差 |
| `side_policy` | `min` | 和彎舉一樣：撐著或垂著的那隻手是直的，兩側都看得到時取彎的那隻＝拉的手。不用 `best`（信心高的那側）：拉的手在動、會被身體擋，信心常比不動的那隻低，會讀到直的手而一下都數不到 |

其他（`min_frames_in_state` 3、`min_rep_sec` 0.5、`max_rep_sec` 8、`conf_min` 0.3…）和彎舉、深蹲一樣。
門檻是照幾何推的，**沒有**用真影片調過；真影片數不對時，先回報再改，不能為了湊次數改門檻。

已知限制：

- **拿啞鈴的手要靠近手機**。拉的手在遠側被身體擋住（信心低於 0.3）時，只看得到撐著或垂著的那隻手，一下都數不到
  （不會亂數；測試 `test_far_working_arm_counts_nothing_rather_than_guessing`）。目錄的拍攝提醒有寫。
- 撐著的那隻手如果一直彎在 150 度以下（例：手肘彎著撐在膝蓋上），`min` 會讀到它，放下時回不到 150 度，
  幾下會黏成一下（少數）。真影片驗收時要看這點。
- 只拉到一半（肘角沒低於 120 度）的那一下記成 `partial_range`、不計入；規則照樣對它跑，
  所以 `flags` 是 `partial_range` 加 `short_pull`（測試 `test_half_pull_is_partial_range_and_short_pull`）。

## 規則（`rules.json`）

| 規則 | 量什麼（`features.py`） | 門檻 | 出處（另見） | 為什麼是這個值 |
|---|---|---|---|---|
| `torso_upright` 上身太直 | `trunk_tilt_median`：這一下肩-髖連線對垂直的角度（引擎的 `trunk_tilt`）取中位數 | < 45 度 | NFPT「上身略高於與地面平行」（ACE 12「從髖往前彎」） | 出處要接近水平（約 70 度以上）；取一半，留 2D 誤差和斜拍的空間：斜拍時軀幹的水平分量被壓扁，看起來更直，只會更嚴 |
| `trunk_swing` 擺動身體借力 | `trunk_swing_deg`：這一下軀幹角度的最大減最小（引擎算） | > 15 度 | NFPT「身體保持不動，不要用慣性」、常見錯誤「借力」（ACE 126「不要轉身或改變脊椎位置」） | 彎舉用 10 度；划船拉到頂時肩膀會往背收，肩點會動幾度，多留 5 度 |
| `short_pull` 拉得不夠高 | `max_elbow_lift`：這一下手肘高出軀幹線（肩-髖連線）最多多少，以軀幹長為單位；正＝在背那側 | < 0 | NFPT「拉到啞鈴碰到胸側或肋骨，手肘會比軀幹高」、常見錯誤「幅度不完整」（ACE 126「拉到不轉身就拉不上去為止」） | 肩、髖點在身體厚度的中間，背面比這條線高；手肘連這條線都沒過，一定沒拉到「比軀幹高」 |
| `shrug` 聳肩 | `shrug_norm`：耳-肩沿軀幹方向的距離，比這一下開頭（前 3 幀中看得到的取中位數；都看不到就不判）少了多少，以軀幹長為單位 | > 0.08 | ACE 126「肩膀往下往後收，整組保持」（NFPT「肩膀往下往後、遠離耳朵」） | 出處沒有數字，這是估計：成人肩關節到耳約 0.25–0.35 個軀幹長，明顯聳肩會少掉約 1/4（約 0.08）。只取沿軀幹的分量：拉到頂時肩膀往背收（和軀幹垂直）不算聳肩 |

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
`top` 是這一下結束、手臂垂下；`mid` 在兩者之間（放下途中）。題目文字直接寫清楚是哪一刻，不只寫角色名。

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
- `motion_id`：3D 示範動作不在這張票（D 區塊、ROY-641），先填 `null`。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`（PM 12/11 定，ROY-612 留言）。還沒校正時 `calibrated` 是 `null`、
`rules.json` 的門檻等於 `proposed_value`。X2 校正後把 `calibrated` 填成物件（至少有 `value`），
同時把 `rules.json` 的 `value` 改成它、`value_status` 改成 `calibrated`。測試 `test_calibration_record_matches_the_rules` 檢查兩邊一致。

## 真影片驗收（還沒做：要在有 Mendeley 資料和姿勢模型的機器跑）

寫程式的 fenris-isaac 沒有影片和姿勢模型，這張票的測試只用合成關鍵點。合成的不算驗收證據；
下面要在桌機（Mendeley 在 `~/gc-mendeley/extracted/`）或 Mac mini 跑。

挑影片：`back/good/side`、`back/bad/side` 各一支，`back/good/front` 一支。避開 X0 列的低信心片
（`subject_001_back_good_side` 0.266、`subject_007_back_bad_side` 0.283）和內容重複的片（subject_019／020／023 的 `back`）；
其他人的 `mean_kp_conf` 看 X0 的 `videos.csv`，挑 ≥ 0.5 的。

```bash
D="$HOME/gc-mendeley/extracted/Dataset Exercise Quality-wise/back"
GOOD="$D/good/side/subject_<編號>_back_good_side.mp4"
BAD="$D/bad/side/subject_<編號>_back_bad_side.mp4"
FRONT="$D/good/front/subject_<編號>_back_good_front.mp4"
for v in "$GOOD" "$BAD" "$FRONT"; do uv run gc analyze "$v" --exercise bent_over_row; done
# 人工數：每 0.5 秒抽一格排成縮圖表，數「手臂垂下 → 拉起 → 垂下」幾次
for v in "$GOOD" "$BAD" "$FRONT"; do
  ffmpeg -loglevel error -i "$v" -vf "fps=2,scale=160:-1,tile=8x8" -frames:v 1 "/tmp/$(basename "$v" .mp4)_sheet.png"
done
```

每支要記：`reps_counted`（`gc analyze` 第一行印的；同一行有 `view=`）、看縮圖數到幾下、旁邊 csv 的每下 `min_elbow`、`trunk_swing_deg`、`view`、`flags`。
做得不好的那支至少要有一下的 `flags` 有規則 id。正面那支要附「無法判斷」的輸出原文：
`dominant_view` 是 `front`、每下 `flags` 是空的，再對那支的 session 跑：

```bash
uv run python - "<正面那支的 session json 路徑>" <<'PY'
import json, sys
from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.rules import load_exercise
from groundedcoach.verifier.outcome import REASON_CODES, to_status
from groundedcoach.verifier.rules_verifier import verify_claim
s = json.load(open(sys.argv[1], encoding="utf-8"))
rules = load_exercise("bent_over_row", EXERCISES_DIR)
for fc in rules.form_checks:
    v = verify_claim({"id": fc["id"], "type": "form", "rule_id": fc["id"], "text": fc["message"]["zh"]}, s, rules)
    code = to_status(v).reason_code
    print(fc["id"], v.verdict, v.detail, code, REASON_CODES.get(code))
PY
```

每條都要印 `unobservable … required side/34, got front view_unobservable 規則要求的視角不含這一場的視角`。
D6a（ROY-654）合併後，再用它產生的報告句子當原文附上（它的樣板是「{topic}要{views}視角，這支影片是{view}。」）。
真影片數不對、或壞的那支一條都沒觸發：照實記下，不改門檻湊數字，回報到 ROY-614。
