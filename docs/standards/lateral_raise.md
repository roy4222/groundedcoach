# 啞鈴側平舉（`lateral_raise`）：規則、題目、出處

動作資料夾：`src/groundedcoach/exercises/lateral_raise/`。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
測試：`uv run pytest tests/exercises/test_lateral_raise.py -q`。

## 出處

2026-12-11 在 fenris-isaac 用 `curl` 取回（HTTP 200，頁面標題「Shoulder Exercises | Lateral Raise」），下面是引用的原句。

| 代號 | 網址 | 引用的句子 |
|---|---|---|
| ACE | https://www.acefitness.org/resources/everyone/exercise-library/26/lateral-raise/ | 起始："Position the dumbbells alongside your thighs with your elbows extended or holding a slight bend."；預備："Stiffen your torso by contracting your abdominal and core muscles ("bracing"), and depress and retract your scapulae (pull your shoulders down and back), maintaining this position throughout the exercise."；上升："Exhale and slowly raise the dumbbells up and out to your sides. Your elbows and upper arms should rise together and be slightly ahead of your forearms and dumbbells. … Continue raising the dumbbells until your arms are level with your shoulders and approximately parallel with the floor. Maintain your torso erect (no arching your low back) and neutral wrist position"；下降："gently lower the dumbbells back towards your starting position keeping your elbows slightly extended … Maintain your foot, torso, shoulder and wrist positions while lowering" |

已知缺口：只有 ACE 一個來源（README 的「已知缺口」已列）。2026-12-11 試過 NASM 的幾個可能網址（`…/exercise-library/dumbbell-lateral-raise` 等）都回 404，沒找到第二個來源。

## 計次

計次值是 `elbow_height_<側>`：手肘比肩膀高多少，用軀幹長（肩中點到髖中點）當單位。
0＝手肘和肩膀一樣高；手垂在身旁約 -0.6（上臂約 0.6 個軀幹長）；手肘高過肩膀是正的。

| 欄位 | 值 | 意思 |
|---|---|---|
| `direction` | `up_then_down` | 先舉起再放下（ROY-679 的先上後下） |
| `enter_threshold` | -0.2 | 手肘高過這個才算舉到頂：上臂約離開身體 70 度。ACE 說過了 60–70 度就接近肩高 |
| `exit_threshold` | -0.45 | 手肘低於這個才算放回來：約 40 度。很多人兩下之間不放到底，40 度留了空間 |
| `side_policy` | `best` | 用看得比較清楚的那隻手（側面拍時遠側的手被身體擋住） |

為什麼不用肩角（髖-肩-肘）：側面拍時手是往鏡頭方向舉，舉到肩高時 2D 的上臂縮成一點，角度量不準。
高度只看上下，正面、側面、斜側面量到的一樣（測試 `test_elbow_height_is_the_same_from_every_view`）。
只舉到 60 度的那一下不算（`partial_range`）。

## 規則（`rules.json`）

門檻都是提案值（`value_status: proposed`），出處只講做法、沒給數字；等 X2（ROY-610）用資料校正。

| 規則 | 量什麼 | 門檻 | 角度 | 出處的根據 | 為什麼是這個值 |
|---|---|---|---|---|---|
| `raise_too_high` 舉過肩 | `max_elbow_height`：這一下手肘最高比肩膀高多少 | > 0.15 | 正、側、斜側 | 「舉到手臂和肩膀同高、約與地面平行」 | ACE 說「約」平行；加上肩膀關鍵點會隨手舉起往上偏，留 0.15（上臂約高過水平 15 度、軀幹 50 公分時約 7.5 公分） |
| `shrug` 聳肩 | `shrug_norm`：耳朵到肩膀的垂直距離，這一下第一幀減掉最小的 | > 0.10 | 正、側、斜側 | 「肩胛下壓後收（肩膀往下、往後），整個動作維持」 | 軀幹 50 公分時約 5 公分；量的起點是手已經舉起約 40 度（見下方限制），所以比整段聳肩小，門檻跟著放低 |
| `momentum` 借力 | `trunk_swing_deg`：這一下軀幹傾角的最大減最小（引擎算） | > 10 度 | 側、斜側 | 「收緊軀幹」「慢慢舉起」「軀幹保持直立」「放下時維持腳、軀幹、肩膀的位置」 | 和彎舉的 `trunk_swing` 同值。正面拍看不到前後晃 |
| `elbow_bend_changes` 手肘彎曲角度一直變 | `elbow_range_deg`：這一下 2D 肘角（肩-肘-腕）的最大減最小 | > 30 度 | 只有正面 | 「手肘伸直或維持微彎」「放下時手肘保持微伸」 | 2D 肘角本身有 5–10 度的抖動；30 度是明顯的邊舉邊彎 |

