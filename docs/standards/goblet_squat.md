# 高腳杯深蹲（`goblet_squat`）：規則、題目、出處

動作資料夾：`src/groundedcoach/exercises/goblet_squat/`。格式照 `docs/standards/README.md`（D4），這份只寫內容和理由。
測試：`uv run pytest tests/exercises/test_goblet_squat.py -q`。

## 出處

2026-12-11 用 `curl` 取回兩頁（都回 HTTP 200），下面是引用的原句。

| 代號 | 網址 | 引用的句子 |
|---|---|---|
| ACE | https://www.acefitness.org/resources/everyone/exercise-library/362/goblet-squat/ | "Stand with the feet about shoulder-width apart, and hold a dumbbell in a vertical position directly in front of the chest. Keep the elbows close to the rib cage and the back straight while lowering into a squat. Continue lowering until the hips are below the knees, then push both feet into the floor and to return back to the original standing position." |
| NASM | https://www.nasm.org/resource-center/exercise-library/goblet-squat | 動作步驟："Descend until your thighs are approximately parallel to the floor or deeper if mobility allows."、"Drive through your heels to stand upright, maintaining upright posture and core engagement."；常見錯誤："Leaning excessively forward"、"Not descending to adequate depth"、"Drooping the chest or allowing the weight to drift away from the body"、"Allowing knees to cave inward (valgus)"；問答："The anterior load in goblet squats requires upright torso positioning" |

## 規則（`rules.json`）

門檻都是提案值（`value_status: proposed`），等 X2（ROY-610）用資料校正。

| 規則 | 量什麼 | 門檻 | 出處 | 為什麼是這個值 |
|---|---|---|---|---|
| `depth_shallow` 深度不足 | `min_thigh_angle`：這一下大腿（髖→膝）高於水平的最小角度。站直約 90 度、平行 0 度、髖低於膝是負的 | > 15 度 | NASM「大腿約與地面平行，或更低」；常見錯誤「沒蹲到足夠深度」 | 「約」平行，加上 2D 關鍵點誤差（髖點常偏幾公分）留 15 度 |
| `trunk_lean` 軀幹前傾過多 | `max_trunk_tilt`：肩-髖連線對垂直的最大角度（引擎算） | > 45 度 | NASM 常見錯誤「過度前傾」；問答「前方負重需要軀幹直立」 | 徒手深蹲用 50 度；啞鈴抱在胸前時軀幹應更直，先收緊 5 度 |
| `hip_rise_first` 髖先抬 | `hip_shoulder_rise_ratio`：起身段每幀「髖上升速度／肩上升速度」 | > 1.5，連續超過 0.2 秒 | NASM「起身時保持直立」；常見錯誤「胸口下垂」 | 算法和徒手深蹲相同（髖升得比肩快＝胸口往下掉），值先沿用，出處改核對 NASM 這頁 |

### 深度為什麼看大腿、不看膝角

兩個出處講的都是大腿或髖和膝的相對高度（NASM「大腿約平行」、ACE「髖低於膝」），不是膝角。
膝角還跟小腿前傾有關：抱著啞鈴、軀幹較直時，膝蓋往前多，大腿停在平行上方 25 度，膝角就已經約 70 度，
徒手深蹲的「膝角 > 100 度算不夠深」會放過（測試 `test_depth_uses_the_thigh_not_the_knee_angle`）。

大腿角在斜拍時：平行還是 0、低於平行還是負的；高於平行會被放大（水平方向被壓扁），所以斜拍只會更嚴，不會放過。
已知限制：越接近正面，大腿的水平長度越短，角度越不穩；正面不判（`applicable_views` 只有側拍、斜拍）。
計次照舊看膝角（髖-膝-踝），rep row 的 `min_knee` 照填。計次選哪條腿和 `squat` 一樣用 `deepest`（rules_version 0.2.0 起，見最後一節「MediaPipe 與計次選腿」）。

