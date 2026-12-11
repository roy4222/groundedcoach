# X0：Mendeley 七動作資料集 → 可重跑的評估資料（ROY-609）

> 狀態：**進行中**。清單、依受試者切分、四個動作的骨架快取已完成；
> 計次與切每一下等 ROY-684（逐幀核心）合併後再接。標「待補」的段落還沒有數字，不是 0。

## 資料集與授權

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

## 動作對照（第一步確認）

| 資料夾 | 是什麼 | 依據 |
|---|---|---|
| `back` | 俯身啞鈴划船（bent-over dumbbell row） | 資料集說明原文列出 "bent-over dumbbell row (back)"；抽 subject_001 good/side 四幀目視：彎腰、單手往上拉 |
| `shoulder` | 站姿啞鈴肩推（standing dumbbell shoulder press） | 資料集說明原文 "standing dumbbell shoulder press"；抽 subject_001 good/front 四幀目視：雙手啞鈴推過頭 |
| `bicep_curl` | 左右交替啞鈴彎舉 | 資料集說明 "alternating dumbbell bicep curl" |
| `squat` | 徒手深蹲 | 資料集說明 "bodyweight squat" |

不處理（票上「不做什麼」）：`abs`、`push_up`、`tricep`。

## 清單統計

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

## 處理失敗與註記

- 檔名筆誤 1 支：`bicep_curl/good/side/subject_003_bicep_good_side.mp4`（檔名寫 `bicep`）。
  三層資料夾都是 bicep_curl/good/side，依資料夾收下並註記（`summary.json` 的 `notes`）。
  沒有資料夾佐證的同類筆誤照樣擋下（`tests/evalkit/test_manifest.py`）。
- 大範圍馬賽克：例如 `bicep_curl/bad/diagonal/subject_001_bicep_curl_bad_diagonal.mp4`，
  大部分時間整個身體都被模糊，姿勢模型抓不到人。每支影片的關鍵點平均信心在 `videos.csv` 的 `mean_kp_conf`。
  信心分布與清單：**待補**（四個動作的快取跑完後）。
- 解碼或模型失敗的影片：**待補**。

## 依受試者切 train／test

`split_by_subject`：seed 609、test 30%，同一人的所有影片都在同一邊。名單：**待補**（取自 `summary.json` 的 `split`）。

## 彎舉切點：先跑 5 支（票上的已知風險）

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

## 每支影片數到幾下

**待補**（ROY-684 合併後，彎舉、深蹲先做；肩推、划船等 ROY-613／614 的動作外掛，PM 12/11 同意）。

## 第二次執行（讀快取）的時間

**待補**。同一個指令跑第二次，`summary.json` 的 `cache_hits` 應等於影片數、`cache_misses` 為 0。
桌機冒煙測試（2 支期中影片、MoveNet Thunder）：第一次 27.32 s、第二次 0.41 s。

## 50 下抽查

**待補**。做法（`evalkit/spotcheck.py`）：從全部切出來的下數均勻抽 50 下（seed 609，不篩是否計入），
每下起點／中點／終點 3 張縮圖寫成 `index.html`；人在 `review.csv` 的 verdict 欄填 ok／wrong，`score_review` 算正確率。目標 ≥90%。

## 重跑方式

```bash
export GC_DATA_DIR=$HOME/groundedcoach-data GC_POSE_MODEL=thunder   # 模型檔在 $GC_DATA_DIR/models/models/115T/
uv run python -m groundedcoach.evalkit.build \
  --root "$HOME/gc-mendeley/extracted/Dataset Exercise Quality-wise" \
  --exercises bicep_curl,squat,shoulder,back \
  --out "$HOME/gc-mendeley/runs/x0" --cache-dir "$HOME/gc-mendeley/runs/pose_cache"
```

輸出：`manifest.csv`、`rejects.csv`、`videos.csv`、`summary.json`、`pose_cache/<姿勢模型>/*.npz`。

## 機器、日期、commit

- 機器：桌機 WSL2（Linux 6.6.87.2-microsoft-standard-WSL2，12 核、23 GiB），ORT CPU。票上原本寫 Mac mini，主腦改派桌機。
- 日期：2026-12-11
- commit：**待補**（最後一次全量執行時的 HEAD）
