# 站姿啞鈴肩推（`shoulder_press`）

動作資料夾：`src/groundedcoach/exercises/shoulder_press/`（`rules.json`、`questions.json`、
`features.py`、`catalog.json`）。測試：`tests/exercises/test_shoulder_press.py`。

## 動作是什麼

站著，兩手各拿一個啞鈴，從肩膀高度一起往上推到手臂伸直，再慢慢放回肩膀高度。

測試影片用 Mendeley 資料集的 `shoulder` 資料夾。ROY-609 已確認它是**站姿**啞鈴肩推：
資料集說明原文寫 "standing dumbbell shoulder press"，並抽 `subject_001` good/front 四幀目視
（雙手啞鈴推過頭）。影片 810×1440 直式、15 fps，正面、側面、斜側面（diagonal）各一支。
授權 CC BY 4.0，DOI `10.17632/kgbb3yn47p.3`；影片不進 repo。

## 出處

2026-12-11 用 `curl` 取回，都回 HTTP 200。引文照原文。

| 代號 | 來源 | 站姿／坐姿 | 器材 | 網址 |
|---|---|---|---|---|
| ACE 45 | ACE：Seated Overhead Press | 坐姿 | 啞鈴 | https://www.acefitness.org/resources/everyone/exercise-library/45/seated-overhead-press/ |
| ACE 71 | ACE：Standing Shoulder Press | 站姿 | 槓鈴 | https://www.acefitness.org/resources/everyone/exercise-library/71/standing-shoulder-press/ |
| NHS | Wrightington, Wigan and Leigh NHS 衛教單 "Shoulder Exercises Level 3"，第 5 項 Shoulder Press | 站姿 | 手持重物（啞鈴或水瓶） | https://www.wwl.nhs.uk/media/.leaflets/65782839b9f209.72421315.pdf |
| ACE 186 | ACE：Seated Shoulder Press（D4 出處總表列的那一頁） | 坐姿 | 器械 | https://www.acefitness.org/resources/everyone/exercise-library/186/seated-shoulder-press/ |

引文：

- ACE 45（Step 2）："press the dumbbells overhead in unison until your elbows are fully extended
  without any arching in your low back." "For more comfort through the range-of-motion keep your
  elbows pointed in front of you."（Step 3）"slowly lower the dumbbells in a controlled manner"
- ACE 71："Step back, keeping the back straight and tall and press the barbell directly overhead."
- NHS："Stand tall. Hold weights at shoulder height with your elbows pointing to the sides."
  "Press the weights up to straight arms. Return to the starting position in a controlled manner."
  "Keep abdominals tight to avoid excessively extending your lower back."
- ACE 186："Continue pressing until your elbows are fully extended, but not locked."
  "avoid arching your back throughout the exercise"

### 出處缺口

- ACE 沒有「站姿＋啞鈴」的頁面：ACE 45 是坐姿啞鈴，ACE 71 是站姿槓鈴，ACE 186 是坐姿器械。
  站姿啞鈴由 NHS 那份衛教單補上。
- 推到伸直、身體不後仰：ACE 與 NHS 兩個機構都有寫。
- 兩手一起推（ACE 45 的 "in unison"）、推到正上方（ACE 71 的 "directly overhead"）：
  **單一來源（ACE）**，NHS 沒寫。
- 四條規則的門檻都是提案值（`value_status: proposed`）。出處只寫「要伸直」「不要後仰」，
  沒有給角度；0.2.0 的數字是用 Mendeley 的 train 受試者定的，只照量測誤差調、不照資料集的好壞標籤放寬
  （見下面「門檻怎麼定」「門檻和量測誤差」），正式校正留給 X2。

## 計次（0.2.0）

計次看 `arm_raise`：肩→肘連線和「正下方」的夾角。手垂著約 0 度，上臂水平 90 度，朝正上方 180 度。
推起時變大，所以 `counter.direction` 是 `up_then_down`、`features.py` 的 `CONCENTRIC` 是
`"increasing"`。用的是 ROY-679 的計次引擎，沒改它。