### 和徒手深蹲（`squat`）的差別

| 項目 | `squat`（期中） | `goblet_squat` |
|---|---|---|
| 出處 | ACE Bodyweight Squat | ACE、NASM 的 Goblet Squat 頁 |
| 深度 | `min_knee` > 100 度 | `min_thigh_angle` > 15 度 |
| 前傾 | `max_trunk_tilt` > 50 度 | > 45 度 |
| 軀幹與小腿平行 | 有（`trunk_shin_parallel`） | 沒有：兩個高腳杯深蹲頁都沒提 |
| 膝蓋內夾 | 正面拍才判（`knee_valgus`） | 只提醒、不判定（見下一節） |
| 計次選哪條腿 | `deepest`（ROY-713） | `deepest`（0.2.0 起；0.1.0 是 `best`） |

## 只提醒、不判定的項目

- **膝蓋內夾**：NASM 列為常見錯誤，但手機要側拍或斜拍才看得到深度和前傾，側面看不出膝蓋有沒有往內夾。
  所以不寫規則、不出題，列在 `unobservable`（`knee_valgus_from_side`），只在 `catalog.json` 的要領裡提醒「膝蓋對準腳尖」。
- `unobservable` 其他項目：`spine_flexion`、`lower_back_rounding`（姿勢模型沒有脊椎點）、`heel_lift`、`toe_alignment`
  （沒有腳跟、腳尖點）、`load_kg`（不知道啞鈴多重）、`grip_type`（握法看不清楚）。

## 題目（`questions.json`）

1 題可見性＋每條規則 1 題判斷（ROY-599：每個動作 1 題可見性＋3–5 題判斷）。
可見性題是「是非題、不對到規則」（PM 12/11 定）；判斷題都是單選、含 `cannot_tell`，出處和對到的規則相同。
判斷題的第一個選項都是沒毛病的那個：Form Judge（ROY-606）的假模型沒給腳本時選第一個選項，當成「動作沒毛病」。

| 題號 | 題型 | 對到的規則 | 看哪張關鍵幀 | 選項 |
|---|---|---|---|---|
| `lower_body_visible` | 是非 | （可見性） | 全部 | 面向鏡頭那側的肩、髖、膝、踝都看得到 |
| `depth_shallow` | 單選 | `depth_shallow` | 最低點 | `below_knee`、`level_with_knee`、`above_knee`、`cannot_tell` |
| `trunk_lean` | 單選 | `trunk_lean` | 最低點 | `upright`、`moderate`、`excessive`、`cannot_tell` |
| `hip_rise_first` | 單選 | `hip_rise_first` | 最低點和上升中段 | `together`、`hips_first`、`cannot_tell` |

可見性題引用 ACE 頁：它描述的動作就是髖、膝、腳要看得到才判斷得了。

## 動作目錄（`catalog.json`）

格式照 C1c（ROY-650）`catalog` 的一筆，D5c（ROY-689）讀它。

- 鏡頭：側拍或斜拍，頭、髖、腳都要入鏡（蹲到最低也不出鏡）。
- 要領：站姿（ACE 與肩同寬）、啞鈴直立抱在胸前、手肘靠近肋骨、背打直（ACE）；蹲到大腿約平行、腳跟踩地站起來（NASM）；膝蓋對準腳尖（只提醒）。
- 常見錯誤：三條規則。
- 組間休息 90／75／60 秒（初／中／高）：兩個出處都沒寫，先和彎舉（ROY-689）一樣。
- `motion_id`：3D 示範動作不在這張票（D 區塊），先填 `null`。

## 校正紀錄（`calibration.json`）