### 已知限制

- **聳肩量的起點**：計次引擎的這一下從手肘剛過 `exit_threshold`（約舉起 40 度）開始，外掛拿不到更早的幀。
  手還垂著就先聳起的那一段量不到。合成資料：舉到頂時聳 8 公分（隨舉起慢慢聳），量到 0.125；聳 3 公分量到約 0.05，不算。
- **肩膀關鍵點會隨手舉起往上偏**：姿勢模型的肩點常落在三角肌上，手舉高時會往上移一點，聳肩可能誤報、舉過肩可能少報。
  門檻要等真影片校正。
- **手肘彎度只在正面判**：手肘往前彎時前臂朝著鏡頭；側面拍時舉到頂上臂也朝著鏡頭，2D 肘角都量不準。
  正面拍時「一樣的微彎、前臂往前」看起來接近伸直，量不到彎多少；看得到的是「邊舉邊彎、啞鈴垂在手肘下面」這種變化。
- **借力只看軀幹前後晃**：用腿蹬（膝蓋先彎再伸）沒有量；`JOINTS` 沒有膝。

### 只提醒、不判定的項目（`unobservable`）

| 代號 | ACE 怎麼說 | 為什麼不判 |
|---|---|---|
| `scapular_elevation_detail` | 肩胛下壓、後收 | 姿勢模型沒有肩胛點；能判的只有「肩膀往耳朵靠」（`shrug`） |
| `lower_back_rounding` | 不要拱下背 | 沒有脊椎點。代號沿用期中的，Verifier C2 的關鍵字（下背、腰、lumbar…）一樣擋得到「拱腰」 |
| `wrist_flexion` | 手腕保持中立 | 手腕角度看不清楚 |
| `dumbbell_rotation` | 過 60–70 度時啞鈴前緣稍微朝上 | 啞鈴的轉向沒有關鍵點 |
| `grip_type` | 掌心朝身體的中立握 | 握法看不清楚 |
| `load_kg` | — | 不知道啞鈴多重 |

規則自己的說法都避開這些關鍵字（測試 `test_rule_messages_avoid_unobservable_keywords`）。

## 題目（`questions.json`）

1 題可見性＋每條規則 1 題判斷（ROY-599：每個動作 1 題可見性＋3–5 題判斷）。
可見性題是「是非題、不對到規則」（PM 12/11 定）。判斷題也都是是非題，「是」＝有這個錯
（和肩推 ROY-613 一樣；Form Judge 的假模型對判斷題回「否」，當成動作沒毛病）。
每題的角度、出處和對到的規則相同。

| 題號 | 對到的規則 | 角度 | 問什麼 |
|---|---|---|---|
| `raise_visible` | （可見性） | 正、側、斜側 | 頭、肩到髖、靠近鏡頭的手和啞鈴都看得到；正面拍時兩手平舉到兩側也在畫面裡 |
| `raise_too_high` | `raise_too_high` | 正、側、斜側 | 舉到頂時手肘明顯高過肩膀？ |
| `shrug` | `shrug` | 正、側、斜側 | 舉起時肩膀往耳朵抬？ |
| `momentum` | `momentum` | 側、斜側 | 上身前後晃來幫忙舉？ |
| `elbow_bend_changes` | `elbow_bend_changes` | 正 | 手肘彎度明顯改變？ |

可見性題要頭：聳肩看耳朵。Form Judge 接上後每個角度只問能判的題，其他回 `view_not_supported`
（測試 `test_form_judge_asks_only_the_questions_for_that_view`）。

## 動作目錄（`catalog.json`）

格式照 C1c（ROY-650）`catalog` 的一筆，D5c（ROY-689）讀它。