| 設定 | 值 | 為什麼 |
|---|---|---|
| `feature` | `arm_raise` | 見下面「為什麼不用肘角」 |
| `enter_threshold` | 105 度 | 推起那端：手肘高過肩膀 15 度以上 |
| `exit_threshold` | 95 度 | 放下那端：手肘回到肩膀高度左右（NHS：啞鈴在肩膀高度開始、回到開始的位置） |
| `side_policy` | `min` | 取看得到的手裡比較低的那隻：看得到的手都要過肩才算推起（一隻手看不到時只看另一隻） |
| `COUNTER_JOINTS` | 肩、肘 | 不用手腕：推到頂時手腕常出畫面 |

其他（`min_frames_in_state` 3、`min_rep_sec` 0.5、`max_rep_sec` 8、`conf_min` 0.3…）和彎舉、深蹲一樣。

### 為什麼不用肘角（0.1.0 的做法，真片 FAIL）

Mac mini 用 0.1.0 跑 Mendeley 真片：正面好片程式 1 下、驗收 session 看縮圖數 15 下（AI 判斷，不是人工標註），
那 1 下還是拿啞鈴。原因有兩個：

- 彎腰拿啞鈴、手垂著時，肘角也接近 180 度，被當成推到頂。上臂角這時約 0 度。
- 推到頂時啞鈴常出畫面上緣。模型把手腕放在畫面外（相對座標 y < 0），肘角只到 115–135 度，
  從沒過 145。手肘幾乎不會出畫面。

### 門檻怎麼定（不是改門檻湊次數）

1. **分資料**：照 X0 清單的 `split` 欄分受試者。train 17 人、test 8 人。受試者 1 是 Mac 驗收挑到的，
   雖然在 train，也**不拿來定門檻**。內容完全相同的檔案（3 組，受試者 16、23）不用。
2. **只看 train**：每支片跑一次 MoveNet 115T，存下每幀骨架，再照 pipeline 的順序重播。
3. **計次門檻**：用不設門檻的方法（上臂角上下擺動超過 35 度就算一個高點或低點）找出每下的最高點、
   最低點。train 正面好片的最高點第 1 百分位 126 度，最低點第 99 百分位 89 度。95／105 落在
   這段中間，也剛好是「手肘在肩膀以下／以上」。比較過的組合（手腕高度、`best`、100–120 度）裡，
   `min`、105／95 在 train 正面好片的次數全對。
4. **規則門檻**：先看 train 好片裡「算數的那幾下」的分布，取第 99 百分位（`no_lockout` 取第 1 百分位）
   當起點；再由 Claude 看超過舊門檻的好片縮圖（AI 判斷），確認那些值是量測誤差、不是人真的做錯
   （見下面「門檻和量測誤差」）。
   原始值和取整：

| 規則 | train 好片的原始值 | 門檻 | 取整 |
|---|---|---|---|
| `no_lockout`（`top_arm_raise`） | 第 1 百分位 126.4 度（正面 174 下） | < 125 | 往下取到 5 的倍數（少標一點） |
| `uneven_arms`（`wrist_level_diff` 持續超過 0.2 秒的最大值） | 第 99 百分位 0.222（正面 174 下） | > 0.22 | 往下取到小數第二位（多標一點） |
| `lean_back`（`lean_back_max_deg`） | 第 99 百分位 21.1 度（側面 107 下） | > 21 | 往下取整數（多標一點） |
| `drift_forward`（`drift_forward_deg`） | 第 99 百分位 14.0 度（側面 107 下） | > 15 | 往上取到 5 的倍數（少標一點）；舊值 20，是改嚴 |

5. **凍結後才驗收**：門檻寫進 `rules.json` 後，才跑受試者 1 和 test 受試者。

每下的數字（train 正面、側面兩個 CSV）和算法貼在 ROY-613。重播工具不在 repo：它照 pipeline 的順序
（`frame_features` → `RepCounter` → `rep_features`）重算存下來的骨架，X2 要重做時照這個順序跑即可。

### 門檻和量測誤差（不照資料集標籤放寬）

PM 12/11 定（划船那張票，ROY-614 留言 968ffa4e）：規則照出處，門檻只照量測誤差調；資料集標成「好」、但和規則不一致的片，
另外列出並寫明原因。0.2.0 動到的門檻逐條看。

**這一節和下一節的縮圖都由 Claude 看（AI 判斷），不是人工標註。**

