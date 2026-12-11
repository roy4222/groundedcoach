# X0_mendeley：Mendeley 七動作資料集 → 可重跑的評估資料（ROY-609）

> 狀態：清單、切分、四個動作的骨架快取、彎舉與深蹲的切每一下、50 下抽查都已完成。抽查由 Claude 判斷（Boss 12/11 決定不做人工複核），正確率 18%。
> 肩推、划船的計次等 ROY-613／614 的動作外掛（PM 12/11 同意）。

## Question

公開資料集（Mendeley 七動作、整支影片好／壞標籤）能不能變成一行指令就重跑的評估資料：清單、依受試者切分、
骨架快取、切每一下，給 X2（規則 P／R／F1）、X1b（決策模型比較）用。門檻：切每一下的 50 下抽查正確率 ≥90%（Boss 12/11 決定改由 Claude 判斷，不做人工複核）。

## Setup

| Item | Value |
|---|---|
| machine | 桌機 WSL2，x86-64 12 核、23 GiB RAM，ORT 跑 CPU（票上原寫 Mac mini，主腦改派桌機） |
| network | n/a（資料集先由 PM 用瀏覽器下載；執行時不連網） |
| versions | Linux 6.6.87.2-microsoft-standard-WSL2、Python 3.13.12、onnxruntime 1.31.1、opencv 5.0.0、numpy 2.5.4；MoveNet Thunder float32 onnx（sha256 前 16 碼 `27b253e0606fc955`） |
| date | 2026-12-11（UTC+8） |
| commit | 骨架快取填滿：`11f0c61`～`a9bc093`（姿勢算法沒變，審查 r1 已核對）；最後一次全量 build：`2540e05`；分段起點檢查（`raw/rep_phase_check.md`、下方逐筆表）：`5a4e2e2+dirty`（在提交前的工作目錄跑，腳本隨 `5a4e2e2` 提交）；50 下抽查計分：`5a4e2e2`（`raw/review.csv` 隨這個 commit 提交） |

### 重跑方式

取得資料（Mendeley 下載頁有 Cloudflare 人機驗證，要用瀏覽器下載）：

```bash
mkdir -p ~/gc-mendeley/raw ~/gc-mendeley/extracted   # 放 Dataset Exercise Quality-wise.zip 到 raw/
echo "49ab2791bdbd2a830cad2f4956f6dadaa10b305c5ceece8918cc8adb6dd9b102  Dataset Exercise Quality-wise.zip" \
  | (cd ~/gc-mendeley/raw && sha256sum -c -)
unzip -q ~/gc-mendeley/raw/'Dataset Exercise Quality-wise.zip' -d ~/gc-mendeley/extracted
```

產生評估資料（第一次填快取時用 4 個程序、各 `GC_ORT_THREADS=3`、每次一個動作；之後規定最多 2 個程序）：

```bash
export GC_DATA_DIR=$HOME/groundedcoach-data GC_POSE_MODEL=thunder   # 模型檔在 $GC_DATA_DIR/models/models/115T/
uv run python -m groundedcoach.evalkit.build \
  --root "$HOME/gc-mendeley/extracted/Dataset Exercise Quality-wise" \
  --exercises bicep_curl,squat,shoulder,back \
  --out "$HOME/gc-mendeley/runs/x0" --cache-dir "$HOME/gc-mendeley/runs/pose_cache"
```

輸出：`manifest.csv`、`rejects.csv`、`videos.csv`、`reps.csv`、`summary.json`、`spotcheck/`、`pose_cache/<姿勢模型>/*.npz`。
分段起點檢查：`uv run python experiments/X0_mendeley/rep_phase_check.py <資料集根目錄> ~/gc-mendeley/runs/x0 ~/gc-mendeley/runs/pose_cache`。


### 資料集與授權

