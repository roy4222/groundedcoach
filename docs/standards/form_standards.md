# 動作標準（Form Standards）：GroundedCoach × MoveNet 17 關鍵點

> 課程：AI語言模型系統整合（期中專案）｜撰寫日期：2026-10-29（Asia/Taipei）
> 用途：給規則引擎（System 1）與 LLM 教練回饋（System 2）共用的「正確動作」依據。
> **重要說明**：文中的動作要領與常見錯誤都附來源連結（ACE、NASM、NSCA、同儕審查論文）。**數值門檻凡是沒標「來源」的，都是「提案起始值，需在測試影片上校正（proposed starting values, to calibrate on test videos）」**，不是量測結果。

---

## 0. 共通規格（所有動作都適用）

### 0.1 MoveNet 17 個關鍵點（COCO 順序）
| idx | 關鍵點 | idx | 關鍵點 |
|---|---|---|---|
| 0 | nose 鼻 | 9 / 10 | left / right wrist 腕 |
| 1 / 2 | left / right eye 眼 | 11 / 12 | left / right hip 髖 |
| 3 / 4 | left / right ear 耳 | 13 / 14 | left / right knee 膝 |
| 5 / 6 | left / right shoulder 肩 | 15 / 16 | left / right ankle 踝 |
| 7 / 8 | left / right elbow 肘 | | |

每個點輸出 (y, x, score)。**沒有**手指、腳尖、腳跟、脊椎中段、骨盆前後傾等點；也**沒有深度 (z)**。
來源：MoveNet 說明 https://www.tensorflow.org/hub/tutorials/movenet ；17 點清單與比較：Chung et al., *Future Internet* 2022 https://www.mdpi.com/1999-5903/14/12/380

### 0.2 計算方式
- **關節角** `angle(A,B,C)`：以 B 為頂點、向量 BA 與 BC 的夾角（餘弦定理）。Pūioio 論文即用此法做門檻判定。
- **距離正規化**：所有距離除以「軀幹長」（肩中點到髖中點距離），消除身高與鏡頭距離差異。Pose Trainer（Stanford）用相同做法，並指出軀幹長在整段影片中很穩定。
- **側別選擇**：側拍時取 score 較高的那一側（Pose Trainer 的 perspective detection 做法）。
- **信心門檻**：關鍵點 score < 0.3 視為不可用（提案起始值）；連續 > 1.5 秒不可用就暫停計數（Pūioio 用 1.5 s 暫停逾時，**來源值**）。
- **平滑**：角度序列先做 5 幀中位數或 EMA 平滑（Pose Trainer 對關鍵點序列做 size-5 中位數濾波，**來源做法**）。

### 0.3 雙門檻（hysteresis）計次狀態機
```
TOP --(角度 < 下門檻)--> BOTTOM --(角度 > 上門檻)--> TOP  => count += 1
```
- 介於上下門檻之間 = 「中間區」，不切換狀態（防止抖動重複計數）。
- 狀態**只能往前走**，沒到底就不能回 TOP（Pūioio 的設計：深度不夠就不算一次）。
- Pūioio 論文的來源值：**深蹲、伏地挺身 下門檻 130°、上門檻 150°**（BlazePose 內角）。本專案用 MoveNet，數值需重校。
- 來源：Sinclair, Kautai & Shahamiri, *Pūioio*, arXiv:2308.02420 https://arxiv.org/abs/2308.02420

### 0.4 MoveNet / 2D 單鏡頭的共通限制
- **側拍會自我遮擋**：遠離鏡頭那一側的肢體 score 會下降（Chung et al. 2022 在跳繩側拍觀察到左側點 PDJ 明顯偏低；遮擋時 MoveNet 的踝點表現較差）。
- **正面（額狀面）2D 角度不準**：系統性回顧與統合分析指出，2D 膝額狀面投影角（FPPA）**可靠度中等到極佳，但與 3D 的效度差**；單腳蹲時 2D FPPA 與 3D 膝額狀面角**無相關（r = 0.127）**，結論是「需要精確量測時，不支持用 2D 影片量額狀面運動學」。→ 本專案的「膝內夾」只能當**提醒**，不能當診斷。來源：Lopes et al., *JOSPT* 2018 https://pubmed.ncbi.nlm.nih.gov/29895235/
- **鏡子與多人**：測試影片中有鏡子反射（Sandburg 系列畫面右緣）或多人（tabata 6min 群體版），需先鎖定主角（取最大 bbox 或中心人物），否則關鍵點會跳到反射影像上。
- **脊椎形狀看不到**：17 點沒有脊椎中段，**無法判斷圓背/拱背（脊椎屈曲）**，只能用「肩-髖-膝/踝是否成直線」間接推估軀幹整體角度。