| 規則 | 舊 → 新 | 好片被標的下（舊 → 新） | 壞片被標的下（舊 → 新） | 根據 |
|---|---|---|---|---|
| `lean_back` | 15 → 21 | 8.4% → 1.9%（9 → 2 下） | 5.1% → 1.3% | 特徵沒變。超過 15 度的 9 下 Claude 全部看過縮圖（AI 判斷），都是量測誤差（下面） |
| `uneven_arms` | 0.15 → 0.22 | 10.3% → 1.1%（18 → 2 下） | 14.4% → 6.5% | 特徵改了（只用面對鏡頭、兩個手腕都在畫面內的幀）。超過 0.15 的 Claude 看過縮圖（AI 判斷），大半是量測誤差（下面） |
| `no_lockout` | 肘角 < 160 → 上臂角 < 125 | — → 0.6%（1 下） | — → 15.7% | 換特徵，沒有舊值可比 |
| `drift_forward` | 20 → 15 | 0% → 0.9%（1 下） | 3.8% → 7.7% | 改嚴 |

壞片在 `lean_back`、`uneven_arms` 上被標得不多，是因為 Mendeley 的壞片多半不是後仰或不對稱
（見「資料集標籤和規則不一致的片」）。

**`lean_back`**：train 好片超過 15 度的 9 下（受試者 2、11、19、24 號的側拍），Claude 逐下看縮圖（AI 判斷）：
這一下開頭那幀和角度最大那幀並排，畫出肩－髖連線。兩幀裡人的上身輪廓幾乎一樣，沒有往後倒；
角度來自關鍵點放的位置：

- 手在肩膀高度拿著啞鈴時，模型把肩點放到身體後緣、髖點放在身體前緣，站直也量到 15–18 度。
  例：2 號第 6 下，同一下從 2 度跳到 18 度，上身沒動；11 號第 2 下 21.3 度（坐著推）也是這樣。
- 有幾幀的肩、髖點散開、信心低（19 號第 3 下 21.5 度）。
- 鏡頭很近、頭在畫面外時，整支片一直偏 10–15 度（24 號）。

所以在這批片上，15–22 度分不出是後仰還是量測誤差，21 是照這個誤差定的。代價：後仰不到約 21 度
抓不到（斜側面要更大，見「正面、側面各能判哪幾條」）。

**`uneven_arms`**：train 好片超過 0.15 的那幾下（受試者 9、16、18、21 號的正面），Claude 看縮圖（AI 判斷），
在推到頂那幀畫出兩個手腕點的高度：

- 9 號第 5、7 下（0.20、0.23）：兩個啞鈴一樣高。一隻手腕點落在手下方的前臂上（背景暗、啞鈴擋住手）。
- 18 號第 8 下（0.24）、21 號第 12 下（0.21）：兩手真的差一點，但只有量到的一半左右，其餘也是手腕點
  落在前臂上。

所以 0.15–0.22 大半是量測誤差。代價：輕微的不對稱（量到 0.1 個軀幹長、約 5 公分上下）抓不到。

**test 組（門檻定好後才跑，只看數字、沒有看縮圖判斷量測誤差）**：側面好片算數的 63 下，後仰超過 15 度的有 7 下
（舊門檻會標）、超過 21 度的 0 下（最大 18.4 度）；壞片有 1 下 39.1 度（14 號）被標。正面好片算數的
100 下、壞片 84 下，`uneven_arms` 都沒有超過 0.15 的。

縮圖是資料集的影格，只貼在 ROY-613，不放進 repo。

### 資料集標籤和規則不一致的片

用現在的門檻，標成「好」、但有一下以上算數的下被標的片（train 全部；test 見「真影片驗收」）：

| 片 | 組 | 被標的下 | Claude 看縮圖（AI 判斷） |
|---|---|---|---|
| 9 號好片正面 | train | 第 7 下 `uneven_arms`（0.226） | 兩個啞鈴一樣高；量測誤差 |
| 18 號好片正面 | train | 第 8 下 `uneven_arms`（0.238） | 畫面右邊那隻手高一點，約量到的一半；其餘是量測誤差 |
| 18 號好片正面 | train | 第 12 下 `no_lockout`（123.2 度） | 畫面右邊那隻手每下都往外斜、沒完全伸直，這下比其他下低一點。分不出是真的比較低還是量測誤差 |
| 11 號好片側面 | train | 第 2 下 `lean_back`（21.3 度） | 坐著推；上身沒動，肩點跳到身體後緣 |
| 19 號好片側面 | train | 第 3 下 `lean_back`（21.5 度） | 上身沒動；那幀的肩、髖點散開、信心低 |
| 24 號好片側面 | train | 第 3 下 `drift_forward`（15.6 度） | 鏡頭很近、往上拍，整支片的角度都偏 |