- 名稱：A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad Form Labels，版本 3（2026-08-10 發布）
- DOI：[10.17632/kgbb3yn47p.3](https://doi.org/10.17632/kgbb3yn47p.3)；頁面：<https://data.mendeley.com/datasets/kgbb3yn47p/3>
- 授權：[CC BY 4.0](http://creativecommons.org/licenses/by/4.0)（Mendeley API 的 `data_licence` 欄位）
- 引用：Sai Prashanth, D., Kamath, P., Bhandary, R., Pai, S. A., PN, P., P, A., & Mashetty, A. (2026).
  *A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad Form Labels* (Version 3) [Data set].
  Mendeley Data. https://doi.org/10.17632/kgbb3yn47p.3
- 我們做的改動：沒有改任何影片。只解壓、從檔名與資料夾讀標籤、用姿勢模型算關鍵點。
  影片、解壓後的資料、關鍵點快取、抽查縮圖都不進 repo。
- 取得：`Dataset Exercise Quality-wise.zip`，3,113,469,788 bytes，
  sha256 `49ab2791bdbd2a830cad2f4956f6dadaa10b305c5ceece8918cc8adb6dd9b102`（和 Mendeley API 公布的一致，`sha256sum -c` 回 OK）。
  網站下載有 Cloudflare 人機驗證，由 PM 用瀏覽器下載；放在桌機 `~/gc-mendeley/raw/`，解壓到 `~/gc-mendeley/extracted/`。
- 資料集本身已經對人臉（部分影片連身體與啞鈴）打馬賽克，見下方「處理失敗與註記」。


### 動作對照（第一步確認）

| 資料夾 | 是什麼 | 依據 |
|---|---|---|
| `back` | 俯身啞鈴划船（bent-over dumbbell row） | 資料集說明原文列出 "bent-over dumbbell row (back)"；抽 subject_001 good/side 四幀目視：彎腰、單手往上拉 |
| `shoulder` | 站姿啞鈴肩推（standing dumbbell shoulder press） | 資料集說明原文 "standing dumbbell shoulder press"；抽 subject_001 good/front 四幀目視：雙手啞鈴推過頭 |
| `bicep_curl` | 左右交替啞鈴彎舉 | 資料集說明 "alternating dumbbell bicep curl" |
| `squat` | 徒手深蹲 | 資料集說明 "bodyweight squat" |

不處理（票上「不做什麼」）：`abs`、`push_up`、`tricep`。


## Numbers

原始檔（`experiments/X0_mendeley/raw/`，最後一次全量 build 的輸出，沒有影片與絕對路徑）：`manifest.csv`、`rejects.csv`、`videos.csv`、`reps.csv`、`summary.json`、`review.csv`（AI 判斷）、`rep_phase_check.md`。

### 清單統計

資料夾結構：`<動作>/<good|bad>/<front|side|diagonal>/subject_<三碼>_<動作>_<好壞>_<視角>.mp4`。影片 810×1440 直式、15 fps，每支約 32 秒（470–510 幀）。

全部七個動作：1,042 支、26 人。說明寫的「26 人、7 個動作、3 個視角」對得上；
但理論上 26×7×2×3＝1,092 支，實際少 50 支：

| 缺的部分 | 支數 |
|---|---:|
| 受試者 25：abs、back、bicep_curl、push_up、shoulder、squat 全缺（各 6 支） | 36 |
| 受試者 26：back、push_up 全缺（各 6 支） | 12 |
| 受試者 25：tricep 的 good/side、bad/side | 2 |

我們用的四個動作（`--exercises bicep_curl,squat,shoulder,back`）：594 支、25 人。

| 動作 | 好壞 | front | side | diagonal | 小計 | 人數 |
|---|---|---:|---:|---:|---:|---:|
| back | good | 24 | 24 | 24 | 72 | 24 |
| back | bad | 24 | 24 | 24 | 72 | 24 |
| bicep_curl | good | 25 | 25 | 25 | 75 | 25 |
| bicep_curl | bad | 25 | 25 | 25 | 75 | 25 |
| shoulder | good | 25 | 25 | 25 | 75 | 25 |
| shoulder | bad | 25 | 25 | 25 | 75 | 25 |
| squat | good | 25 | 25 | 25 | 75 | 25 |
| squat | bad | 25 | 25 | 25 | 75 | 25 |
| 合計 |  | 198 | 198 | 198 | 594 | 25 |

同一組（受試者、動作、好壞、視角）沒有重複的檔。


### 處理失敗與註記

- 檔名筆誤 1 支：`bicep_curl/good/side/subject_003_bicep_good_side.mp4`（檔名寫 `bicep`）。
  三層資料夾都是 bicep_curl/good/side，依資料夾收下並註記（`summary.json` 的 `notes`）。
  沒有資料夾佐證的同類筆誤照樣擋下（`tests/evalkit/test_manifest.py`）。
- 大範圍馬賽克：例如 `bicep_curl/bad/diagonal/subject_001_bicep_curl_bad_diagonal.mp4`，
  大部分時間整個身體都被模糊，姿勢模型抓不到人。每支影片的關鍵點平均信心在 `videos.csv` 的 `mean_kp_conf`。
  四個動作 594 支：最小 0.218、p10 0.498、中位數 0.668、p90 0.751、最大 0.82；低於 0.3 的 4 支：
  `subject_001_bicep_curl_bad_diagonal`（0.218）、`subject_001_back_good_side`（0.266）、
  `subject_007_back_bad_side`（0.283）、`subject_008_bicep_curl_bad_side`（0.299）；低於 0.4 的 21 支。
- 解碼或模型失敗的影片：0 支（`summary.json` 的 `failed` 是空的）。
- **內容完全相同的影片：19 組、39 支**（快取依影片內容 sha256，`summary.json` 的 `duplicate_content`）。
  檔案逐位元相同、標籤卻不同，評估時不能照標籤用：

  | 類型 | 組 | 例子 |
  |---|---:|---|
  | 同一人同視角，好、壞各一份 | 10 | subject_016 shoulder side、subject_017 bicep_curl diagonal、subject_021／024 bicep_curl side、subject_003 squat diagonal、subject_023 多組 |
  | 同一人、不同視角 | 2 | subject_023 back bad_diagonal＝bad_side＝good_diagonal；subject_023 shoulder bad_diagonal＝good_front |
  | 不同人共用同一支片 | 5 | 005＝006 squat（good、bad side 各一組）、015＝026 bicep_curl side（good、bad 各一組）、019＝020 back bad diagonal |
  | 不同人、而且好壞不同 | 1 | subject_026 squat bad side＝subject_015 squat good side |
  | 不同動作 | 1 | subject_007 back bad diagonal＝subject_007 squat good diagonal |

  不同人共用的片會讓 train／test 外洩：005、020 在 test，006、019 在 train。
  **處理（PM 代 Boss 12/11 決定）：19 組 39 支整組排除，不進計次，也不進 X2 評估。**
  `videos.csv` 的 `excluded` 欄標 `duplicate_content`；`summary.json` 的 `n_usable`＝555（594 − 39）。
  各動作可用／全部：back 136／144、bicep_curl 136／150、shoulder 144／150、squat 139／150。

  排除的 19 組：

  | 組 | 影片（內容逐位元相同） |
  |---:|---|
  | 1 | `back/bad/diagonal/subject_007_back_bad_diagonal.mp4`<br>`squat/good/diagonal/subject_007_squat_good_diagonal.mp4` |
  | 2 | `back/bad/diagonal/subject_019_back_bad_diagonal.mp4`<br>`back/bad/diagonal/subject_020_back_bad_diagonal.mp4` |
  | 3 | `back/bad/diagonal/subject_023_back_bad_diagonal.mp4`<br>`back/bad/side/subject_023_back_bad_side.mp4`<br>`back/good/diagonal/subject_023_back_good_diagonal.mp4` |
  | 4 | `back/bad/front/subject_023_back_bad_front.mp4`<br>`back/good/front/subject_023_back_good_front.mp4` |
  | 5 | `bicep_curl/bad/diagonal/subject_017_bicep_curl_bad_diagonal.mp4`<br>`bicep_curl/good/diagonal/subject_017_bicep_curl_good_diagonal.mp4` |
  | 6 | `bicep_curl/bad/front/subject_023_bicep_curl_bad_front.mp4`<br>`bicep_curl/good/front/subject_023_bicep_curl_good_front.mp4` |
  | 7 | `bicep_curl/bad/side/subject_015_bicep_curl_bad_side.mp4`<br>`bicep_curl/bad/side/subject_026_bicep_curl_bad_side.mp4` |
  | 8 | `bicep_curl/bad/side/subject_021_bicep_curl_bad_side.mp4`<br>`bicep_curl/good/side/subject_021_bicep_curl_good_side.mp4` |
  | 9 | `bicep_curl/bad/side/subject_023_bicep_curl_bad_side.mp4`<br>`bicep_curl/good/side/subject_023_bicep_curl_good_side.mp4` |
  | 10 | `bicep_curl/bad/side/subject_024_bicep_curl_bad_side.mp4`<br>`bicep_curl/good/side/subject_024_bicep_curl_good_side.mp4` |
  | 11 | `bicep_curl/good/side/subject_015_bicep_curl_good_side.mp4`<br>`bicep_curl/good/side/subject_026_bicep_curl_good_side.mp4` |
  | 12 | `shoulder/bad/diagonal/subject_023_shoulder_bad_diagonal.mp4`<br>`shoulder/good/front/subject_023_shoulder_good_front.mp4` |
  | 13 | `shoulder/bad/side/subject_016_shoulder_bad_side.mp4`<br>`shoulder/good/side/subject_016_shoulder_good_side.mp4` |
  | 14 | `shoulder/bad/side/subject_023_shoulder_bad_side.mp4`<br>`shoulder/good/side/subject_023_shoulder_good_side.mp4` |
  | 15 | `squat/bad/diagonal/subject_003_squat_bad_diagonal.mp4`<br>`squat/good/diagonal/subject_003_squat_good_diagonal.mp4` |
  | 16 | `squat/bad/side/subject_005_squat_bad_side.mp4`<br>`squat/bad/side/subject_006_squat_bad_side.mp4` |
  | 17 | `squat/bad/side/subject_023_squat_bad_side.mp4`<br>`squat/good/side/subject_023_squat_good_side.mp4` |
  | 18 | `squat/bad/side/subject_026_squat_bad_side.mp4`<br>`squat/good/side/subject_015_squat_good_side.mp4` |
  | 19 | `squat/good/side/subject_005_squat_good_side.mp4`<br>`squat/good/side/subject_006_squat_good_side.mp4` |


### 依受試者切 train／test

`split_by_subject`：seed 609、test 30%，同一人的所有影片都在同一邊。名單（`summary.json` 的 `split`）：
- train（17 人）：1, 2, 6, 7, 8, 9, 10, 11, 12, 15, 16, 18, 19, 21, 23, 24, 26
- test（8 人）：3, 4, 5, 13, 14, 17, 20, 22
- 注意上一段「不同人共用同一支片」：005／006、019／020 跨兩邊。


### 彎舉切點：先跑 5 支（票上的已知風險）

期中的計次在 `side_policy=min` 時取兩側較小的肘角。資料集的彎舉是左右交替，所以先用 5 支
（`bicep_curl/bad/diagonal/subject_001`–`005`，MoveNet Thunder，期中 hysteresis 計次重播快取）比較 `min`／只看左手／只看右手：

| 影片 | min 計入／事件 | left 計入／事件 | right 計入／事件 |
|---|---:|---:|---:|
| subject_001 | 0／3 | 0／1 | 0／3 |
| subject_002 | 4／8 | 4／6 | 0／2 |
| subject_003 | 10／16 | 8／8 | 3／10 |
| subject_004 | 9／11 | 4／4 | 5／8 |
| subject_005 | 12／12 | 6／6 | 6／10 |

- `min` 切出來的是「每隻手彎一次算一下」，每下附側別；subject_004、005 的每一段起訖和 left／right 單獨跑的結果相同，
  subject_003 的左手段落也完全相同。分側計次不會切得更好，所以**不改成分側計次**。
- 真正的問題：斜角時遠側手臂追不準（subject_002、003 的右手），以及大範圍馬賽克（subject_001）。
- 這 5 支只看了切點是否一致，沒有人工真值；切點是否正確以下方 50 下抽查為準。


### 每支影片數到幾下

用 ROY-684 的 `FrameProcessor` 重播骨架快取（`evalkit/segment.py`，期中 hysteresis 計次、`side_policy=min`），
只算沒失敗、沒排除的影片。重播和直接分析影片切出的每一下完全相同（`tests/evalkit/test_segment.py`）。

- 彎舉 136 支、深蹲 139 支（扣掉重複排除的 14、11 支）；肩推 144 支、划船 136 支標 `no_plugin`，還沒計次。
- 共切出 3,121 下，計入 2,289 下；沒計入的原因：partial_range 754、low_confidence 49、paused 18、too_slow 11。
- 每支計入幾下（欄＝下數，格＝幾支影片）：

| 動作 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 27 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bicep_curl | 13 | 3 | 6 | 9 | 7 | 7 | 7 | 7 | 9 | 7 | 12 | 7 | 11 | 8 | 7 | 3 | 3 | 4 | 2 | 1 | 2 | 1 |
| squat | 20 | 6 | 6 | 4 | 6 | 3 | 7 | 4 | 8 | 6 | 9 | 9 | 14 | 16 | 5 | 9 | 3 | 3 | 1 | 0 | 0 | 0 |

- 彎舉：中位數 8.5、平均 8.42、0 下 13 支；深蹲：中位數 9、平均 8.23、0 下 20 支。
  彎舉一下＝一隻手彎一次（左右交替，見「彎舉切點」），所以下數約是每手次數的兩倍。
- 0 下的影片多半是大範圍馬賽克、遠側手臂追不到，或壞動作的幅度不足（partial_range）；逐支原因要等抽查與 X2 再看。


### 第二次執行（讀快取）的時間

四個動作全量（594 支），快取先以 4 個程序各跑一個動作填滿（每個動作 2,537–2,782 s，0 失敗），再用「重跑方式」的指令連跑兩次：

| 次 | 輸出最後一行 | 牆鐘 | 結束碼 |
|---|---|---:|---:|
| 1 | `x0: videos=594 cache_hits=594 cache_misses=0 failed=0 elapsed=1.8s` | 2.17 s | 0 |
| 2 | `x0: videos=594 cache_hits=594 cache_misses=0 failed=0 elapsed=1.6s` | 1.92 s | 0 |

快取檔 574 個（594 支扣掉內容重複的 20 支）。

加上計次與抽查頁之後（`41fe48b` 之後的版本，桌機單程序）：第一次 20.84 s、第二次 19.50 s，兩次都是
`x0: videos=594 cache_hits=594 cache_misses=0 failed=0`、rc=0；時間大多花在重播 275 支影片的計次（不跑姿勢模型）。桌機冒煙測試（2 支期中影片、MoveNet Thunder）：第一次 27.32 s、第二次 0.41 s。


### 分段起點是不是偏晚（程式觀察，不是人工標註）

PM 12/11 看抽查縮圖：深蹲 21 下（id 30–50）幾乎每下的起點、中點兩張都已經蹲著，只有終點站著。
用 `rep_phase_check.py` 從骨架快取核對膝角（計次用的值）和髖高（`hip_y_norm`，以軀幹長為單位，比較不受正面拍攝影響），
只讀 review.csv 的 id 與時間：

| 動作 | 下數 | 計次角度中位數 起／中／終 | 髖部下降比例中位數 起／中／終（0＝站姿，1＝這一下最低） |
|---|---:|---|---|
| bicep_curl（肘角） | 29 | 156.4°／41.2°／166.0° | — |
| squat（膝角）front | 11 | 全部 21 下：158.8°／98.9°／167.5° | 0.34／0.89／0.18 |
| squat diagonal | 4 | 同上 | 0.24／0.96／0.14 |
| squat side | 6 | 同上 | 0.13／0.94／0.04 |

- 縮圖確實是那一幀（逐幀解碼和跳到第 N 幀逐像素相同）；快取也沒錯（id 40 那支重算一次，膝角逐幀相同）。
- **中點、終點對得上**：中點膝角約 99°、髖部在最低點附近（0.89–0.96）；終點膝角約 168°、髖部回到站姿附近（0.04–0.18）。
- **起點對不上**：膝角讀到 ≥150°（計次以為還站著），髖部卻已下降 13%（側面）到 34%（正面）。正面拍攝時大腿朝鏡頭彎，
  畫面上的膝角要蹲很深才變小，計次的起點就被推遲。AI 看縮圖：21 下有 20 下起點已經蹲著或半蹲（見下方抽查），
  比髖高量到的更晚；髖高和膝角來自同一組關鍵點，深蹲時本身不穩（id 40 起點後 0.27 s 膝角在 89°、122°、81° 間跳），所以程式量的是下限。
- 這段只說明 X0 的分段時間點；要不要改計次門檻或改用髖高，不在這張票。

逐筆（`raw/rep_phase_check.md`）：

| id | 影片 | 第幾下 | 起點角度 | 中點角度 | 終點角度 | 動作開始→起點 (s) | 髖部下降 起/中/終 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | `subject_006_bicep_curl_bad_diagonal.mp4` | 1 | 139 | 52 | 158 | — | — / — / — |
| 2 | `subject_007_bicep_curl_bad_diagonal.mp4` | 18 | 152 | 66 | 150 | 0.0 | — / — / — |
| 3 | `subject_013_bicep_curl_bad_diagonal.mp4` | 6 | 156 | 67 | 158 | 0.07 | — / — / — |
| 4 | `subject_016_bicep_curl_bad_diagonal.mp4` | 16 | 153 | 85 | 170 | 0.0 | — / — / — |
| 5 | `subject_020_bicep_curl_bad_diagonal.mp4` | 20 | 158 | 103 | 158 | 0.0 | — / — / — |
| 6 | `subject_001_bicep_curl_bad_front.mp4` | 2 | 162 | 2 | 173 | 0.0 | — / — / — |
| 7 | `subject_008_bicep_curl_bad_front.mp4` | 10 | 156 | 124 | 165 | 0.0 | — / — / — |
| 8 | `subject_009_bicep_curl_bad_front.mp4` | 16 | 171 | 3 | 178 | 0.07 | — / — / — |
| 9 | `subject_011_bicep_curl_bad_front.mp4` | 7 | 155 | 11 | 174 | 0.0 | — / — / — |
| 10 | `subject_020_bicep_curl_bad_front.mp4` | 14 | 165 | 67 | 174 | 0.0 | — / — / — |
| 11 | `subject_005_bicep_curl_bad_side.mp4` | 9 | 161 | 48 | 166 | 0.0 | — / — / — |
| 12 | `subject_007_bicep_curl_bad_side.mp4` | 13 | 152 | 67 | 162 | 0.07 | — / — / — |
| 13 | `subject_014_bicep_curl_bad_side.mp4` | 7 | 159 | 74 | 166 | 0.0 | — / — / — |
| 14 | `subject_006_bicep_curl_good_diagonal.mp4` | 9 | 153 | 38 | 171 | 0.0 | — / — / — |
| 15 | `subject_012_bicep_curl_good_diagonal.mp4` | 4 | 153 | — | 157 | 0.07 | — / — / — |
| 16 | `subject_013_bicep_curl_good_diagonal.mp4` | 6 | 158 | 35 | 166 | 0.07 | — / — / — |
| 17 | `subject_023_bicep_curl_good_diagonal.mp4` | 12 | 154 | 51 | 169 | 0.0 | — / — / — |
| 18 | `subject_001_bicep_curl_good_front.mp4` | 15 | 154 | 18 | 161 | 0.0 | — / — / — |
| 19 | `subject_006_bicep_curl_good_front.mp4` | 3 | 172 | 8 | 178 | 0.0 | — / — / — |
| 20 | `subject_011_bicep_curl_good_front.mp4` | 4 | 167 | 19 | 169 | 0.0 | — / — / — |
| 21 | `subject_013_bicep_curl_good_front.mp4` | 10 | 156 | 41 | 174 | 0.0 | — / — / — |
| 22 | `subject_013_bicep_curl_good_front.mp4` | 11 | 175 | 5 | 163 | 0.07 | — / — / — |
| 23 | `subject_014_bicep_curl_good_front.mp4` | 9 | 152 | 6 | 174 | 0.0 | — / — / — |
| 24 | `subject_017_bicep_curl_good_front.mp4` | 3 | 165 | 13 | 165 | 0.07 | — / — / — |
| 25 | `subject_021_bicep_curl_good_front.mp4` | 12 | 162 | 13 | 171 | 0.0 | — / — / — |
| 26 | `subject_024_bicep_curl_good_front.mp4` | 17 | 160 | 5 | 171 | 0.07 | — / — / — |
| 27 | `subject_005_bicep_curl_good_side.mp4` | 2 | 155 | — | 161 | 0.0 | — / — / — |
| 28 | `subject_006_bicep_curl_good_side.mp4` | 1 | 153 | 134 | 157 | 0.0 | — / — / — |
| 29 | `subject_008_bicep_curl_good_side.mp4` | 1 | 160 | 60 | 163 | 0.0 | — / — / — |
| 30 | `subject_026_squat_bad_diagonal.mp4` | 2 | 179 | 62 | 170 | 0.0 | 0.19 / 0.97 / 0.18 |
| 31 | `subject_003_squat_bad_front.mp4` | 9 | 155 | 126 | 170 | 0.07 | 0.53 / 0.54 / 0.18 |
| 32 | `subject_010_squat_bad_front.mp4` | 13 | 168 | 131 | 167 | 0.0 | 0.47 / 0.85 / 0.6 |
| 33 | `subject_011_squat_bad_front.mp4` | 10 | 150 | 137 | 156 | 0.0 | 0.49 / 0.86 / 0.03 |
| 34 | `subject_016_squat_bad_front.mp4` | 5 | 151 | 127 | 170 | 0.0 | 0.28 / 1.0 / 0.23 |
| 35 | `subject_019_squat_bad_front.mp4` | 3 | 173 | 136 | 176 | 0.0 | 0.86 / 0.57 / 0.08 |
| 36 | `subject_013_squat_bad_side.mp4` | 8 | 153 | 76 | 171 | 0.0 | 0.16 / 1.0 / 0.04 |
| 37 | `subject_024_squat_bad_side.mp4` | 9 | 163 | 37 | 177 | 0.0 | 0.06 / 0.65 / 0.33 |
| 38 | `subject_002_squat_good_diagonal.mp4` | 9 | 174 | 100 | 177 | 0.0 | 0.27 / 0.9 / 0.09 |
| 39 | `subject_009_squat_good_diagonal.mp4` | 10 | 159 | 96 | 163 | 0.0 | 0.65 / 0.96 / 0.46 |
| 40 | `subject_013_squat_good_diagonal.mp4` | 4 | 161 | 64 | 174 | 0.0 | 0.21 / 1.0 / 0.06 |
| 41 | `subject_001_squat_good_front.mp4` | 2 | 156 | 98 | 168 | 0.0 | 0.11 / 1.0 / 0.06 |
| 42 | `subject_003_squat_good_front.mp4` | 6 | 150 | 127 | 157 | 0.0 | 0.32 / 0.79 / — |
| 43 | `subject_006_squat_good_front.mp4` | 4 | 161 | 143 | 159 | 0.07 | 0.23 / 0.89 / 0.28 |
| 44 | `subject_007_squat_good_front.mp4` | 5 | 155 | 156 | 165 | 0.0 | 0.34 / 0.97 / 0.2 |
| 45 | `subject_014_squat_good_front.mp4` | 9 | 153 | 134 | 165 | 0.0 | 0.46 / 1.0 / 0.13 |
| 46 | `subject_019_squat_good_front.mp4` | 5 | 168 | — | 151 | 0.07 | 0.1 / 1.0 / 0.18 |
| 47 | `subject_004_squat_good_side.mp4` | 3 | 163 | 83 | 164 | 0.0 | 0.0 / 0.87 / 0.03 |
| 48 | `subject_007_squat_good_side.mp4` | 11 | 159 | 78 | 171 | 0.0 | 0.55 / 0.66 / — |
| 49 | `subject_018_squat_good_side.mp4` | 15 | 157 | 57 | 167 | 0.07 | 0.19 / 1.0 / 0.07 |
| 50 | `subject_019_squat_good_side.mp4` | 8 | 152 | 75 | 164 | 0.07 | 0.1 / 1.0 / 0.03 |

### 50 下抽查

**review.csv 由 Claude 判斷，Boss 12/11 決定不做人工複核**（每列 note 以「AI判斷」開頭）。這不是人工標註。

從全部 3,121 下均勻抽 50 下（seed 609，不篩是否計入），每下起點／中點／終點 3 張縮圖（桌機 `~/gc-mendeley/runs/x0/spotcheck/`，不進 repo）。
判斷標準：起點與終點在預備姿勢（手臂伸直／站直）、中點在動作頂點或最低點，剛好一整下＝ok；切錯、半下、兩下黏住＝wrong。
原本的空白檔留在 `review.orig.csv`；判斷後的檔在 `raw/review.csv`，`score_review` 計分：

| 範圍 | ok | wrong | 沒判斷 | 正確率 |
|---|---:|---:|---:|---:|
| 全部 | 9 | 41 | 0 | **18%**（目標 ≥90%，沒達到） |
| bicep_curl（id 1–29） | 8 | 21 | 0 | 27.6% |
| squat（id 30–50） | 1 | 20 | 0 | 4.8% |

錯的類型（AI 判斷的說法）：深蹲 20 下都是起點偏晚（已蹲低或半蹲）；彎舉 11 下起點已彎起、1 下終點仍彎著、9 下幾乎看不出彎起（半下或幅度不足）。

**彎舉的 AI 判斷和肘角對不上，27.6% 分不出是切錯還是判錯。**
- 彎舉 21 下 wrong 裡，有 16 下和 `raw/rep_phase_check.md` 量到的肘角相反。這個肘角和計次用的是同一個（看得到的兩隻手取較小的，`side_policy=min`）。
  - 判「起點已在彎起位置」的 11 下（id 8、9、10、13、14、18、19、20、23、24、25）：起點肘角 152°–172°，看得到的兩隻手都是伸直的。
  - 判「中點幾乎沒彎起／看不出彎起」的 4 下（id 1、16、21、22）：中點肘角 52°、35°、41°、5°，至少一隻手明顯彎起。
  - 判「終點仍在彎起位置」的 id 17：終點肘角 169°，看得到的兩隻手都是伸直的。
- 照 `raw/reps.csv` 的 `side` 分開算：右手 17 下只有 2 下 ok，左手 12 下有 6 下 ok。
- 抽查頁的標題和 review.csv 都沒有寫這一下是哪隻手。資料集的彎舉左右交替，一下只算一隻手，判讀時不知道該看哪隻手。
- 所以分不出是骨架漏抓了彎起的那隻手（信心低於門檻的一側不會算進最小值），還是判讀看錯了。縮圖只在桌機，這次沒有重判。

| id | 影片 | 第幾下 | verdict | note |
|---:|---|---:|---|---|
| 1 | `subject_006_bicep_curl_bad_diagonal.mp4` | 1 | wrong | AI判斷：半下：中點手臂幾乎沒彎起 |
| 2 | `subject_007_bicep_curl_bad_diagonal.mp4` | 18 | ok | AI判斷：起點垂手、中點彎起、終點垂手，完整一下 |
| 3 | `subject_013_bicep_curl_bad_diagonal.mp4` | 6 | ok | AI判斷：完整一下 |
| 4 | `subject_016_bicep_curl_bad_diagonal.mp4` | 16 | ok | AI判斷：完整一下 |
| 5 | `subject_020_bicep_curl_bad_diagonal.mp4` | 20 | wrong | AI判斷：三張都看不出彎起，不是完整一下 |
| 6 | `subject_001_bicep_curl_bad_front.mp4` | 2 | ok | AI判斷：起點另一手仍在上，但這一下彎起與放下完整 |
| 7 | `subject_008_bicep_curl_bad_front.mp4` | 10 | wrong | AI判斷：半下：中點手臂幾乎沒彎起 |
| 8 | `subject_009_bicep_curl_bad_front.mp4` | 16 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 9 | `subject_011_bicep_curl_bad_front.mp4` | 7 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 10 | `subject_020_bicep_curl_bad_front.mp4` | 14 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 11 | `subject_005_bicep_curl_bad_side.mp4` | 9 | ok | AI判斷：完整一下 |
| 12 | `subject_007_bicep_curl_bad_side.mp4` | 13 | ok | AI判斷：完整一下 |
| 13 | `subject_014_bicep_curl_bad_side.mp4` | 7 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 14 | `subject_006_bicep_curl_good_diagonal.mp4` | 9 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 15 | `subject_012_bicep_curl_good_diagonal.mp4` | 4 | wrong | AI判斷：半下：中點手臂幾乎沒彎起 |
| 16 | `subject_013_bicep_curl_good_diagonal.mp4` | 6 | wrong | AI判斷：半下：中點手臂幾乎沒彎起 |
| 17 | `subject_023_bicep_curl_good_diagonal.mp4` | 12 | wrong | AI判斷：切錯：終點仍在彎起位置 |
| 18 | `subject_001_bicep_curl_good_front.mp4` | 15 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 19 | `subject_006_bicep_curl_good_front.mp4` | 3 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 20 | `subject_011_bicep_curl_good_front.mp4` | 4 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 21 | `subject_013_bicep_curl_good_front.mp4` | 10 | wrong | AI判斷：三張都看不出彎起，不是完整一下 |
| 22 | `subject_013_bicep_curl_good_front.mp4` | 11 | wrong | AI判斷：三張都看不出彎起，不是完整一下 |
| 23 | `subject_014_bicep_curl_good_front.mp4` | 9 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 24 | `subject_017_bicep_curl_good_front.mp4` | 3 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 25 | `subject_021_bicep_curl_good_front.mp4` | 12 | wrong | AI判斷：切錯：起點已在彎起位置（偏晚） |
| 26 | `subject_024_bicep_curl_good_front.mp4` | 17 | ok | AI判斷：完整一下 |
| 27 | `subject_005_bicep_curl_good_side.mp4` | 2 | wrong | AI判斷：三張都看不出彎起，不是完整一下 |
| 28 | `subject_006_bicep_curl_good_side.mp4` | 1 | wrong | AI判斷：三張都看不出彎起，不是完整一下 |
| 29 | `subject_008_bicep_curl_good_side.mp4` | 1 | ok | AI判斷：完整一下（畫面有馬賽克） |
| 30 | `subject_026_squat_bad_diagonal.mp4` | 2 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 31 | `subject_003_squat_bad_front.mp4` | 9 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 32 | `subject_010_squat_bad_front.mp4` | 13 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 33 | `subject_011_squat_bad_front.mp4` | 10 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 34 | `subject_016_squat_bad_front.mp4` | 5 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 35 | `subject_019_squat_bad_front.mp4` | 3 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 36 | `subject_013_squat_bad_side.mp4` | 8 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 37 | `subject_024_squat_bad_side.mp4` | 9 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |
| 38 | `subject_002_squat_good_diagonal.mp4` | 9 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 39 | `subject_009_squat_good_diagonal.mp4` | 10 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |
| 40 | `subject_013_squat_good_diagonal.mp4` | 4 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 41 | `subject_001_squat_good_front.mp4` | 2 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 42 | `subject_003_squat_good_front.mp4` | 6 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 43 | `subject_006_squat_good_front.mp4` | 4 | wrong | AI判斷：切錯：起點已蹲低，終點也沒站直 |
| 44 | `subject_007_squat_good_front.mp4` | 5 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 45 | `subject_014_squat_good_front.mp4` | 9 | wrong | AI判斷：切錯：起點已蹲低（偏晚），中點也蹲著，只有終點站著 |
| 46 | `subject_019_squat_good_front.mp4` | 5 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |
| 47 | `subject_004_squat_good_side.mp4` | 3 | ok | AI判斷：側面；起點接近站姿、中點最低、終點站直 |
| 48 | `subject_007_squat_good_side.mp4` | 11 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |
| 49 | `subject_018_squat_good_side.mp4` | 15 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |
| 50 | `subject_019_squat_good_side.mp4` | 8 | wrong | AI判斷：切錯：起點已半蹲（偏晚），少了下蹲前段 |

## Conclusion

資料集已經可以一行指令重跑：594 支、0 失敗，第二次讀快取 19.50 s，排除重複的 39 支後可用 555 支。
但**切每一下目前不準**：50 下抽查正確率 18%（review.csv 由 Claude 判斷，Boss 12/11 決定不做人工複核，不是人工標註），遠低於 90% 目標。
深蹲：AI 判斷和髖高都指向起點偏晚（2D 膝角在下蹲前段還讀成站直）。彎舉：AI 判多數錯，但和肘角對不上，原因還沒確定。

限制：
- 抽查是 AI 看縮圖判斷，沒有人工複核；每下只看 3 張縮圖。彎舉 21 下 wrong 裡有 16 下和肘角相反，抽查頁也沒標側別（見「50 下抽查」）。
- 肩推、划船還沒計次（等動作外掛）。
- X0 重播沒有掛每下把關（rep_gates）；快取鍵不含 onnx 檔本身，換 onnx 但後端名不變時要手動換快取資料夾。

下一步：X2 拿 `raw/reps.csv` 前要知道分段不準。建議另開票：深蹲改起點判定（改用髖高或調門檻）；彎舉先在抽查頁和 review.csv 加上側別，重判這 29 下，再決定要不要改計次。改完用同一個 seed 重抽 50 下比較。