- 鏡頭：正面或側面；頭、髖要入鏡（聳肩看耳朵、軀幹長要髖）。正面拍時兩手平舉到兩側也不能出鏡。
- 要領：起始姿勢、收緊腹部且肩膀往下往後、慢慢往兩側舉且手肘帶著走、舉到和肩同高就停、慢慢放下且維持微彎，都出自 ACE。
- 常見錯誤：四條規則，說法和 `rules.json` 的 `message` 一樣。
- 組間休息 90／75／60 秒（初／中／高）：ACE 沒寫，先和其他動作一樣。
- `motion_id`：3D 示範動作不在這張票（D 區塊），先填 `null`。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`（PM 12/11 定的格式，同 ROY-612）。
還沒校正時 `calibrated` 是 `null`、`rules.json` 的門檻等於 `proposed_value`。
X2 校正後把 `calibrated` 填成物件（至少有 `value`），同時把 `rules.json` 的 `value` 改成它、`value_status` 改成 `calibrated`。
測試 `test_calibration_record_matches_the_rules` 檢查兩個檔一致。

## 準確度

TBD：側平舉沒有任何現成的標籤資料，這張票不出準確度數字。

## 測試影片（要在 Mac mini 跑）

fenris-isaac 做不了這段：沒有姿勢模型；2026-12-11 用 `uvx yt-dlp -j`（yt-dlp 2026.12.06）看授權時，
YouTube 回 429 和「Sign in to confirm you're not a bot」，`license` 欄位拿不到。

**下表的授權還沒驗，不能直接用。** 它們是 2026-12-11 用 YouTube 搜尋加「Creative Commons」篩選
（`sp=EgIwAQ%3D%3D`）找到的候選；篩選結果只是線索，要照下面的步驟看 `license` 欄位才算驗過。

| 用途 | 網址 | 頻道 | 長度 |
|---|---|---|---|
| 做得好（短示範） | https://www.youtube.com/watch?v=qizRsS1nZAE（Shoulder Exercises with Dumbbell \| Dumbell Lateral Raise） | Workitout TV | 40 秒 |
| 做得好（短示範） | https://www.youtube.com/watch?v=n3V4nh5G9AE（Shoulder Exercises - Dumbbell Lateral Raise） | Fitnessyard | 18 秒 |
| 做得好（短示範） | https://www.youtube.com/watch?v=cYehRLycerg（Dumbbell Lateral Raise） | Health By Motion | 31 秒 |
| 做得好（短示範） | https://www.youtube.com/watch?v=bGcrurcvkpk（Dumbbell Lateral Raise for Strong Shoulders） | Fitness Volt | 49 秒 |
| 有錯誤示範 | https://www.youtube.com/watch?v=pgrWjBfaFe8（How to PROPERLY Dumbbell Lateral Raise For Bigger Shoulders (FIX THIS!)） | Colossus Fitness | 103 秒 |
| 有錯誤示範 | https://www.youtube.com/watch?v=IXeRFh9nUwk（How To PROPERLY Lateral Raise \| 3 Common Lateral Raise Mistakes） | Colossus Fitness | 341 秒 |

挑 2 支 `license` 是 CC BY 的：最好一支正面、一支側面。影片不進 repo；下載選 H.264（`vcodec^=avc1`），OpenCV 解不了 AV1。

```bash
V="$GC_VIDEO_DIR/lateral_raise"; mkdir -p "$V"
for id in qizRsS1nZAE n3V4nh5G9AE cYehRLycerg bGcrurcvkpk pgrWjBfaFe8 IXeRFh9nUwk; do
  # 要印 Creative Commons Attribution license (reuse allowed) 才能用
  yt-dlp -j "https://www.youtube.com/watch?v=$id" \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["id"], d.get("license"), d["channel"], d["channel_url"], d["duration"])'
done
id=<挑中的 id>; out="$V/lateral_raise_<view>_<頻道>_yt-$id.mp4"
yt-dlp -f "bv*[vcodec^=avc1][height<=720]" -o "$out" "https://www.youtube.com/watch?v=$id"
# 縮圖表：每 0.5 秒一格，人工數「垂→舉到肩高→垂」幾次
ffmpeg -i "$out" -vf "fps=2,scale=240:-1,drawtext=text='%{pts\:hms}':x=4:y=4:fontcolor=yellow,tile=8x6" -frames:v 1 "/tmp/$id-sheet.jpg"
uv run gc analyze "$out" --exercise lateral_raise
```

每支記：網址、作者（頻道與網址）、`license` 原文、`reps_counted`、看縮圖數到幾下、兩者的差、每下的 `flags`。
驗過的影片照 `docs/standards/SOURCES.md` 的格式加一節「Lateral raise (lateral_raise/, ROY-615)」。
csv 是期中固定的 18 欄：`min_elbow`、`max_elbow` 是 2D 肘角，`shoulder_rise` 是 `shrug_norm`；
`max_elbow_height`、`elbow_range_deg` 不在 csv，觸發哪條看 `flags`。
