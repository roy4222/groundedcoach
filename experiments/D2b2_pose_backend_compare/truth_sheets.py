"""ROY-712：把期中 9 支片做成縮圖頁，給看片判斷次數真值用。

每支影片每隔 --step 秒取一幀（取時間最近的那幀），縮小後排成格子，左上角印秒數。
只用 OpenCV 逐幀解碼，不跑姿勢模型，所以和兩個後端的輸出無關。
縮圖頁不進 repo（影片是 CC BY 但 repo 不放影像）；同樣的參數重跑會得到同樣的頁。

用法（repo 根目錄）：
  uv run python experiments/D2b2_pose_backend_compare/truth_sheets.py \
      --videos $GC_VIDEO_DIR --out <資料夾> [--only coachmisch] [--step 0.25] [--t0 10 --t1 20]
結束碼：0 成功；2 影片不在或打不開。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import VIDEOS, _short  # noqa: E402


def sample_times(
    duration: float, step: float, t0: float = 0.0, t1: float | None = None
) -> list[float]:
    """t0 起每 step 秒一個取樣點，不超過 t1（沒給就是片長）。"""
    end = duration if t1 is None else min(t1, duration)
    n = int(np.floor((end - t0) / step + 1e-9)) + 1
    return [round(t0 + i * step, 3) for i in range(n) if t0 + i * step <= end + 1e-9]


def grab(video: Path, times: list[float]) -> tuple[list[tuple[float, np.ndarray]], float]:
    """逐幀解碼，取每個取樣時間最近的那一幀；回 [(該幀秒數, BGR 影像)], fps。"""
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise OSError(f"cannot open {video}")
    fps = cap.get(cv2.CAP_PROP_FPS)
    want = sorted({int(round(t * fps)) for t in times})
    out: list[tuple[float, np.ndarray]] = []
    idx = 0
    wi = 0
    while wi < len(want):
        ok, frame = cap.read()
        if not ok:
            break
        if idx == want[wi]:
            out.append((idx / fps, frame))
            wi += 1
        idx += 1
    cap.release()
    return out, fps


def crop(img: np.ndarray, box: tuple[float, float, float, float] | None) -> np.ndarray:
    """box＝(x0, y0, x1, y1)，畫面寬高的比例；None＝整張。"""
    if box is None:
        return img
    h, w = img.shape[:2]
    x0, y0, x1, y1 = box
    return img[int(y0 * h) : int(y1 * h), int(x0 * w) : int(x1 * w)]


def tile(frames: list[tuple[float, np.ndarray]], cols: int, tile_w: int) -> np.ndarray:
    h0, w0 = frames[0][1].shape[:2]
    tile_h = int(round(tile_w * h0 / w0))
    rows = (len(frames) + cols - 1) // cols
    sheet = np.full((rows * tile_h, cols * tile_w, 3), 255, np.uint8)
    for k, (t, img) in enumerate(frames):
        small = cv2.resize(img, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
        label = f"{t:.2f}"
        cv2.rectangle(small, (0, 0), (8 + 11 * len(label), 20), (0, 0, 0), -1)
        cv2.putText(small, label, (3, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)
        cv2.rectangle(small, (0, 0), (tile_w - 1, tile_h - 1), (128, 128, 128), 1)
        r, c = divmod(k, cols)
        sheet[r * tile_h : (r + 1) * tile_h, c * tile_w : (c + 1) * tile_w] = small
    return sheet


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--videos", default=os.environ.get("GC_VIDEO_DIR"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", nargs="*", default=None, help="只做檔名含這些字的影片")
    ap.add_argument("--step", type=float, default=0.25, help="取樣間隔（秒）")
    ap.add_argument("--t0", type=float, default=0.0)
    ap.add_argument("--t1", type=float, default=None)
    ap.add_argument("--cols", type=int, default=8)
    ap.add_argument("--tile-w", type=int, default=192)
    ap.add_argument("--per-sheet", type=int, default=48, help="每頁幾格")
    ap.add_argument(
        "--crop", type=float, nargs=4, default=None, metavar=("X0", "Y0", "X1", "Y1"),
        help="只留這個區域（畫面寬高的比例），人比較大",
    )  # fmt: skip
    a = ap.parse_args(argv)
    if not a.videos:
        print("error: --videos or GC_VIDEO_DIR is required", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for rel, _, _ in VIDEOS:
        if a.only and not any(s in rel for s in a.only):
            continue
        video = Path(a.videos) / rel
        if not video.is_file():
            print(f"error: video not found: {rel}", file=sys.stderr)
            return 2
        cap = cv2.VideoCapture(str(video))
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        fps = cap.get(cv2.CAP_PROP_FPS)
        cap.release()
        times = sample_times(n / fps, a.step, a.t0, a.t1)
        frames, _ = grab(video, times)
        frames = [(t, crop(img, a.crop)) for t, img in frames]
        for p in range(0, len(frames), a.per_sheet):
            chunk = frames[p : p + a.per_sheet]
            name = f"{_short(rel)}_{chunk[0][0]:06.2f}-{chunk[-1][0]:06.2f}.jpg"
            cv2.imwrite(
                str(out / name), tile(chunk, a.cols, a.tile_w), [cv2.IMWRITE_JPEG_QUALITY, 85]
            )
            print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
