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
  沒有給角度；門檻要用真影片校正（X2）。

## 計次

計次角度是肘角（肩-肘-腕）。推起時肘角變大，所以 `counter.direction` 是 `up_then_down`、
`features.py` 的 `CONCENTRIC` 是 `"increasing"`。用的是 ROY-679 的計次引擎，沒改它。

| 設定 | 值 | 為什麼 |
|---|---|---|
| `enter_threshold` | 145 度 | 推到頂那端。正面看伸直約 175 度；只推到一半（約 135 度）不算一下（`partial_range`） |
| `exit_threshold` | 120 度 | 放回肩膀那端。啞鈴在肩膀高度時肘角約 80–90 度；比 90 高一些，只放到耳朵高度也能分開兩下 |
| `side_policy` | `best` | 側面拍時遠側的手被身體擋住，取信心高的那一側 |

其他（`min_frames_in_state` 3、`min_rep_sec` 0.5、`max_rep_sec` 8、`conf_min` 0.3…）和彎舉、深蹲一樣。

這兩個門檻是照下面的幾何推的，**沒有**用真影片調過。真影片數不對時，先回報再改，
不能為了湊次數改門檻（票上「不算證據」）。

### 已知限制：側面拍的肘角

側面拍時，手臂在身體兩側的那個平面幾乎和鏡頭方向平行，2D 肘角會失真：

- 手肘略朝前（ACE 45 說 "keep your elbows pointed in front of you"）：側面看約 80 → 150 → 177 度，
  還能計次。
- 手肘完全朝兩側（NHS 寫 "elbows pointing to the sides"）：側面看肩、肘、腕幾乎在同一條直線上，
  手肘低於肩膀時肘角接近 0 度，高過肩膀就接近 180 度。計次還是一上一下各過一次門檻，
  但手肘剛好停在肩膀高度時會亂跳。要用真影片確認。
- 所以「推到頂了沒」只在正面判（見下表）：側面看，沒推直的手也接近 180 度。

上面的數字來自測試裡的 3D 合成模型（`tests/exercises/test_shoulder_press.py` 的 `press_pose`）。

## 規則

| id | 量什麼（`features.py`） | 觸發條件 | `value_status` | 出處 |
|---|---|---|---|---|
| `no_lockout` 沒推到頂 | `max_elbow`：這一下計次那一側（rep row 的 `side`）的肘角最大值 | < 160 度 | proposed | ACE 45（另見 NHS、ACE 186） |
| `uneven_arms` 左右不對稱 | `wrist_level_diff`：每幀左右手腕高度差÷軀幹長 | > 0.15，連續超過 0.2 秒（`min_duration_sec`） | proposed | ACE 45（單一來源） |
| `lean_back` 身體後仰 | `lean_back_max_deg`：肩-髖連線往後仰的最大角度 | > 15 度 | proposed | NHS（另見 ACE 45、ACE 71） |
| `drift_forward` 啞鈴前飄 | `drift_forward_deg`：推到頂那段，肩→腕連線往前偏離垂直的角度（中位數） | > 20 度 | proposed | ACE 71（單一來源） |

- 「推到頂那段」＝手腕高度離這一下最高點不到 0.1 個軀幹長的那幾幀。
- 後仰和前飄要分得出前後：看鼻子在兩耳中點的哪一側，判斷人面向畫面哪一邊。不用肩膀：
  身體後仰時頭跟著往後，鼻子和肩膀的水平距離會變小。正面拍分不出前後，這兩個值是 `null`。
- 往前傾不算後仰（`lean_back_max_deg` 是負的）。肩和髖用同一組側邊比（四點都看得到用兩側中點，否則用同一側），不然斜側面一側的髖被擋住時，站直也會算出約 12 度的傾斜。
- 看不到腰椎，所以 `lean_back` 量的是整個上身往後倒，不是下背拱起。`unobservable` 列了
  `lower_back_rounding`，Verifier 會擋掉講「下背、腰椎」的句子；規則自己的說法避開這些字。

### 正面、側面各能判哪幾條

| 規則 | 正面 | 側面 | 斜側面（`34`） | 原因 |
|---|---|---|---|---|
| `no_lockout` | 能 | 不能 | 不能 | 側面看 2D 肘角失真（見上） |
| `uneven_arms` | 能 | 不能 | 不能 | 側面遠側的手腕被擋住 |
| `lean_back` | 不能 | 能 | 能 | 正面看不出前後 |
| `drift_forward` | 不能 | 能 | 能 | 正面看不出前後 |

規則檔的 `applicable_views`（＝`required_view`）照這張表寫。側面規則同時寫 `side` 和 `34`：
實測側面拍常被判成 `34`（`vision/view.py`、spec §2），和彎舉、深蹲的寫法一樣。

## 題庫（`questions.json`）

給 Form Judge（ROY-606）問決策模型。1 題可見性＋每條規則 1 題判斷題，題號和規則 id 一樣。

| id | 題型 | 對到規則 | 角度 |
|---|---|---|---|
| `press_visible` | 是非（可見性） | 無 | 正面、側面、斜側面 |
| `no_lockout` | 是非 | `no_lockout` | 正面 |
| `uneven_arms` | 是非 | `uneven_arms` | 正面 |
| `lean_back` | 是非 | `lean_back` | 側面、斜側面 |
| `drift_forward` | 是非 | `drift_forward` | 側面、斜側面 |

- 可見性題「是」＝看得到；其他題「是」＝有這個錯（和規則觸發同一個方向）。
- 可見性題是「是非題、不對到規則」（PM 12/11 定），不另加欄位。
- 測試經主 MCP 的 `judge_ask_rep`（假模型）問過整個題庫：正面那一下只問 `no_lockout`、`uneven_arms`，側面、斜側面只問 `lean_back`、`drift_forward`，其他回 `view_not_supported`。

## 看不到的

`unobservable`：`wrist_flexion`（手腕角度）、`grip_type`（握法）、`scapular_elevation_detail`
（聳肩，NHS 有提醒但 17 點看不出肩胛）、`load_kg`（重量）、`lower_back_rounding`（下背、腰椎）。

## 動作目錄（`catalog.json`）

格式照 C1c 的 `Exercise`（ROY-650）。另外：

- `camera.views` 是 `side`、`front`：側面能判兩條、正面能判兩條，見上表。頭上要留空間給推高的啞鈴。
- `rest_sec_by_level`（90／75／60 秒）照 C1c 彎舉範例，沒有出處。
- `motion_id` 是 `"shoulder_press"`：指向 3D 示範的動作檔 `motions/shoulder_press.json`（ROY-641 填上）。
- 沒有 `calibration.json`：還沒有門檻校正過。

## 真影片驗收（還沒做）

這張票寫程式的機器沒有影片和姿勢模型。要在有 Mendeley 資料的機器跑（ROY-609 的資料在桌機
`~/gc-mendeley/`；或 Mac mini），好、壞各挑一支 `shoulder` 影片：

```bash
uv run gc analyze "<資料集>/shoulder/good/front/subject_<編號>_shoulder_good_front.mp4" --exercise shoulder_press
uv run gc analyze "<資料集>/shoulder/bad/side/subject_<編號>_shoulder_bad_side.mp4" --exercise shoulder_press
```

每支印出 `reps_counted`，旁邊的 CSV 是每下的數據表（`max_elbow`、`view`、`flags`…）。
要附的證據：每支程式數幾下、人看影片數幾下；壞的那支至少一下的 `flags` 有規則 id；
用的是哪支影片、哪台機器、哪個 commit。
