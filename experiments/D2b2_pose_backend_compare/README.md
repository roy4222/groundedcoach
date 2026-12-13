# D2b2：MediaPipe 和 MoveNet 在同一批影片上比

ROY-670 步驟 2。期中 9 支 CC BY 片段（彎舉 5、深蹲 4），兩個姿勢後端各走一次產品流程（`pipeline.analyze_video`），比三件事：

1. 表 1：每支影片的次數、被退的下數、主要視角、平均可信度、每幀毫秒中位數。
2. 表 2：同一下（用時間重疊對齊），彎舉 4 條、深蹲 5 條規則是否一樣觸發。
3. 表 3：肩寬對軀幹長的比值，正面和非正面影片各自的範圍；據此提 MediaPipe 的視角門檻。

ROY-712 補上次數真值：表 1 多一欄「AI truth」和兩個後端的誤差，另加表 1b 逐下配對（命中、漏數、多數）。
**真值是 Claude 看縮圖逐下判斷的（AI判斷），Boss 12/11 決定不做人工複核，不是人工標註**；`eval/labels/manual_counts.csv` 只放人工標註，維持空白。

結果在 [RESULT.md](RESULT.md)（英文）。不做的事：Pi 上的速度（X4c）、取景檢查與計次界線（D2d）、規則基準（ROY-610）。

## 先準備

1. 在 repo 根目錄跑 `uv sync`。
   Linux 另外要系統庫 libEGL、libGLESv2（Debian／Ubuntu：`apt install libegl1 libgles2`），不然 MediaPipe 後端會回一行錯誤。
2. 模型檔：`scripts/fetch_pose_models.sh`（MediaPipe full、heavy）；MoveNet Thunder 放 `<GC_MODEL_DIR>/115T/model_float32.onnx`（期中就有）。
3. 影片：`GC_VIDEO_DIR` 指到期中測試影片資料夾（清單在 `docs/standards/SOURCES.md`）。影片不進 repo。
4. 固定測試片（選填）：`GC_FIXED_CLIP` 指到那支影片。沒設或檔案不在，輸出印 `SKIPPED: fixed clip not found`。它的結果每次現跑，不存檔，輸出也不印檔名。

## 跑

在 repo 根目錄：

```bash
# 完整跑一次（約 10 分鐘，Mac mini M4）：寫 raw/，印三張表
uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR

# 不跑模型，只從 raw/ 算表；--check 和 RESULT.md 的表逐字比
uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR --from-cache --check

# 抽一支不用快取重跑，和 raw/ 的數字逐項比（次數、視角、可信度、每一下的時間、旗標）
uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR --only coachmisch --verify-cache

# 左右有沒有對調（同一幀兩個後端，左右肩、左右髖的 x 大小關係）
uv run python experiments/D2b2_pose_backend_compare/lr_check.py \
  --video $GC_VIDEO_DIR/bicep_curl/bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4 --t 5 10 20
```

| 參數 | 說明 |
|---|---|
| `--videos` | 期中測試影片資料夾；沒給就用 `GC_VIDEO_DIR` |
| `--from-cache` | 不跑模型，只從 `raw/` 算表 |
| `--only` | 只跑檔名含這些字的影片（配 `--verify-cache`） |
| `--verify-cache` | 重跑選到的影片，和 `raw/` 逐項比；有差異結束碼 1 |
| `--write` | 把表寫進 `RESULT.md` 的標記區 |
| `--check` | 表和 `RESULT.md` 標記區不同，結束碼 1 |
| `--no-fixed-clip` | 不跑固定測試片 |

MediaPipe 用哪個大小照 `GC_MEDIAPIPE_MODEL`（預設 full）；MoveNet 照 `GC_MOVENET_VARIANT`（預設 thunder）。
MediaPipe 會在 stderr 印很多 C++ 的 log（LiteRT、XNNPACK），不影響結果；要安靜就加 `2>/dev/null`。

## 次數真值（AI判斷，ROY-712）

- `truth_counts.csv`：每支影片一列，欄位同 `eval/labels/manual_counts.csv`，annotator 是 `Claude（AI判斷）`。
- `truth_reps.csv`：每個動作一列（起點、轉折點、終點秒數；`true_rep` 1＝算進真值、0＝看到但不完整；note 以「AI判斷」開頭）。兩個檔的下數對不上，`run.py` 會報錯。
- 一下＝做到轉折點（彎舉頂點、深蹲最低點）再回到起始姿勢。交替彎舉一手算一下。影片重播的畫面照算。邊界情況寫在各列 note 和 RESULT.md。
- 縮圖頁（不進 repo）用 `truth_sheets.py` 重做，只用 OpenCV 解碼、不跑姿勢模型：

```bash
uv run python experiments/D2b2_pose_backend_compare/truth_sheets.py --videos $GC_VIDEO_DIR --out <資料夾> --step 0.25
# 只看一段、裁到人所在的區域（比例），格子放大
uv run python experiments/D2b2_pose_backend_compare/truth_sheets.py --videos $GC_VIDEO_DIR --out <資料夾> \
  --only emily --t0 16.5 --step 0.25 --crop 0.3 0 0.7 1 --tile-w 120 --cols 12 --per-sheet 96
```

## raw/

每個後端一個資料夾（`mediapipe_full/`、`movenet_thunder/`），每支影片三個檔，都沒有影像：

- `<影片>.session.json`：產品流程輸出的 session。
- `<影片>.reps.csv`：每一下一列（rep table）。
- `<影片>.ratios.json`：每幀肩寬對軀幹長比值的統計（中位數、p10、p90、最小、最大、有效幀數、沒抓到人的幀數）。

`run_meta.json` 記機器、版本、模型檔、commit。完整重跑會先清掉 `raw/` 再寫。