每條規則一筆：`{rule_id, proposed_value, calibrated}`，順序和 `rules.json` 的 `form_checks` 一樣。還沒校正時 `calibrated` 是 `null`；本票交出去時 3 筆都是 `null`（這件事只記在這裡，測試不擋，X2 填了也要能過）。
X2 校正後只在 `calibration.json` 把 `calibrated` 填成物件（至少有數字 `value`）；`rules.json` 不動，門檻還是 `proposed_value`、`value_status` 還是 `proposed`。
測試 `test_calibration_record_matches_the_rules`、`test_x2_fills_only_calibration_json` 檢查這件事：校正值寫進 `rules.json` 會紅。格式是這張票提的，PM 代 Boss 12/11 同意（ROY-612 留言）。

## 測試影片（驗法 (2)）

PM 代 Boss 12/11 定：不用 YouTube 片（Mac mini、fenris 下載都被 YouTube 要求登入），改用 Mendeley 公開資料集的
兩支深蹲片（一好一壞），在 fenris 校正，計次和參考次數差 ≤ 1 下（參考次數是 AI 判斷，見下）。下載資料集不登入帳號、不付費。

- 資料集：Mendeley Data "A Multi-View Raw Video Dataset of Seven Fitness Exercises with Good/Bad Form Labels"
  （解壓後資料夾叫 `Dataset Exercise Quality-wise`），網址 https://data.mendeley.com/datasets/kgbb3yn47p/3 ，DOI `10.17632/kgbb3yn47p.3`。
  - 作者：Duddela Sai Prashanth, Priya Kamath, Rakshith Bhandary, S Ashlesh Pai, Pratham PN, Advith P, Abhishek Mashetty。
  - 授權：CC BY 4.0（Creative Commons Attribution 4.0 International），重用要標作者和資料集網址。
  - 授權怎麼驗：2026-12-11 在 fenris 不登入，`curl https://data.mendeley.com/public-api/datasets/kgbb3yn47p?version=3`，
    看 `data_licence.short_name`＝"CC BY 4.0"（`data_licence.url` 是 http://creativecommons.org/licenses/by/4.0）；作者是同一份回應的 `contributors`。
    兩支片的四欄（網址、作者、授權、驗法）也列在 `docs/standards/SOURCES.md`。
  - 影片不進 repo；測試用 `GC_MENDELEY_DIR` 指到資料集根目錄（底下有 `squat/good/side/…`）。
- 它是**徒手**深蹲，不是高腳杯：能驗計次和深度。徒手蹲上身前傾本來就比抱啞鈴多，`trunk_lean` 的 45 度門檻不能拿它判對錯（等 X2）。
- 挑法照 X0 的 `videos.csv`，沒看結果先挑：側面、`mean_kp_conf` ≥ 0.5、沒被排除（X0 RESULT.md 的重複內容 19 組）、編號最小。
  fenris 那份 `videos.csv` 沒有 `mean_kp_conf` 欄，用 Thunder 從 1 號往上重算，值和 Mac mini 一樣（0.519、0.537）。

| 用途 | 資料集內路徑 | 畫面 | 參考次數（AI 判斷） | 蹲到底約在（秒） |
|---|---|---|---|---|
| 做得好 | `squat/good/side/subject_002_squat_good_side.mp4` | 810×1440 直式、15 fps、31.1 秒 | 13（片尾 30 秒那下沒做完，不算） | 1.2、3.5、5.6、7.8、9.8、12.0、14.2、16.6、18.6、21.0、23.0、25.4、27.8 |
| 做得不好 | `squat/bad/side/subject_001_squat_bad_side.mp4` | 810×1440 直式、15 fps、32.3 秒 | 15（片頭從蹲姿站起的半下不算） | 1.8、3.8、5.8、7.8、9.8、11.8、13.8、16.4、18.6、20.6、22.6、24.6、26.8、29.0、31.0 |

參考次數的數法：每 0.4 秒抽一格排成縮圖表，由 Claude 數「站 → 蹲到底 → 站」（AI 判斷，不是人工標註）。和 Mac mini 12/11 另一次 Claude 看縮圖數的（13、15）一樣。

## 計次校正（fenris，2026-12-11）