---

## 1. 二頭彎舉 Bicep Curl（Demo 主角）

### 1.1 正確要領
- 雙腳與髖同寬站立，核心收緊，肩膀下沉往後；手肘貼近身體兩側，**整個動作只在手肘轉動**，上臂不動。（ACE、NASM）
- 向上彎舉到接近肩膀，再**慢慢、有控制地放下**。（ACE Bicep Curl、NASM）
- 胸口保持不動，只用手臂完成動作。（ACE #70）

### 1.2 常見錯誤（NASM 列出）
1. 重量太重，用身體慣性甩上去（swinging）。
2. 手肘離開身體、往前或往外飄。
3. 動作幅度不完整（沒完全收縮或沒放下）。
4. 離心（下放）沒控制。
（Pose Trainer 另指出：常見錯誤是用肩膀幫忙甩、以及沒舉到頂。）

### 1.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 計次角度 | 肘角 = angle(肩5/6, 肘7/8, 腕9/10) | 下放 ≈ 180°；**頂端最小肘角 < 70°** 才算舉到頂 | **來源值**（Pose Trainer, OpenPose 側拍） |
| 雙門檻計次 | 肘角 | TOP(手放下) > 150°；BOTTOM(彎起) < 70° | 150° 為提案起始值；70° 來自 Pose Trainer |
| 上臂晃動（肩關節甩動） | 上臂-軀幹夾角 = angle(肘, 肩, 髖) 在一次動作中的變化範圍 | **範圍 > 35° 判定上臂移動過大** | **來源值**（Pose Trainer） |
| 身體甩動 | 肩中點 x 位移 / 軀幹長（側拍）或 軀幹傾角變化 | 單次 > 0.10 軀幹長 或 軀幹傾角變化 > 10° 提醒「身體不要擺」 | 提案起始值，需校正 |
| 手肘外飄（正面） | 正面：肘到同側髖的水平距離 / 肩寬 | > 0.35 提醒「手肘夾緊」 | 提案起始值，需校正 |
| 下放速度（離心控制） | 肘角從 < 70° 回到 > 150° 的時間 | < 0.8 s 提醒「慢慢放下」 | 提案起始值，需校正 |

- **分後端門檻（ROY-714）**：身體甩動、手肘外飄這兩條，MediaPipe 和 MoveNet 各有一組門檻，記在 `exercises/bicep_curl/calibration.json` 的 `by_backend`（格式見 `docs/standards/README.md`）。上表是提案值，也是 `rules.json` 的值。
- **建議鏡頭**：**側面或 3/4 側面**（看上臂是否前後擺動、肘角最準）；正面可以看左右手是否交替、手肘外飄，但肘角在正面會因前縮（foreshortening）失真。
- **MoveNet 看不到的**：手腕是否彎曲（無手掌點）、握法（正握/錘式）、肩胛是否聳肩的細節、真實負重。

### 1.4 參考示範影片建議（目視判斷）
- **首選**：`bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4` — 白底、全身入鏡、3/4 側，手肘貼身、上臂穩定，畫面乾淨最適合當標準與抽關鍵點。
- **正面輔助**：`bicep_curl/bicep_curl_front_half_full_isohold_emily_yt-4FVoeYP6ywM.mp4` — 正面、居家背景單純；但含「半程 + 等長停留」變化，計次邏輯要另外處理。
- 不建議當標準：`fitnessyard`（鏡頭會拉近只拍上半身、黑底）；`amandaking`（健身房背景有其他人走動、拍攝角度會變）；`hammer`（錘式握法，屬變化動作）。
- 以上為**目視判斷**，未經 MoveNet 實跑驗證。

