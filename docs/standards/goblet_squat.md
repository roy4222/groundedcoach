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
計次照舊看膝角（髖-膝-踝），rep row 的 `min_knee` 照填。

### 和徒手深蹲（`squat`）的差別

| 項目 | `squat`（期中） | `goblet_squat` |
|---|---|---|
| 出處 | ACE Bodyweight Squat | ACE、NASM 的 Goblet Squat 頁 |
| 深度 | `min_knee` > 100 度 | `min_thigh_angle` > 15 度 |
| 前傾 | `max_trunk_tilt` > 50 度 | > 45 度 |
| 軀幹與小腿平行 | 有（`trunk_shin_parallel`） | 沒有：兩個高腳杯深蹲頁都沒提 |
| 膝蓋內夾 | 正面拍才判（`knee_valgus`） | 只提醒、不判定（見下一節） |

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

每條規則一筆：`{rule_id, proposed_value, calibrated}`，順序和 `rules.json` 的 `form_checks` 一樣。還沒校正時 `calibrated` 是 `null`。
X2 校正後只在 `calibration.json` 把 `calibrated` 填成物件（至少有數字 `value`）；`rules.json` 不動，門檻還是 `proposed_value`、`value_status` 還是 `proposed`。
測試 `test_calibration_record_matches_the_rules`、`test_x2_fills_only_calibration_json` 檢查這件事：校正值寫進 `rules.json` 會紅。格式是這張票提的，PM 代 Boss 12/11 同意（ROY-612 留言）。

## 測試影片

授權驗法：2026-12-11 在 fenris-isaac 用 `uvx yt-dlp -j <網址>`（yt-dlp 2026.12.06）看 `license` 欄位，兩支都是
`Creative Commons Attribution license (reuse allowed)`。影片不進 repo；下載要選 H.264（`vcodec^=avc1`），OpenCV 解不了 AV1。

| 用途 | 網址 | 作者（頻道） | 授權 | 視角 | 用哪一段 | 看縮圖數到幾下 |
|---|---|---|---|---|---|---|
| 做得好 | https://www.youtube.com/watch?v=bgrt61Qcw3A（How to Do a Dumbbell Goblet Squat，48.9 秒） | Get Strong with Emily（https://www.youtube.com/channel/UCH9eCeOdGCEzdcLT4_PgRMA） | CC BY | 斜拍（約 45 度） | 整支 | 4 下（約 20.5–26.5、30.5–34.5、38.5–42、43.5–48 秒；0–20 秒是拿啞鈴和轉身，沒有蹲） |
| 做得不好 | https://www.youtube.com/watch?v=gm4ln6PO4rc（How to PROPERLY Goblet Squat (FIX THIS NOW!)，270.7 秒） | Colossus Fitness（https://www.youtube.com/channel/UCqV2z4XYLcOLT27AmGT0M6w） | CC BY | 側拍 | 102.5–111.0 秒（字幕「You want to avoid just hinging back instead of doing a proper squat」） | 3 下（約 103.0–104.2、104.8–106.5、108.2–109.8 秒），都是往後坐、上身大幅前傾、膝蓋彎得少 |

縮圖數法：每 0.5 秒（Colossus 那段每 0.25 秒）抽一格排成縮圖表，人工數「站→蹲→站」。

備案（做得不好那支數不到時）：Mendeley 七動作資料集（CC BY 4.0，授權看 Mendeley API 的 `data_licence`，見 ROY-609）的
`squat/bad/side/` 任一支。它是徒手深蹲，只能驗計次和深度。

### 驗收步驟（要在 Mac mini 跑：fenris-isaac 沒有姿勢模型）

```bash
V="$GC_VIDEO_DIR/goblet_squat"; mkdir -p "$V"
for id in bgrt61Qcw3A gm4ln6PO4rc; do   # 都要印 Creative Commons Attribution license (reuse allowed)
  yt-dlp -j "https://www.youtube.com/watch?v=$id" | python3 -c 'import json,sys; print(json.load(sys.stdin)["license"])'
done
yt-dlp -f "bv*[vcodec^=avc1][height<=720]" -o "$V/goblet_squat_34side_emily_yt-bgrt61Qcw3A.mp4" https://www.youtube.com/watch?v=bgrt61Qcw3A
yt-dlp -f "bv*[vcodec^=avc1][height<=720]" -o "/tmp/gm4ln6PO4rc.mp4" https://www.youtube.com/watch?v=gm4ln6PO4rc
ffmpeg -ss 102.5 -i /tmp/gm4ln6PO4rc.mp4 -t 8.5 -an -c:v libx264 "$V/goblet_squat_side_hinge_colossus_yt-gm4ln6PO4rc_102-111.mp4"
uv run gc analyze "$V/goblet_squat_34side_emily_yt-bgrt61Qcw3A.mp4" --exercise goblet_squat
uv run gc analyze "$V/goblet_squat_side_hinge_colossus_yt-gm4ln6PO4rc_102-111.mp4" --exercise goblet_squat
```

每支記：`reps_counted`、和上表縮圖數的差、每下的數據表（`gc analyze` 印出的 csv：`min_knee`、`trunk_swing_deg`、`flags`…）。
csv 是期中固定的 18 欄，沒有 `min_thigh_angle`、`max_trunk_tilt`；觸發哪條看 `flags`（每條規則的數值等 D2d 的 `rule_checks`）。
要看每下超過門檻多少，用下面這段（和 `analyze_video` 同一條路：同一個姿勢後端、同樣的計次與特徵），每支各跑一次：

```bash
uv run python - "$V/goblet_squat_34side_emily_yt-bgrt61Qcw3A.mp4" <<'EOF'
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

做得好那支是斜拍：斜拍會放大高於平行的大腿角（真的高 12 度約變 17 度），所以要逐下記 `min_thigh_angle`。
好動作被標 `depth_shallow` 就照實回報，不在這張票調門檻（等 X2）。
做得不好那支至少要有一下標 `trunk_lean`。往後坐時膝蓋彎得少，膝角可能沒低於 130 度、一下都數不到；
那就照實記下，改用備案影片，並把「髖鉸鏈數不到」回報給動作外掛介面那張票（ROY-679）。