> 這一節是 rules_version 0.1.0（選腿 `best`）時用 MoveNet 量的。0.2.0 改成 `deepest`，MediaPipe 的數字也量了，見最後一節「MediaPipe 與計次選腿」。

姿勢模型：MoveNet Thunder `115T/model_float32.onnx`（25 095 241 bytes，sha256 前 16 碼 `27b253e0606fc955`，和
`experiments/X4c_pi_pose/RESULT.md` 的表一致）。fenris 原本沒有，從 PINTO model zoo `115_MoveNet/download_thunder_v4.sh`
的公開壓縮檔取出，放 repo 外（`GC_MODEL_DIR`）。`GC_ORT_THREADS=2`，一次跑一支。

| 跑法 | 做得好（參考 13，AI 判斷） | 做得不好（參考 15，AI 判斷） |
|---|---|---|
| MoveNet＋crop 追蹤（ROY-731 改前；當時的產品路徑 `gc analyze`） | 10 | 13 |
| 同上，Mac mini 12/11 驗收（計次程式同一版） | 11 | 12 |
| 關掉 crop（每幀全幀推論），計次設定不變 | 12 | 15 |
| MoveNet＋crop 追蹤，ROY-731 改後（框涵蓋最近 3 秒的可信點），fenris `1c0a866` | 14 | 15 |
| 同上，Mac mini 12/11（`5d07e93`；同一台改前 11、12） | 14 | 15 |

> 12/11 合進 ROY-670 後，預設姿勢後端改成 MediaPipe full，MoveNet Thunder 變成備援。這一節的「產品路徑」量的都是 **MoveNet＋crop 追蹤**（當時的預設，現在的備援），慢測試也固定用 MoveNet。MediaPipe 在這兩支片的次數還沒量：fenris 沒有 MediaPipe 模型檔。

**偏少的原因是共用的 crop 追蹤器（`vision/tracker.py`），不是計次門檻。** ROY-731 已修（見本節最後）。

- 這批片有隱私馬賽克，蹲到底時頭上的馬賽克擋在膝蓋前，膝、踝信心掉到 0.3 以下。
- 追蹤器只拿「信心夠的點」算下一幀的框：腿沒了，框就縮到上半身，腿被裁在框外，之後也找不回來。
  做得不好那支 1.5 秒起，框從畫面高的 0.19–0.91 縮到 0.41–0.64，腳踝在 0.78。
  中間偶爾軀幹四點（兩肩、兩髖）信心平均 ≥ 0.3、中心位移 ≤ 1 個軀幹長，就算「沒丟」，又把框再縮一次；要連續 15 幀丟失才回全幀，到 3.4 秒才回來。
- 做得不好那支：1.4–3.3 秒整段沒有腿，1.8 秒那下沒資料；回來時人已在 3.8 秒那下的底部，計次停在 PAUSED（要先站直才恢復），這下也沒算。
- 做得好那支：12.0、14.2、16.6 秒三下底部只有零星幾幀有腿，16.6 秒那下還拿到背景站著的人的直腿（膝角約 175 度），三下都記成 `partial_range`。
- 兩台次數不同：ONNX Runtime 在 Mac 和 fenris 的數值有些微差，crop 框跟著走不同路。

計次設定掃過（離線重放同一份關鍵點）：計次特徵膝角／大腿角、`side_policy` best／min、膝角進入 120–140 度、離開 145–160 度
（大腿角進入 30–55 度、離開 60–75 度）。

- crop 追蹤下沒有一組兩支都 ≤ 1 下（最好是大腿角：11、14）。
- 關掉 crop 時，當時的設定（0.1.0：膝角、best、130／150 度）兩支都 ≤ 1 下。0.2.0（deepest）重量是 13、14，也都 ≤ 1 下。
- 所以**計次設定不改**。大腿角不採用：正面拍時大腿一直接近垂直，正面會一下都數不到。
- 關掉 crop 後留著的差：做得好那支 5.6 秒那下底部膝角只到 115 度（記 `partial_range`）；做得不好那支片頭半下被算進去，
  18.6、20.6 秒兩下黏成一下，總數剛好 15。

