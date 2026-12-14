# 即時規則引擎的測試夾具

## `synth.ts`（合成骨架，ROY-785 PR4 從 `engine.test.ts` 搬出來）

- 用幾何算出 33 點，讓主角度照設計的曲線走；8 個動作各一個身體（`BODY`），`Pose` 的 `arm` 每個動作意思不同（檔案開頭有寫）。
- `engine.test.ts`、`bodyweight.test.ts`（徒手三個動作）、`e2e/live-bodyweight.spec.ts`（重播骨架點）共用。不是真片，只證明規則的算法和方向，不算門檻校正。

## `bicep_curl_side_kimmerle.json`

- 內容：側面（3/4 側）啞鈴彎舉，每幀 MediaPipe Pose 的 33 個骨架點（格式見 `../types.ts` 的 `PoseFrame`，外面多包 `w`、`h`、`fps`）。肉眼 10 下，`engine.test.ts` 期望計入 10 下。
- 來源影片：`bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4`（35.1 s、1280×720、約 23.976 fps）。影片不進 repo。
- 怎麼產生：`scripts/extract_pose_keypoints.py`，MediaPipe Pose Landmarker full、tasks API 的 VIDEO 模式、`--step-fps 15`。來源是 23.976 fps，每 2 幀取 1，**實際約 12 fps**（檔案的 `fps` 欄位是 11.988）。
- 環境（2026-12-13，Mac mini，repo 根目錄 `uv run --frozen`，照 `uv.lock`）：Python 3.13.12、mediapipe 1.3.0、opencv-python-headless 5.0.0.93（cv2 5.0.0）、numpy 2.5.4。模型 `pose_landmarker_full.task` 的 sha256 是 `4eaa5eb7a98365221087693fcc286334cf0858e2eb6e15b506aa4a7ecdcec4ad`（同 `scripts/fetch_pose_models.sh` 釘的版本）。
- 同環境重跑兩次位元組相同，這個檔的 sha256 是 `c2dc3700aafa99ecf5585632c96f1831d8a3b139f962283d233f22718f06f6ff`。換 opencv 套件（例：mediapipe 自帶的 opencv-contrib-python）解出的幀會不同，產出也會不同。
- 署名（CC BY）：David Kimmerle，〈Bicep Curl Dumbbell〉，https://www.youtube.com/watch?v=P8MNX2ocp2U ，YouTube Creative Commons Attribution license。測試影片清單見 `docs/standards/SOURCES.md`。
