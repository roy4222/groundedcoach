# 彎舉題庫（X5，ROY-608）

題目：`src/groundedcoach/exercises/bicep_curl/questions.json`（`questions_version` 1.0.0）。
格式照 [README.md](README.md)（D4）；這份寫每一題為什麼這樣問、對到哪條規則、出處是哪一句。
實際問模型的結果和改過的措辭：`experiments/X5_questions/RESULT.md`。

## 怎麼問

- 一次問「一下」的 3 張關鍵幀（ROY-656）：bottom（彎到最緊）、mid（上升中段）、top（回到起點）。
  照時間排好再送，題目對這一下整體回答。
- Form Judge（ROY-606）的規則：可見性題（是非題、不對到規則；PM 12/11 定）每次都問，
  「是」的機率低於 0.5，整下不可判。判斷題選中的選項機率 ≥ 0.7 才算數，不到就是 `cannot_tell`。
  這些門檻都是提案值，X1b 校正。
- 這一下的拍攝角度不在題目的 `applicable_views` 裡，就不問這題。
- 題目和選項用英文寫（送給模型的文字）；這份文件是中文說明。

## 題目

| 題號 | 類型 | 問什麼 | 選項 | 對到規則 | 角度 |
|---|---|---|---|---|---|
| `whole_body_in_frame` | 單選 | 每張圖頭和兩腳都在畫面裡嗎 | `in_frame`、`cut_off`、`cannot_tell` | 無（拍攝提醒） | 全部 |
| `arm_visible` | 是非 | 離鏡頭近的那隻出力手：肩、肘、腕和同側髖，每張圖都看得到嗎 | `true`、`false` | 無（可見性題） | 全部 |
| `upper_arm_swing` | 單選 | 手肘有沒有離開身體側邊（往前、往上或往後） | `none`、`slight`、`large`、`cannot_tell` | `upper_arm_swing` | 側面、3/4 |
| `torso_swing` | 單選 | 有沒有後仰或晃身體借力 | `none`、`slight`、`large`、`cannot_tell` | `trunk_swing` | 側面、3/4 |
| `top_range` | 單選 | 啞鈴最高的那張：舉到多高 | `full`、`partial`、`cannot_tell` | 無（幅度，記錄用） | 全部 |
| `elbow_flare` | 單選 | 從正面看，手肘有沒有往外飄 | `none`、`slight`、`large`、`cannot_tell` | `elbow_flare` | 正面 |

選項代號都是不帶位置意思的英文；每題單選都有 `cannot_tell`。不用等級題（等級題沒有「看不出來」可選）。
這幾條約定由 `tests/standards/test_bicep_curl_questions.py` 檢查。

### 每一題

**`whole_body_in_frame`**：拍攝提醒，不判動作。寫成單選而不是是非題：照 12/11 的認法，
是非題＋不對到規則就是可見性題，會讓整下不可判；彎舉的規則用不到腳，頭腳沒入鏡的近拍影片照樣能判。
PM 12/11 代 Boss 同意（ROY-608 留言）：拍攝提醒題寫成單選、不對到規則。

**`arm_visible`**：唯一的可見性題。比票上的草案多兩件事：
(1) 加上同側髖：三條判斷規則的 `required_joints` 都有 `hip`，看不到髖就算不出上臂和軀幹的角度；
(2) 指定「離鏡頭近的那隻」：側面拍時遠的那隻手一定被身體擋住，「出力那隻手」會被讀成兩隻手。
12/10 用臨時題目問近拍影片，三家答 0.35、0.34、0.71，分歧最大。

**`upper_arm_swing`**：對到規則 `upper_arm_swing`（上臂和軀幹夾角的變化範圍 > 35 度，不分方向）。
`large` 寫的就是 35 度以上，題目也寫明往前、往上、往後都算，所以規則觸發 ⇔ 模型答 `large`，Verifier 可以直接對照。

**`torso_swing`**：對到規則 `trunk_swing`（軀幹角度 > 10 度，或肩膀位移 > 0.10）。
選項裡的 10 度是規則的提案值，不是出處給的；出處只說不要讓身體的慣性主導。各姿勢後端的門檻見 `calibration.json` 的 `by_backend`（ROY-714）。

**`top_range`**：沒有對應的規則，只記錄（PM 12/11 代 Boss 同意）。Pose Trainer 把「上臂和前臂的最小夾角沒低於 70 度」當成沒舉到頂；
計次的 `enter_threshold` 也是 70 度，所以有算進去的那一下照理已經舉到頂。
`full`、`partial` 用同一條線分：夾角低於約 70 度是 `full`，一直高於約 70 度是 `partial`，中間沒有空檔。
模型對算進去的一下答 `partial`，就是規則和模型不一致的例子，值得看。
比草案多寫「看啞鈴最高的那張」和具體的標準：12/10 近拍影片上三家答案不一致（沒到頂 0.52，到頂 0.66、0.93）。