### 1.5 來源
- ACE Standing Bicep Curl：https://www.acefitness.org/resources/everyone/exercise-library/322/standing-bicep-curl/
- ACE Bicep Curl（barbell）：https://www.acefitness.org/resources/everyone/exercise-library/70/bicep-curl/
- ACE 4 Upper-body Movements for Beginners（啞鈴彎舉）：https://www.acefitness.org/resources/everyone/blog/5241/4-upper-body-movements-for-beginners/
- NASM Barbell Bicep Curl：https://www.nasm.org/resource-center/exercise-library/barbell-bicep-curl
- Chen & Yang, *Pose Trainer*, arXiv:2006.11718：https://arxiv.org/abs/2006.11718

---

## 2. 深蹲 Squat（徒手）

> 現行的規則、計次和出處原句（動作資料夾 `exercises/squat/`）：見 `docs/standards/squat.md`（ROY-785）。這一節是期中原稿，留著對照。
>
> 原地弓箭步（動作資料夾 `exercises/lunge/`）期中原稿沒有這一節：計次同深蹲看膝角，規則、計次和出處原句見 `docs/standards/lunge.md`（ROY-785）。

### 2.1 正確要領（ACE Bodyweight Squat）
- 雙腳略寬於髖、腳尖微向外；核心「繃緊」(bracing)，挺胸。
- 先把髖往後、再往下，像「髖鉸鏈」，髖膝同時屈曲；控制小腿往前的幅度。
- 下蹲到**大腿與地面平行或接近平行**，或到腳跟開始離地、或軀幹開始圓背為止。
- **膝蓋對齊第二腳趾**，腳不移動、腳踝不內外塌。
- 最低點從側面看：**小腿與軀幹大致平行**，下背平直。
- 上升時髖與軀幹一起上升，腳跟貼地。

### 2.2 常見錯誤
- 腳跟離地；膝蓋內夾（膝沒對齊腳趾）；圓背/軀幹過度前傾；深度不足；起身時髖先起（臀先抬、軀幹落後）。（由 ACE 要領反推）

### 2.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 雙門檻計次 | 膝角 = angle(髖, 膝, 踝) | 下 < 130°、上 > 150° | **來源值**（Pūioio，BlazePose）；MoveNet 需重校 |
| 深度（大腿平行） | 側拍：髖 y 與膝 y 的差 / 軀幹長；或膝角 | 髖 y ≥ 膝 y − 0.05 軀幹長 ≈「平行」；膝角約 90–100° | 「平行」是 ACE 標準；數值換算為提案起始值 |
| 軀幹與小腿平行 | 軀幹傾角（肩-髖連線對垂直）vs 小腿傾角（膝-踝連線對垂直） | 兩者差 < 15° | ACE 要領；15° 為提案起始值 |
| 軀幹過度前傾 | 軀幹傾角 | > 50°（從垂直算）提醒 | 提案起始值 |
| 髖先起（good-morning squat） | 上升段：髖 y 上升速度 vs 肩 y 上升速度 | 髖速 > 1.5× 肩速 持續 > 0.2 s 提醒 | 提案起始值 |
| 膝內夾（僅提醒） | 正面：兩膝距離 / 兩踝距離 | < 0.8 提醒「膝蓋不要往內夾，兩膝保持和兩腳踝差不多寬」（`squat/rules.json` 的 `knee_valgus`；不寫「腳尖」：那是看不到的 `toe_alignment`，ROY-785 PR5a） | 提案起始值；**2D 正面效度差（JOSPT 2018）**，只當提醒 |

- **建議鏡頭**：**側面**（深度、軀幹角最準，計次用這個）。膝內夾需要**正面**，兩者不可兼得；Demo 建議以側面為主。
- **MoveNet 看不到的**：圓背/脊椎屈曲（無脊椎點）、腳跟離地（無腳跟/腳尖點，只能以踝 y 上升粗估）、膝是否對齊「第二腳趾」（無腳趾點）、側拍時的膝內夾。

### 2.4 參考示範影片建議（目視判斷）
- **教學首選**：`squat/squat_side_bodyweight_barbelllogic_yt-OnPFvBJ1YmQ.mp4` — 側面，畫面含字幕要領（腳與肩同寬、腳尖微外八、膝往外對齊腳尖、全蹲時髖低於膝），適合給使用者看「什麼是對的」。字幕可能干擾關鍵點，抽點前建議裁切。
- **抽關鍵點首選**：`squat/squat_34front_bodyweight_kimmerle_yt-zawXRtyOTuA.mp4` — 白底、全身、3/4 前，動作乾淨。
- 補充：`squat_34front_air_squat_sandburg`（示範者為 CSCS，正面/側面輪流，但畫面右緣有鏡子反射人影，需鎖定主角）；`squat_side_air_squat_coachmisch`（側拍但只有 13.7 s、動作次數少）。