標成「壞」、但壞的種類不在四條規則裡的片（規則幾乎不標；壞的種類是 Claude 看縮圖判斷的，AI 判斷）：

| 壞的種類 | 片 | 規則標了什麼 | 原因 |
|---|---|---|---|
| 只放到頭的高度（放下不夠低） | 12、19 號；1 號側面 | 12 號正面 6 下裡 1 下 `uneven_arms`；19 號側面 2 下不算數的 `lean_back`；其他沒有 | 見「已知限制」：每下的視窗看不到放多低，沒有這條規則 |
| 啞鈴歪、握法 | 1 號正面 | 沒有 | 17 個關鍵點看不到 |

## 規則

| id | 量什麼（`features.py`） | 觸發條件 | `value_status` | 出處 |
|---|---|---|---|---|
| `no_lockout` 沒推到頂 | `top_arm_raise`：這一下兩手各自的上臂角最大值，取比較差的那隻 | < 125 度 | proposed | ACE 45（另見 NHS、ACE 71） |
| `uneven_arms` 左右不對稱 | `wrist_level_diff`：每幀左右手腕高度差÷軀幹長 | > 0.22，連續超過 0.2 秒（`min_duration_sec`） | proposed | ACE 45（單一來源） |
| `lean_back` 身體後仰 | `lean_back_max_deg`：肩-髖連線往後仰的最大角度 | > 21 度 | proposed | NHS（另見 ACE 45、ACE 71） |
| `drift_forward` 啞鈴前飄 | `drift_forward_deg`：推到頂那段，肩→腕連線往前偏離垂直的角度（中位數，兩手都看得到就平均） | > 15 度 | proposed | ACE 71（單一來源） |

- `no_lockout` 量的是「手肘抬多高」，不是肘角：推到頭頂、手臂伸直時上臂接近垂直。只推到頭的
  高度、或兩手往外張成大 V 字，上臂都停在 105–125 度。手臂在正上方但手肘還彎著，這條抓不到。
- 單位：`top_arm_raise`、計次值 `arm_raise` 的名字看不出是角度（Verifier 會推成 `ratio`，
  逐幀序列會推成軀幹長倍數），所以 `rules.json` 的 `no_lockout` 寫 `"unit": "deg"`，
  `features.py` 的 `ANGLES_META` 也寫 `deg`。其他三條照名字推得對，沒寫。
- `uneven_arms` 只用兩個手腕都在畫面內的幀：出畫面的手腕高度是模型猜的。
- 「推到頂那段」＝手腕高度離這一下最高點不到 0.1 個軀幹長的那幾幀。
- 後仰和前飄要分得出前後：看鼻子在兩耳中點的哪一側，判斷人面向畫面哪一邊。不用肩膀：
  身體後仰時頭跟著往後，鼻子和肩膀的水平距離會變小。正面拍分不出前後，這兩個值是 `null`。
- 往前傾不算後仰（`lean_back_max_deg` 是負的）。肩和髖用同一組側邊比（四點都看得到用兩側中點，否則用同一側），不然斜側面一側的髖被擋住時，站直也會算出約 12 度的傾斜。
- 看不到腰椎，所以 `lean_back` 量的是整個上身往後倒，不是下背拱起。`unobservable` 列了
  `lower_back_rounding`，Verifier 會擋掉講「下背、腰椎」的句子；規則自己的說法避開這些字。

### 正面、側面各能判哪幾條

引擎分角度用肩寬÷軀幹長（≥ 0.66 是 `front`）。肩推的手舉過頭時肩膀往內收，Mendeley 的正面片
推到頂時只有 0.53–0.71，大半被判成 `34`；側面片多半 < 0.3。所以正面才量得到的兩條，
`applicable_views` 寫三個角度，由特徵自己看「人是不是面對鏡頭」（`frontal`：肩寬÷軀幹長 ≥ 0.45，
一下裡過半的幀）。不是面對鏡頭就回 `null`，規則不觸發。