要讓 crop 追蹤也 ≤ 1 下，要修 crop 追蹤器。它是共用的視覺層、每個動作都會受影響，PM 代 Boss 12/11 決定另開 **ROY-731** 修。

ROY-731 的修法：框改照「最近 `hold_sec`＝3 秒內可信的點」的範圍算，不是只看當幀。腿被擋時框不縮；一下動作的
站直和蹲到底都在框裡，模型在框邊把腳放錯位置時，真的腳仍在框裡、下一幀找得回來。兩支片腳踝被裁在框外的幀數
（fenris）：做得好 88 → 0、做得不好 31 → 0。擋錯點的兩條規則（`vision/tracker.py` 開頭有完整說明）：

- 每個點在這 3 秒的位置照名次上下各去掉 `trim_pct`＝5 %（至少 3 個樣本時上下至少各去 1 個）：一兩幀抓錯的點撐不大框，剛鎖定、樣本還少時也一樣。
- 這 3 秒內可信不到 `min_samples`＝3 幀的點（例如側面時遠側的耳朵偶爾過門檻），不拿它的舊位置，只在這幀可信時用這幀（同改前）。
做得好那支多的 1 下不是框的問題：12.0 秒那下底部膝角被馬賽克帶偏 0.4 秒、切成兩下（全幀推論也有同一段跳動）。
做得不好那支和全幀一樣：片頭半下被算進去、18.6／20.6 秒黏成一下，總數剛好 15。
`hold_sec` 換 1.5、6 秒時兩支都和參考次數差 ≤ 1 下（不是只對這兩支片調出來的值）：fenris `1c0a866` 都是 13／15；Mac mini `5d07e93` 1.5 秒 13／16、6 秒 12／15。
慢測試 `test_counts_within_one_rep_end_to_end` 已拿掉 xfail。

ROY-731 改前的次數和下面改前的規則觸發，12/11 合進 ROY-684（逐幀核心）後在 `d4175d1` 重量過，數字不變。

規則觸發（MoveNet＋crop 追蹤，fenris）：做得不好那支 13 下計入，`depth_shallow` 4 下、`trunk_lean` 1 下；
做得好那支 10 下計入，`trunk_lean` 10 下、`depth_shallow` 3 下、`hip_rise_first` 1 下（徒手蹲，見上面說明）。
好動作被標 `depth_shallow`、`trunk_lean` 就照實記，不在這張票調門檻（等 X2）。
ROY-731 改後（fenris `1c0a866`）：做得不好那支 15 下計入，`depth_shallow` 6、`trunk_lean` 1（全幀 6、3）；做得好那支 14 下計入，
`depth_shallow` 7、`trunk_lean` 11、`hip_rise_first` 1（全幀 4、11、1）。
Mac mini（`5d07e93`）：做得不好那支 15 下計入，`depth_shallow` 6、`trunk_lean` 2（全幀 7、5）；做得好那支 14 下計入，
`depth_shallow` 7、`trunk_lean` 12（全幀 4、11）。`depth_shallow` 的門檻 15 度剛好在每下最低
大腿角的中間，同一下在框差一點點的兩次跑法間差到 5–10 度，所以這個數會跳（fenris `hold_sec` 1.5、6 秒：6、5 下）；門檻等 X2 校正。

### 跑法

```bash
export GC_MENDELEY_DIR="<資料集根目錄>"   # 底下有 squat/good/side/…
export GC_MODEL_DIR="<放 115T/ 的那一層>"
uv run pytest -q tests/exercises/test_goblet_squat_mendeley.py   # fenris：5 passed，1–4 分鐘（看負載）
GC_POSE_BACKEND=movenet uv run gc analyze "$GC_MENDELEY_DIR/squat/bad/side/subject_001_squat_bad_side.mp4" --exercise goblet_squat
```