### 2.5 來源
- ACE Bodyweight Squat：https://www.acefitness.org/resources/everyone/exercise-library/135/bodyweight-squat/
- ACE 5 Variations of the Body-weight Squat：https://www.acefitness.org/resources/pros/expert-articles/5875/5-variations-of-the-body-weight-squat/
- Pūioio（130°/150°）：https://arxiv.org/abs/2308.02420
- Lopes et al. JOSPT 2018（2D 額狀面效度）：https://pubmed.ncbi.nlm.nih.gov/29895235/

---

## 3. 伏地挺身 Push-up

> 站著對牆推的扶牆挺身（動作資料夾 `exercises/wall_push_up/`）：規則、計次和出處原句見 `docs/standards/wall_push_up.md`（ROY-785）。這一節是期中原稿（地上的伏地挺身），留著對照。

### 3.1 正確要領（ACE Push-up / Two Classic Exercises）
- 雙手與肩同寬、手指朝前，肩膀在手的正上方；身體從頭到腳一直線，臀與股四頭肌收緊、核心繃緊，頭與脊椎對齊。
- 下降時保持軀幹僵直，**下背不塌、臀不翹**，降到**胸口或下巴碰地**。
- 推起直到**手肘完全伸直**。
- 上臂與身體夾角**略大於 45°、小於 90°**；肩不聳；膝蓋完全不彎。

### 3.2 常見錯誤
- 下背塌腰（sag）、臀部翹高（hike）、深度不足、沒推到手肘打直、手肘外張 90°、膝蓋彎曲、頭往下掉。（ACE）

### 3.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 雙門檻計次 | 肘角 = angle(肩, 肘, 腕) | 下 < 130°、上 > 150° | **來源值**（Pūioio，BlazePose） |
| 深度 | 肘角最低值；或肩 y 接近腕 y | 最低肘角 ≤ 90°（「肩膀低於手肘」— Barbell Logic 影片字幕） | 90° 為提案起始值 |
| 推到底 | 頂端肘角 | ≥ 160° | 提案起始值（ACE「完全伸直」） |
| 身體一直線（塌腰/翹臀） | 髖角 = angle(肩, 髖, 踝) | 160°–195° 為 OK；< 160° 翹臀或塌腰（看髖在線上方或下方判斷方向） | 提案起始值 |
| 膝蓋彎曲 | 膝角 = angle(髖, 膝, 踝) | < 160° 提醒 | 提案起始值 |
| 手肘外張（僅正面） | 上臂與軀幹在影像平面的夾角 | > 75° 提醒 | ACE 45°–90°；75° 為提案起始值；正面 2D 有前縮誤差 |

- **建議鏡頭**：**側面、鏡頭放低（約髖高）**，肘角與身體直線最清楚。
- **MoveNet 看不到的**：脊椎局部彎曲、肩胛前伸/後收、手掌位置與壓力、「胸口是否真的碰地」（無胸點，只能以肩 y 近似）。俯臥時臉朝下，MoveNet 偶有偵測失敗。

### 3.4 參考示範影片建議（目視判斷）
- 現有兩支都**不是理想的「標準側拍全伏地挺身」**：
  - `push_up/push_up_front_pushup_barbelllogic_yt-3nnzOvAAbP8.mp4` — 主要是正面低角度，中間有一段側面；字幕要領（手略寬於肩、肩膀低於手肘、身體保持直線、手肘打直）很適合**教學說明**，但抽關鍵點以側拍片段為準。
  - `push_up/push_up_side_knee_pushup_gmfitness_yt-h1dZaq75Z5g.mp4` — 側面但為**跪姿伏地挺身**（ACE 的 Bent-knee 變化），只適合當入門版本示範，不能當標準伏地挺身的門檻來源。
- **建議**：另外自行錄一支側面、低機位的標準伏地挺身作為參考。