| 規則 | 正面 | 側面 | 斜側面（`34`） | 原因 |
|---|---|---|---|---|
| `no_lockout` | 能 | 不能 | 面對鏡頭時能 | 側面拍時手肘朝兩側，2D 上臂一過肩就接近 180 度 |
| `uneven_arms` | 能 | 不能 | 面對鏡頭時能 | 側面遠側的手腕被擋住 |
| `lean_back` | 不能 | 能 | 能（偏鬆） | 正面看不出前後 |
| `drift_forward` | 不能 | 能 | 能（偏鬆） | 正面看不出前後 |

斜側面（鏡頭在 45 度）看到的前後角度只有實際的 tan 除以 √2：後仰 25 度只看到約 18 度，不觸發；
要後仰約 30 度以上才觸發。前飄同理。所以斜側面的這兩條門檻偏鬆（測試有寫）。

### 已知限制

- **側面計次不準**：Mendeley 把臉打了一大塊模糊，手舉到頭旁邊時連手和啞鈴一起蓋住，模型找不到
  手腕和手肘；側面看手肘朝兩側時上臂角也會在 0 和 180 度之間跳。train 側面片程式數到的只有
  演算法參考次數（手腕高度上下擺動數出來的，不是看縮圖數的）的六成左右，很多下被判 `low_confidence`
  或 `partial_range`。真的使用者影片沒有模糊方塊，但還沒驗過。目錄建議先用正面拍。
- **放下不夠低（只放到頭的高度）**：手肘沒回到肩膀以下，就不算回到開始位置，幾下會併成一下
  （常變 `too_slow`）。計次引擎的每一下只從「最後一個放下的幀」開始，規則看不到放多低，
  所以沒有這條規則。
- **啞鈴歪、握法、手腕角度**：17 個關鍵點看不到（見「看不到的」）。
- **影片從推到頂開始**：第一次放下也被算成一下（test 22 號）；影片在推到頂時結束，那一下不算
  （3、5、22 號）。這是計次引擎共用的行為。
- **側面場次講「沒推到頂」「左右不對稱」，Verifier 的視角檢查擋不到**：共用測試規定「不是只寫 front
  就要同時含 side 和 34」，所以 `no_lockout`、`uneven_arms` 的 `required_view` 也寫了 `side`，
  `applicable_views` 也一樣。側面時特徵是 `null`、規則不會觸發；但教練自己寫這種句子時，
  視角檢查會放行（0.1.0 會判 `unobservable`）。要在共用程式改（例如「這一下規則的特徵是 `null`
  就當 `unobservable`」），不在這張票。
- **門檻是用 MoveNet Thunder 定的**：預設姿勢後端已換成 MediaPipe，MediaPipe 的關鍵點位置
  （肩點、手腕點）和 MoveNet 不一樣，上面的量測誤差也會不一樣，還沒在 MediaPipe 上量過。
  分後端的門檻和正式校正留給 X2。

## 題庫（`questions.json`，0.2.0）

給 Form Judge（ROY-606）問決策模型。1 題可見性＋每條規則 1 題判斷題，題號和規則 id 一樣。
判斷題只在規則判得到、而且一張圖看得出來的角度問（題目的角度是規則角度的子集）。

| id | 題型 | 對到規則 | 角度 |
|---|---|---|---|
| `press_visible` | 是非（可見性） | 無 | 正面、側面、斜側面 |
| `no_lockout` | 是非 | `no_lockout` | 正面、斜側面 |
| `uneven_arms` | 是非 | `uneven_arms` | 正面、斜側面 |
| `lean_back` | 是非 | `lean_back` | 側面、斜側面 |
| `drift_forward` | 是非 | `drift_forward` | 側面、斜側面 |

- 可見性題「是」＝看得到；其他題「是」＝有這個錯（和規則觸發同一個方向）。
- 可見性題是「是非題、不對到規則」（PM 12/11 定），不另加欄位。
- 測試經主 MCP 的 `judge_ask_rep`（假模型）問過整個題庫：正面只問 `no_lockout`、`uneven_arms`，
  側面只問 `lean_back`、`drift_forward`，斜側面四題都問，其他回 `view_not_supported`。