**`elbow_flare`**：對到規則 `elbow_flare`，規則只在正面適用，題目也只在正面問。

**下放速度（規則 `eccentric_fast`）不出題**：3 張靜態圖看不出速度，交給規則算（票的「不做什麼」）。

## 出處

2026-12-11 讀（網頁版全文），每題的 `source_read_at` 都是這一天。

| 題號 | 出處 | 引用的那一句 |
|---|---|---|
| `whole_body_in_frame`、`arm_visible` | Pose Trainer（arXiv 2006.11718）4.2 節 | "the user only needs to make sure that their body is visible" |
| `upper_arm_swing` | Pose Trainer 5.1 節 | "If the range between upper arm and torso angle is above 35 degrees, we flag this as too much shoulder rotation." |
| `top_range` | Pose Trainer 5.1 節 | "If the minimum angle between upper arm and forearm is above 70 degrees, this is flagged as not curling the weight all the way up." |
| `torso_swing` | NASM Barbell Bicep Curl，常見錯誤 | "Using excessive weight that compromises form or allows body momentum to dominate." |
| `elbow_flare` | ACE 4 Upper-body Movements for Beginners，biceps curl | "Keep your elbows close to the sides of your body throughout the movement" |

網址：Pose Trainer <https://arxiv.org/abs/2006.11718>（全文 <https://arxiv.org/html/2006.11718v1>）；
NASM <https://www.nasm.org/resource-center/exercise-library/barbell-bicep-curl>；
ACE <https://www.acefitness.org/resources/everyone/blog/5241/4-upper-body-movements-for-beginners/>。

其他可以佐證、但沒放進 `source` 的句子：

- NASM 的 FAQ："Keep your elbows positioned at your sides throughout the entire movement, avoiding drift forward or outward."（上臂前甩、手肘外飄都適用）
- ACE："bend the elbows and lift the dumbbells toward your shoulders"（舉到頂）
- Pose Trainer 4.5 節：彎舉是從側面拍的（"the bicep curl exercise is recorded from the side of the body"）。

缺口：

- NASM 是槓鈴版，不是啞鈴。
- 軀幹晃動沒有任何出處給數字；10 度是規則的提案值。
- Pose Trainer 的門檻來自作者自己的少量影片（彎舉 16 支）。

## 措辭怎麼來的

「改前」是票上的題目草案。12/10 23:08 用 Boss 近拍影片實測的 5 題，英文原文沒有存進 repo（ROY-599 只記了機率）。

| 題號 | 改前（票上的草案） | 1.0.0 | 為什麼改 |
|---|---|---|---|
| `whole_body_in_frame` | 頭和腳都在畫面裡嗎（是非） | 單選 `in_frame`／`cut_off`／`cannot_tell`，每張圖都要 | 不讓它變成可見性題；見上面 |
| `arm_visible` | 出力那隻手的肩、肘、腕都看得到嗎 | 離鏡頭近的那隻、加同側髖、每張圖 | 近拍影片三家分歧（0.35／0.34／0.71）；規則要髖 |
| `upper_arm_swing` | 上臂往前甩了多少（單選 4 項） | 看手肘有沒有離開身體側邊，往前、往上、往後都算；`large` 寫 35 度 | 對齊規則：規則量的是變化範圍，不分方向 |
| `torso_swing` | 身體有沒有後仰或晃動借力（單選 4 項） | 同義；`large` 寫 10 度 | 對齊規則 |
| `top_range` | 有沒有舉到頂（單選 3 項） | 指定看啞鈴最高的那張；`full`、`partial` 都用 70 度分 | 近拍影片三家不一致 |
| `elbow_flare` | 手肘有沒有外飄（只在正面問） | 同義，選項寫明 | — |

另一份有原文的舊題目是 X1a（12/10 22:41，一張圖、4 題，`experiments/X1a_decision_probe/run.py` 的 `QUESTIONS`）。
和 1.0.0 的差別：X1a 的「看不出來」叫 `unclear`，這裡統一叫 `cannot_tell`（和 Form Judge 一致）；
X1a 的軀幹題是是非題（`torso_lean_back`），這裡改成單選，才有「看不出來」可選；
X1a 的整體評分題（`form_score`，等級題）不收：它不對到任何規則，也沒有「看不出來」。

用影片實測之後再改的措辭，記在 `experiments/X5_questions/RESULT.md`。