`gc analyze` 印 `reps_counted`，旁邊的 csv 是每下的數據表。csv 是期中固定的 18 欄，沒有 `min_thigh_angle`、`max_trunk_tilt`；
觸發哪條看 `flags`（每條規則的數值等 D2d 的 `rule_checks`）。要看每下超過門檻多少，用下面這段
（和 `analyze_video` 同一條路：同一個姿勢後端、同樣的計次與特徵）：

```bash
uv run python - "$GC_MENDELEY_DIR/squat/good/side/subject_002_squat_good_side.mp4" <<'EOF'

import sys
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row, rep_features
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.pipeline import make_pose_model
from groundedcoach.vision.video import iter_frames, probe
from groundedcoach.vision.view import classify_view, shoulder_torso_ratio

video, ex = Path(sys.argv[1]), "goblet_squat"
s = load_settings()
rules = load_exercise(ex, s.exercises_dir)
conf = float(rules.counter["conf_min"])
pose, counter, events, ratios = make_pose_model(s, probe(video).fps), RepCounter(rules), [], {}
for i, t, rgb in iter_frames(video):
    p = pose.process(rgb, i, t)
    f = frame_features(p, ex, conf)
    ratios[t] = shoulder_torso_ratio(p.keypoints, p.frame_w, p.frame_h, conf)
    ev = counter.update(t, *counter_feature(f, rules), f)
    if ev is not None:
        events.append(ev)
pose.close()
print("rep  t_start  t_end  counted  view  min_thigh_angle  max_trunk_tilt  max_hip_shoulder_ratio  flags")
for ev in events:
    r = rep_features(ev, rules, ex)
    view = classify_view([ratios.get(t) for t, _ in ev.window], pose.view_thresholds)[0]
    row = build_rep_row(ev, rules, ex, view, None)
    ratio = max((v for _, v in r["hip_shoulder_rise_ratio"]), default=None)
    fmt = lambda v: "-" if v is None else f"{v:.1f}"  # noqa: E731
    print(f"{row.rep}  {row.t_start}  {row.t_end}  {row.counted}  {view}  {fmt(r['min_thigh_angle'])}"
          f"  {fmt(r['max_trunk_tilt'])}  {fmt(ratio)}  {';'.join(row.flags) or '-'}")
EOF
```

`max_hip_shoulder_ratio` 是單幀最大值；`hip_rise_first` 要持續 0.2 秒才算，所以單幀雜訊可能印出 `inf` 卻沒觸發。有沒有觸發看 `flags`。

## MediaPipe 與計次選腿（Mac mini，2026-12-11，rules_version 0.2.0）

改前在 main `9542ae9` 量，改後在 `e08cef7`（只改了 `rules.json`、`calibration.json`）。
#49（ROY-670）起上傳預設用 MediaPipe full，MoveNet Thunder 變備援。上面「計次校正」量的都是 MoveNet。
ROY-713 把 `squat` 的選腿改成 `deepest` 時，PM 代 Boss 定高腳杯先維持 `best`，等 Mac mini 量完 MediaPipe 再決定。
這一節是量的結果，和照結果做的改動。

### 改了什麼

- `rules.json` 的 `counter.side_policy`：`best` → `deepest`，加 `side_conf_margin: 0.1`（和 `squat` 同值，提案值）。
- `rules_version` 0.1.0 → 0.2.0，`calibration.json` 跟著改。門檻、`form_checks` 都沒動。
- 理由同 ROY-713：側拍時 MediaPipe 兩腿信心都約 0.99，`best` 只看信心，常選到朝鏡頭、被縮短的那條腿
  （2D 膝角一直約 170 度），一下都數不到。`deepest` 在兩腿信心差 0.1 以內時，每幀選膝角較小的那條；差超過 0.1 時和 `best` 一樣。