## 看不到的

`unobservable`：`wrist_flexion`（手腕角度）、`grip_type`（握法）、`scapular_elevation_detail`
（聳肩，NHS 有提醒但 17 點看不出肩胛）、`load_kg`（重量）、`lower_back_rounding`（下背、腰椎）。

## 動作目錄（`catalog.json`）

格式照 C1c 的 `Exercise`（ROY-650）。另外：

- `camera.views` 是 `front`、`side`：正面數得最準，看推到頂、左右一致；側面看後仰、前飄。頭上要留空間給推高的啞鈴。
- `rest_sec_by_level`（90／75／60 秒）照 C1c 彎舉範例，沒有出處。
- `motion_id` 是 `null`：3D 示範動作是 ROY-641 的事。

## 校正紀錄（`calibration.json`）

格式照 PM 12/11：每條規則 `{rule_id, proposed_value, calibrated}`，順序同 `rules.json`。
門檻都還沒校正，`calibrated` 是 null；校正值只寫這個檔，`rules.json` 不動（PM 12/11）。
0.2.0 換了特徵，用上面的做法定的新門檻是新的提案值，寫在 `rules.json`（PM 12/11 同意，ROY-613）。
`lean_back` 的特徵沒換，門檻是照「門檻和量測誤差」那節的縮圖證據（Claude 看的，AI 判斷）調的。

## 真影片驗收（12/11，0.2.0）

資料：ROY-609 的 Mendeley 資料（見那張票）；姿勢模型 MoveNet Thunder（115T）。
挑片照 Mac 的固定挑法（平均關鍵點信心 ≥ 0.5、沒被排除、編號最小），PM 12/11 定：
**正式驗收用 test 受試者裡挑到的受試者 3**，受試者 1（Mac 挑到的）列為補充。兩個都沒拿來定門檻。
下表「看縮圖數」都是 fenris 上的 Claude 看縮圖數的（AI 判斷），不是人工標註。

| 片 | 程式數 | Claude 看縮圖數（AI 判斷） | 觸發的規則 |
|---|---|---|---|
| 受試者 3 好片正面 | 8 | 9（最後一下推上去時影片結束） | 無 |
| 受試者 3 壞片正面 | 4 算數；另 15 下 `partial_range` | 約 20（每下都只推到頭的高度） | 19 下裡 17 下 `no_lockout`（含算數的 2 下） |
| 受試者 1 好片正面 | 14（拿啞鈴不算了） | 15 | 無 |
| 受試者 1 壞片正面 | 13 | 約 13 | 無：壞在啞鈴歪、握法，17 個關鍵點看不到 |
| 受試者 1 好片側面 | 11（另 4 下 `low_confidence`／`partial_range`） | 約 15 | 無（0.1.0 誤報的 `lean_back` 沒了） |
| 受試者 1 壞片側面 | 1（另 7 下 `low_confidence`） | 約 11（只放到頭的高度） | 無：見「已知限制」 |

**test 受試者的正面片（8 人全部）**。好片的次數由 Claude 看縮圖數（AI 判斷），不是人工標註：
每 0.4 秒一格、只留上半身，數手臂伸直推到頂的次數（縮圖貼在 ROY-613）。頭尾沒拍完的那一下另外寫。
4、5、13、14 號數的時候已經知道程式數；17、20、22 號是先數、之後才跑程式（AI 數 19、12、14，
程式數 19、12、15）。

| 受試者 | 程式數 | AI 看縮圖：完整的下 | 頭尾沒拍完的下 | 觸發的規則 |
|---|---|---|---|---|
| 4 | 10 | 10 | 無 | 無 |
| 5 | 13 | 13 | 結尾 1 下推到頂時影片結束（程式不算） | 無 |
| 13 | 9 | 9 | 無 | 無 |
| 14 | 14 | 14 | 無 | 無 |
| 17 | 19 | 19 | 開頭只拍到放下（程式判 `partial_range`，不算） | 無 |
| 20 | 12 | 12 | 無（最後彎腰放下啞鈴，程式不算） | 無 |
| 22 | 15 | 14 | 開頭只拍到放下（**程式算了一下**）；結尾 1 下推到頂時影片結束（程式不算） | 無 |