### 3.5 來源
- ACE Push-up：https://www.acefitness.org/resources/everyone/exercise-library/41/push-up/
- ACE Bent-Knee Push-up：https://www.acefitness.org/resources/everyone/exercise-library/13/bent-knee-push-up/
- ACE Two Classic Exercises Everyone Should Master：https://www.acefitness.org/resources/everyone/blog/5983/two-classic-exercises-everyone-should-master/
- Pūioio：https://arxiv.org/abs/2308.02420

---

## 4. 開合跳 Jumping Jacks

### 4.1 正確要領（ACE）
- 起始：雙腳併攏、手臂在身體兩側。
- 跳開：雙腳打開約**與肩同寬（或更寬）**，雙手從側邊舉到**頭頂上方**。
- 跳回：回到雙腳併攏、手在身側。1 次開合 = 1 下。

### 4.2 常見錯誤
- 手沒舉過頭（只舉到肩高）；腳開不夠；節奏亂、手腳不同步；落地膝蓋鎖死或內夾。（由 ACE 要領反推）

### 4.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 雙門檻計次（手） | 肩外展角 = angle(髖, 肩, 腕)（左右平均） | 「開」> 140°（手過頭），「合」< 40° | 提案起始值 |
| 雙門檻計次（腳） | 兩踝距離 / 兩肩距離 | 「開」> 1.2；「合」< 0.7 | ACE「與肩同寬」；數值為提案起始值 |
| 手過頭 | 兩腕 y 高於鼻子 y | 開的狀態必須成立 | 提案起始值 |
| 手腳同步 | 手開/腳開到達時間差 | > 0.15 s 提醒 | 提案起始值 |

- 一次計數 = 「手開 AND 腳開」→「手合 AND 腳合」完整循環。
- **建議鏡頭**：**正面全身**。Chung et al. 2022 的影片測試中，開合跳是所有動作裡關鍵點偵測最好的（MoveNet PDJ ≈ 91%），因為沒有自我遮擋。
- **MoveNet 看不到的**：落地是否用前腳掌、膝蓋是否微彎緩衝（正面看不準）、膝內夾（正面 2D 效度差）。

### 4.4 參考示範影片建議（目視判斷）
- **首選**：`jumping_jacks/jumping_jacks_front_emily_yt-WxfSl-MV8_Y.mp4` — 正面全身、背景單純、手明顯過頭。
- **次選**：`jumping_jacks_front_sandburg_yt-GcfADxQr0kI.mp4` — 示範標準，但右緣有鏡子反射；`jumping_jacks_front_wabba` 人物在畫面中偏小、開頭結尾有字卡，需剪掉。

### 4.5 來源
- ACE HIIT for Beginners（Jumping Jacks）：https://www.acefitness.org/resources/pros/expert-articles/5880/a-basic-high-intensity-interval-training-routine-for-beginning-exercisers/
- ACE Youth Fitness: Weight-bearing Exercises（腳與肩同寬、手過頭）：https://www.acefitness.org/resources/everyone/blog/5056/youth-fitness-weight-bearing-exercises/
- Chung et al. 2022：https://www.mdpi.com/1999-5903/14/12/380

---

## 5. 高抬腿 High Knees

### 5.1 正確要領
- 原地跑，交替把膝蓋抬高、**大腿抬到與地面平行**（NSCA 高抬腿 drill：lead leg 的膝蓋上抬使大腿與地面平行；支撐腿完全伸直）。
- 手臂配合擺動（ACE：像跑步一樣擺臂；NSCA：手往前到下巴、往後到髖後）。
- 軀幹直立、面向前方。（NSCA）

### 5.2 常見錯誤
- 膝抬不夠高（大腿低於水平）；軀幹後仰或前彎；只有腳在動、手沒擺；速度太快導致高度掉。

### 5.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 抬腿高度 | 側拍：髖角 = angle(肩, 髖, 膝)；正面：膝 y 相對髖 y | 側拍髖角 ≤ 100°（≈大腿水平）；正面：膝 y ≥ 髖 y − 0.1 軀幹長 | 「大腿平行地面」為 **NSCA 標準**；數值換算為提案起始值 |
| 雙門檻計次（每腿） | 單腿：膝 y 相對髖 y（正規化） | 上：膝高於「髖下 0.15 軀幹長」；下：膝低於「髖下 0.5 軀幹長」 | 提案起始值 |
| 計次規則 | 左右各完成一次上→下 | 2 次高抬 = 1 rep（ACE 15 分鐘 drill 定義） | **來源定義**（ACE） |
| 軀幹直立 | 軀幹傾角 | > 15° 提醒 | 提案起始值 |
| 節奏 | 每秒抬腿次數 | 記錄即可，不判對錯 | — |

