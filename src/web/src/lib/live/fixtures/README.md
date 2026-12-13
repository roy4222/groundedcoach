# 即時規則引擎的測試夾具

## `bicep_curl_side_kimmerle.json`

- 內容：側面（3/4 側）啞鈴彎舉，每幀 MediaPipe Pose 的 33 個骨架點（格式見 `../types.ts` 的 `PoseFrame`，外面多包 `w`、`h`、`fps`）。肉眼 10 下，`engine.test.ts` 期望計入 10 下。
- 來源影片：`bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4`（35.1 s、1280×720、約 23.976 fps）。影片不進 repo。
- 怎麼產生：`scripts/extract_pose_keypoints.py`，MediaPipe Pose Landmarker full、tasks API 的 VIDEO 模式、`--step-fps 15`。來源是 23.976 fps，每 2 幀取 1，**實際約 12 fps**（檔案的 `fps` 欄位是 11.988）。
- 署名（CC BY）：David Kimmerle，〈Bicep Curl Dumbbell〉，https://www.youtube.com/watch?v=P8MNX2ocp2U ，YouTube Creative Commons Attribution license。測試影片清單見 `docs/standards/SOURCES.md`。