- MoveNet 側拍兩腿信心也常差不到 0.1，所以備援後端的行為也會變（下表 barbelllogic、coachmisch）。
- 測試：`test_counter_uses_deepest_like_squat`、`test_mediapipe_like_legs_count_the_bent_leg`、
  `test_movenet_like_far_leg_jitter_is_ignored`（合成數值），`test_analyze_video_counts_the_bent_leg`（走 `analyze_video`）。
  都有 `best` 對照組；把 `rules.json` 換回 0.1.0 時，這 3 條會紅。

### 期中 4 支深蹲片（`best` → `deepest`，計入的次數）

同一支片只跑一次姿勢模型，再用同一份關鍵點各算一次（指令在最後）。參考次數是 AI 判斷（Claude 看縮圖表，不是人工），
來自 `experiments/D2b2_pose_backend_compare/truth_counts.csv`。片都是徒手深蹲；高腳杯的計次門檻和 `squat` 一樣（膝角 130／150 度）。

| 影片 | 參考 | MediaPipe | MoveNet |
|---|---|---|---|
| barbelllogic（側面） | 8 | 3 → 7 | 11 → 7 |
| coachmisch（側面） | 3 | 3 → 2 | 3 → 2 |
| kimmerle（3/4 前） | 10 | 10 → 10 | 10 → 10 |
| sandburg（3/4 前） | 26 | 26 → 26 | 25 → 25 |
| 和參考差的下數加總 | | 5 → 2 | 4 → 3 |

- 和 ROY-713 量 `squat` 的表逐格相同。
- **coachmisch 少的那下是 `deepest` 造成的**，兩個後端都一樣。`best` 選左腿，第 3 下約 10.8 秒站直、計入；
  `deepest` 每幀選膝角較小的腿，要兩條腿看起來都伸直才算站起來，這下一直沒結束，拖到 11 秒片尾標誌出現、
  人不見超過 1.5 秒，記成 `paused`。這是已知的取捨（ROY-713 的結果頁也記成唯一的退步）。
- barbelllogic 還差的 1 下不是選腿：第 3 下在最低點停約 9 秒，超過 `max_rep_sec` 8 秒，記 `too_slow`。
- 計入那幾下的 `depth_shallow`：這 4 支和 Mendeley 兩支（MediaPipe、MoveNet＋crop）都沒有因為改 `deepest` 變多（MoveNet barbelllogic 2 → 0，其餘不變）。Mendeley 關掉 crop 時，做得好那支 4 → 5（多計入 1 下）、做得不好那支 7 → 5。

### 已知限制：每一下看哪條腿

- 每一下的腿是「這一下裡最多幀選到的那條」（共用的 `RepCounter`）。`deepest` 每幀重選，站著時兩腿膝角差不多，
  可能多數幀選到另一條腿；深度（`min_thigh_angle`）、`min_knee`、髖先抬的最低點就用那條腿算。
- 例：coachmisch 用 MediaPipe，每下都記右腿，`min_knee` 56／51／48 度；最低點那幾幀選的是左腿（`best` 時記 43／34／29 度）。
- 這幾支片的 `depth_shallow` 大致沒有因此變多（上一小節），合成測試也驗了每下記彎的那條腿、好動作不被標。
- 要根治得在共用的 `RepCounter` 每一下鎖定一條腿（彎舉也會受影響），不在這張票。`squat` 有同一個限制
  （`experiments/D2b_squat_side/RESULT.md` 的 Limits）。

### Mendeley 兩支片

參考次數 13、15 是 Claude 看縮圖數的（AI 判斷，非人工標註），每下蹲到底的時間見「測試影片」一節的表。

| 跑法 | 做得好（參考 13） | 做得不好（參考 15） |
|---|---|---|
| MediaPipe full（預設，`gc analyze`），best 和 deepest 相同 | 12 | 6 |
| MoveNet＋crop 追蹤（main 的追蹤器），best 和 deepest 相同 | 11 | 12 |
| MoveNet 關掉 crop（每幀全幀推論），best → deepest | 12 → 13 | 15 → 14 |