- **建議鏡頭**：**側面**看大腿角度最準；正面可計次，但大腿是朝鏡頭方向抬，2D 高度會被前縮低估。
- **MoveNet 看不到的**：是否前腳掌著地、腳踝彈性；側拍時遠側腿被遮擋，左右計次可能漏算。

### 5.4 參考示範影片建議（目視判斷）
- **側面首選**：`high_knees/high_knees_side_sandburg_yt-640LLT6wVXo.mp4` — 側拍、示範者為 CSCS，膝高接近髖高；畫面右緣有鏡子反射需鎖定主角。
- **正面**：`high_knees/high_knees_front_experiencelife_yt-VGb_fJ81yWc.mp4` — 白底乾淨，但只有 7.5 s。

### 5.5 來源
- NSCA High Knee Drills（摘自 *Developing Speed*）：https://www.nsca.com/education/articles/kinetic-select/high-knee-drills/
- ACE Rev up Your Cardio With This 15-Minute Drill（High Knees：2 次 = 1 rep）：https://www.acefitness.org/resources/everyone/blog/5430/rev-up-your-cardio-with-this-15-minute-drill/
- ACE Boost Your Metabolism With This HIIT Circuit（High Knee）：https://www.acefitness.org/resources/pros/expert-articles/5427/boost-your-metabolism-with-this-hiit-circuit/

---

## 6. 登山者 Mountain Climbers

### 6.1 正確要領（ACE）
- 從高棒式（手撐地）開始，**肩膀疊在手的正上方**，核心收緊、軀幹僵直。
- 交替把膝蓋往胸口帶，後腿完全伸直。
- **髖與肩保持一直線**，不要把重心全壓到前腳。
- 在保持軀幹穩定的前提下越快越好。

### 6.2 常見錯誤
- 臀部翹高或塌腰；肩膀跑到手的後方/前方；膝蓋沒帶到胸口（幅度太小）；重心前移壓在前腳。

### 6.3 MoveNet 可量測準則
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 雙門檻計次（每腿） | 髖角 = angle(肩, 髖, 膝)（各腿） | 收腿 < 90°；伸腿 > 150° | 提案起始值 |
| 計次規則 | 左右各收一次 = 1 rep（或每腿 1 下，需在 UI 寫清楚） | — | 定義需與使用者約定 |
| 肩在手上方 | 側拍：肩 x 與腕 x 差 / 軀幹長 | 差的絕對值 < 0.25 | ACE 要領；數值為提案起始值 |
| 髖位置（翹臀/塌腰） | 伸直腿那側 angle(肩, 髖, 踝) | 155°–195° | 提案起始值 |

- **建議鏡頭**：**正側面、低機位**。
- **MoveNet 看不到的**：脊椎彎曲；側拍時遠側腿嚴重遮擋（兩腿在 2D 上重疊，左右腿容易標錯 → 計次可能錯）；速度很快時關鍵點會模糊抖動。

### 6.4 參考示範影片建議（目視判斷）
- **首選**：`mountain_climbers/mountain_climbers_side_hybridfitness_yt-n9Tk5m1aATs.mp4` — 純側面、肩在手上方、背部平直，最接近 ACE 描述；開頭與結尾有站立講解，需剪掉。
- 次選：`mountain_climbers_34side_sandburg`（3/4 側、CSCS 示範，但旁邊鏡子同時出現反射人影）。`34front_emily` 角度偏斜、腿常被身體擋住，不建議當標準。

### 6.5 來源
- ACE Mountain Climbers：https://www.acefitness.org/resources/everyone/exercise-library/258/mountain-climbers/
- ACE 10-minute Core Workout（Mountain Climber：髖與肩成一線）：https://www.acefitness.org/resources/everyone/blog/5602/10-minute-core-workout/
- ACE HIIT Circuit（肩疊在手上方）：https://www.acefitness.org/resources/pros/expert-articles/5427/boost-your-metabolism-with-this-hiit-circuit/

