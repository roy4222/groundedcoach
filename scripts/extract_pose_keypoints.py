"""把影片每隔幾幀的 MediaPipe Pose 33 個骨架點存成 JSON（ROY-757：前端規則引擎的測試夾具）。

用法（repo 根目錄）：

    scripts/fetch_pose_models.sh full      # 先取得模型檔（不進 repo）
    uv run --frozen python scripts/extract_pose_keypoints.py <影片> <pose_landmarker_full.task> <輸出.json> [--step-fps 15]

- 同一個環境重跑，輸出位元組相同。要和夾具一樣，就用 repo 的 uv.lock 環境（上面的 `uv run --frozen`）：
  cv2 是 opencv-python-headless；改用別的 opencv 套件（例：mediapipe 自帶的 opencv-contrib-python）解出的幀不同。

- 模型：MediaPipe Pose Landmarker（tasks API，VIDEO 模式，只抓 1 個人）。
- 取樣：每 round(來源 fps / step_fps) 幀取 1 幀，所以實際 fps 不一定等於 --step-fps。
  例：來源 23.976 fps、--step-fps 15 → 每 2 幀取 1 → 實際約 12 fps（輸出的 fps 欄位 11.988）。
- 輸出：{"w": 寬, "h": 高, "fps": 實際取樣 fps, "frames": [{"t": 秒, "p": [[x, y, 可見度] × 33] | null}]}
  x、y 是畫面相對座標（0–1，不鏡像），四捨五入到小數 4 位，可見度到 2 位；這幀找不到人時 p 是 null。
  格式同前端 `src/web/src/lib/live/types.ts` 的 PoseFrame。

現有的夾具 `src/web/src/lib/live/fixtures/bicep_curl_side_kimmerle.json` 是用這支、full 模型、--step-fps 15
從 David Kimmerle 的 CC BY 彎舉側面片產生的（署名見同資料夾的 README.md）。影片本身不進 repo。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mpt
from mediapipe.tasks.python import vision


def extract(video: Path, model: Path, step_fps: float) -> dict:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"extract_pose_keypoints: cannot open video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    opts = vision.PoseLandmarkerOptions(
        base_options=mpt.BaseOptions(model_asset_path=str(model)),
        running_mode=vision.RunningMode.VIDEO,
        num_poses=1,
    )
    every = max(1, round(fps / step_fps))
    frames: list[dict] = []
    with vision.PoseLandmarker.create_from_options(opts) as landmarker:
        i = 0
        while True:
            ok, img = cap.read()
            if not ok:
                break
            if i % every == 0:
                t_ms = int(i * 1000 / fps)
                rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                res = landmarker.detect_for_video(
                    mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), t_ms
                )
                pts = None
                if res.pose_landmarks:
                    pts = [
                        [round(p.x, 4), round(p.y, 4), round(p.visibility, 2)]
                        for p in res.pose_landmarks[0]
                    ]
                frames.append({"t": round(t_ms / 1000, 3), "p": pts})
            i += 1
    cap.release()
    return {"w": w, "h": h, "fps": fps / every, "frames": frames}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("video", type=Path, help="來源影片")
    ap.add_argument("model", type=Path, help="pose_landmarker_*.task 模型檔")
    ap.add_argument("out", type=Path, help="輸出的 JSON")
    ap.add_argument(
        "--step-fps", type=float, default=15.0, help="想要的取樣 fps（預設 15，實際值見上）"
    )
    a = ap.parse_args(argv)
    data = extract(a.video, a.model, a.step_fps)
    a.out.write_text(json.dumps(data, separators=(",", ":")))
    with_pose = sum(1 for f in data["frames"] if f["p"])
    print(
        f"{a.out}: frames {len(data['frames'])}, with pose {with_pose}, "
        f"size {data['w']}x{data['h']}, fps {data['fps']:.3f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