- MediaPipe 做得好那支：12 下裡 11 下對得到參考的蹲到底時間，多算 1 下；5.6、12.0 秒兩下沒算到。總數差 1 下。
- MediaPipe 做得不好那支差 9 下：15 段裡 6 段計入、6 段 `partial_range`、3 段 `low_confidence`。
  每次蹲到底，MediaPipe 都整個人偵測不到：485 幀裡有 107 幀，33 個點的信心全是 0（例如 18.20–18.60、20.33–20.60 秒）。
  最低點沒資料，就數成半下或信心不足。推測和這批片的隱私馬賽克有關（「計次校正」：蹲到底時頭上的馬賽克擋在膝蓋前），沒有另外驗。
- 規則觸發（MediaPipe）：做得不好那支 6 下計入，`trunk_lean` 3 下、`hip_rise_first` 1 下；做得好那支 12 下計入，
  `trunk_lean` 7 下、`depth_shallow` 3 下。
- 所以 Mendeley 的片驗不了 MediaPipe 的計次。慢測試 `test_goblet_squat_mendeley.py` 照舊固定用 MoveNet；
  改 `deepest` 後在 Mac mini 重跑：`3 passed, 2 xfailed`（全幀那條 13、14 都 ≤ 1 下）。MediaPipe 的數字只記在這裡。

### 跑法（Mac mini）

```bash
export GC_DATA_DIR="<資料碟上的 groundedcoach-data>"   # 底下有 models/models/{115T,mediapipe}、test_videos/
export GC_MENDELEY_DIR="<Mendeley 資料集根目錄>"        # 底下有 squat/good/side/…
uv run gc analyze "$GC_DATA_DIR/test_videos/squat/<影片>.mp4" --exercise goblet_squat               # 預設 MediaPipe
GC_POSE_BACKEND=movenet uv run gc analyze "$GC_MENDELEY_DIR/squat/bad/side/subject_001_squat_bad_side.mp4" --exercise goblet_squat
uv run pytest -q tests/exercises/test_goblet_squat_mendeley.py                                      # MoveNet 慢測試
```

`best`、`deepest` 的對照：一支片推論一次、記下關鍵點，再用同一份關鍵點把規則換成兩種選腿各跑一次 `analyze_video`
（後端寫 `mediapipe` 或 `movenet`）。印出每種的計入、退件和每下的腿：

```bash
uv run python - "<影片>" mediapipe <<'EOF'
import dataclasses, sys, tempfile
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.pipeline import analyze_video
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.video import probe

video, be, ex = Path(sys.argv[1]), sys.argv[2], "goblet_squat"
s = dataclasses.replace(load_settings(), runs_dir=Path(tempfile.mkdtemp()))
inner = make_backend(be, settings=load_pose_settings(s), fps=probe(video).fps)
meta, poses = inner.meta(), []


class Rec:  # 第一次：真的推論，記下每幀關鍵點
    name, view_thresholds, conf_min = inner.name, inner.view_thresholds, getattr(inner, "conf_min", None)

    def process(self, rgb, i, t):
        poses.append(inner.process(rgb, i, t))
        return poses[-1]

    def meta(self):
        return dict(meta)

    def close(self):
        inner.close()


class Replay(Rec):  # 第二次：照順序吐回同一份關鍵點
    def __init__(self):
        self.it = iter(poses)

    def process(self, rgb, i, t):
        return next(self.it)

    def close(self):
        pass


for k, policy in enumerate(("best", "deepest")):
    rules = load_exercise(ex, s.exercises_dir)
    rules.counter.update(side_policy=policy, side_conf_margin=0.1)
    res = analyze_video(video, ex, settings=s, backend=Rec() if k == 0 else Replay(), rules=rules)
    sm = res.session["summary"]
    print(policy, sm["reps_counted"], sm["reps_rejected"], [(r.side, r.counted, r.reject_reason) for r in res.rows])
EOF
```