---

## 7. 平板支撐 Plank（前臂撐）

### 7.1 正確要領（ACE Front Plank）
- 前臂撐地、**手肘在肩膀正下方**，掌心朝下。
- 股四頭肌收緊使腿伸直、腳尖勾起；核心收緊讓軀幹僵直。
- 抬起身體後**避免下背塌陷（拱）、臀部抬高、膝蓋彎曲**；不要聳肩。
- 持續呼吸，維持指定時間（ACE 寫 5 秒以上）。

### 7.2 常見錯誤
- 塌腰；翹臀；膝彎；聳肩；肩膀不在手肘正上方；憋氣。

### 7.3 MoveNet 可量測準則（計時，不計次）
| 準則 | 計算 | 門檻 | 來源 / 狀態 |
|---|---|---|---|
| 身體直線 | angle(肩, 髖, 踝) | 165°–190° 為 OK | 提案起始值 |
| 塌腰 vs 翹臀方向 | 髖點在「肩-踝連線」上方或下方的距離 / 軀幹長 | 下方 > 0.10 = 塌腰；上方 > 0.15 = 翹臀 | 提案起始值 |
| 膝伸直 | angle(髖, 膝, 踝) | > 160° | 提案起始值 |
| 肘在肩下 | 側拍：肩 x 與肘 x 差 / 軀幹長 | 差的絕對值 < 0.2 | ACE 要領；數值為提案起始值 |
| 計時規則 | 以上全部 OK 才計時；不合格連續 > 1 s 暫停計時並提醒 | — | 提案 |
| 有效時間 | — | ≥ 5 s 才算一次有效 plank | **ACE 來源值**（5+ 秒） |

- **建議鏡頭**：**正側面、鏡頭約地面到髖高**。
- **MoveNet 看不到的**：腰椎局部前凸（只看到肩-髖-踝的整體線）、骨盆前後傾、聳肩、呼吸是否憋氣。

### 7.4 參考示範影片建議（目視判斷）
- **首選**：`plank/plank_side_experiencelife_yt-EvNPYh3OMKw.mp4` — 白底、正側面、肘在肩下、身體直線清楚（只有 7.3 s，當靜態參考夠用）。
- **次選**：`plank/plank_side_tgrip_yt-DlZQ45F1wD0.mp4` — 正側面、時間較長，但背景器材多、結尾有 logo 字卡。

### 7.5 來源
- ACE Front Plank：https://www.acefitness.org/resources/everyone/exercise-library/32/front-plank/

---

## 8. 參考示範總表（目視判斷，未經 MoveNet 實跑）
| 動作 | 建議參考影片 | 鏡頭 | 備註 |
|---|---|---|---|
| 二頭彎舉 | bicep_curl_34side_dumbbell_kimmerle | 3/4 側 | 白底全身，最乾淨 |
| 深蹲 | squat_side_bodyweight_barbelllogic（教學）＋ squat_34front_bodyweight_kimmerle（抽點） | 側 / 3/4 前 | Barbell Logic 有字幕要領 |
| 伏地挺身 | push_up_front_pushup_barbelllogic（教學用） | 正面＋一段側面 | **建議自行補錄標準側拍** |
| 開合跳 | jumping_jacks_front_emily | 正面 | — |
| 高抬腿 | high_knees_side_sandburg | 側 | 有鏡子反射需鎖定主角 |
| 登山者 | mountain_climbers_side_hybridfitness | 側 | 頭尾講解需剪掉 |
| 平板支撐 | plank_side_experiencelife | 側 | 白底 |

所有影片皆為 YouTube CC BY，使用時需標註頻道與連結（見 03_測試影片/SOURCES.md）。

## 9. 下一步（校正流程建議）
1. 用上表參考影片跑 MoveNet，輸出每幀角度 CSV。
2. 人工標記每一次的「頂/底」時間點，取各角度的分佈（例如頂端肘角的第 5 百分位、底端的第 95 百分位）作為門檻。
3. 在其他同動作影片上驗證計次誤差（OBO accuracy），再寫回本文件，並把「提案起始值」改成「已校正值（附 log 路徑）」。