- 7 支好片程式 92 下、AI 數 91 下；多的 1 下是 22 號開頭：影片從推到頂開始，計次引擎把第一次放下
  也算成一下（引擎共用的行為，不在這張票改）。
- 3 號好片見上表（程式 8、完整的 8 下＋結尾沒拍完的 1 下）。

壞片的程式結果（沒有逐下的 AI 數或人工數，也沒逐支看壞在哪）：

| 受試者 | 算數 | 不算數 | 算數的下被標的規則 |
|---|---|---|---|
| 3 | 4 | 15（`partial_range`） | `no_lockout` 2 下（見上表） |
| 4 | 8 | 1（`too_slow`） | 無 |
| 5 | 14 | 0 | `no_lockout` 1 下 |
| 13 | 11 | 0 | 無 |
| 14 | 11 | 0 | 無 |
| 17 | 4 | 1（`too_slow`，開頭 14 秒併成一下） | 無 |
| 20 | 16 | 0 | 無 |
| 22 | 16 | 4（`partial_range`） | `no_lockout` 7 下 |

test 組沒有被挑片條件排除的片：8 人的正面好、壞片都在 X0 清單裡，也都跑了。

test 側面片（8 人好、壞各一，16 支）：程式數到的只有演算法參考次數（手腕高度上下擺動數的）的一半左右
（105／205，原因見「已知限制」）。好片算數的 63 下都沒有觸發規則；壞片 14 號 1 下 `lean_back`（39.1 度）、
22 號 1 下 `drift_forward`。好片側面有 3 支只數到 0–3 下（5 號 0、13 號 1、3 號 3），這是目錄建議
「先用正面拍」的根據。每支（程式算數／演算法參考次數）：

| 受試者 | 好片 | 壞片 | 壞片被標的規則 |
|---|---|---|---|
| 3 | 3／10 | 7／8 | 無 |
| 4 | 10／11 | 6／11 | 無 |
| 5 | 0／20 | 2／11 | 無 |
| 13 | 1／12 | 1／5 | 無 |
| 14 | 11／13 | 3／8 | `lean_back` 1 下 |
| 17 | 14／19 | 0／13 | 無 |
| 20 | 11／17 | 11／20 | 無 |
| 22 | 13／14 | 12／13 | `drift_forward` 1 下 |

受試者 3 壞片正面，每下的數據（`top_arm_raise` 是比較差那隻手的最高上臂角）：

| 下 | 秒 | 算數 | `top_arm_raise` | `wrist_level_diff_max` | flags |
|---|---|---|---|---|---|
| 1 | 0.8–1.4 | 否 | 107.4 | 0.09 | partial_range, no_lockout |
| 2 | 1.9–2.5 | 否 | 106.0 | 0.14 | partial_range, no_lockout |
| 3 | 2.9–3.6 | 否 | 111.8 | 0.06 | partial_range, no_lockout |
| 4 | 4.2–5.0 | 是 | 131.6 | 0.16 | |
| 5 | 5.5–6.2 | 否 | 116.6 | 0.12 | partial_range, no_lockout |
| 6 | 6.9–7.5 | 是 | 116.0 | 0.08 | no_lockout |
| 7 | 8.2–9.0 | 是 | 121.9 | 0.09 | no_lockout |
| 8 | 9.6–10.4 | 是 | 130.0 | 0.08 | |
| 9–19 | 11.1–26.5 | 否 | 102.6–114.4 | 0.05–0.16 | partial_range, no_lockout |

重跑：設 `GC_MENDELEY_DIR`（資料集的 `Dataset Exercise Quality-wise` 那層）、`GC_POSE_BACKEND=movenet`
（預設後端已換成 MediaPipe，門檻是用 MoveNet 定的）和姿勢模型（`GC_MODEL_DIR`），跑
`uv run pytest tests/exercises/test_shoulder_press.py -m slow -q`；或單支
`uv run gc analyze "$GC_MENDELEY_DIR/shoulder/good/front/subject_003_shoulder_good_front.mp4" --exercise shoulder_press`。
`gc analyze` 的 CSV 沒有 `top_arm_raise` 這欄：上面每下的表是用同一份 `rep_features` 重播算的
（見「門檻怎麼定」最後一段）。
