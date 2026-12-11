"""左右有沒有對調：同一幀跑 MediaPipe 與 MoveNet，比左肩、右肩、左髖、右髖四點的 x 大小順序。

判定（lr_consistent）：四點裡每一組「一左一右」（左肩對右肩、左髖對右髖、左肩對右髖、左髖對右肩），
兩個後端的 x 大小關係都相同。同一側的兩點（左肩對左髖、右肩對右髖）上下對齊、x 幾乎一樣，
大小關係只是雜訊、和左右對調無關，所以不算進判定；四點完整順序（same_order）照樣印出來。

兩個後端都先吃目標時間前 1 秒的幀再看目標那一幀：MoveNet 的 tracker 第一幀是全幀推論
（1280×720 縮到 256 邊長，人很小、點不準），第二幀起才裁人；這樣比的是產品流程裡的點。

用法（repo 根目錄）：
  uv run python experiments/D2b2_pose_backend_compare/lr_check.py \
      --video $GC_VIDEO_DIR/bicep_curl/bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4 \
      --t 5 10 15
結束碼：0 每一幀 lr_consistent 都成立；1 有一幀左右關係不同；2 模型、影片不在。
只印數字，不存圖。
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError
from groundedcoach.schema import KP
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.video import iter_frames

POINTS = ("left_shoulder", "right_shoulder", "left_hip", "right_hip")
CROSS_PAIRS = tuple(
    (a, b) for a in POINTS if a.startswith("left") for b in POINTS if b.startswith("right")
)  # 一左一右的 4 組
BACKENDS = ("mediapipe", "movenet")
WARMUP_SEC = 1.0


def frames_up_to(video: Path, t_sec: float, warmup: float = WARMUP_SEC) -> list:
    """[t_sec - warmup, t_sec] 的幀，最後一幀是第一個 t ≥ t_sec 的幀。"""
    frames = []
    for frame_idx, t, rgb in iter_frames(video):
        if t >= t_sec - warmup:
            frames.append((frame_idx, t, rgb))
        if t >= t_sec:
            return frames
    raise GCError(f"video shorter than {t_sec} s: {video}")


def points_x(backend_name: str, frames: list, settings: Settings) -> dict:
    """依序餵 frames，回最後一幀的四個點。"""
    b = make_backend(backend_name, settings=load_pose_settings(settings))
    try:
        for frame_idx, t, rgb in frames:
            pose = b.process(rgb, frame_idx, t)
        name = b.name
    finally:
        b.close()
    xs = {p: round(float(pose.keypoints[KP[p], 1]), 4) for p in POINTS}
    scores = {p: round(float(pose.keypoints[KP[p], 2]), 3) for p in POINTS}
    order = sorted(POINTS, key=lambda p: xs[p])  # 畫面由左到右
    return {"model": name, "x": xs, "score": scores, "order": order}


def cross_relations(xs: dict) -> dict[str, str]:
    """每組一左一右：左點在右點的畫面左邊 ⇒ "<"，否則 ">"。"""
    return {f"{a}|{b}": "<" if xs[a] < xs[b] else ">" for a, b in CROSS_PAIRS}


def check(video: Path, settings: Settings, t_sec: float = 5.0) -> dict:
    """一幀的結果：{"t", "mediapipe": {...}, "movenet": {...}, "same_order", "lr_consistent"}。"""
    frames = frames_up_to(Path(video), t_sec)
    frame_idx, t, _ = frames[-1]
    out: dict = {"t": round(t, 3), "frame_idx": frame_idx}
    for name in BACKENDS:
        out[name] = points_x(name, frames, settings)
    for name in BACKENDS:
        out[name]["cross"] = cross_relations(out[name]["x"])
    out["same_order"] = out["mediapipe"]["order"] == out["movenet"]["order"]
    out["lr_consistent"] = out["mediapipe"]["cross"] == out["movenet"]["cross"]
    return out


def _report(r: dict) -> bool:
    print(
        f" t={r['t']}s frame={r['frame_idx']} lr_consistent={r['lr_consistent']} "
        f"same_order(4 points)={r['same_order']}"
    )
    for name in BACKENDS:
        b = r[name]
        xs = " ".join(f"{p}={b['x'][p]:.4f}({b['score'][p]:.2f})" for p in POINTS)
        print(f"   {b['model']:<16} x(score): {xs}")
        print(f"   {'':<16} left→right: {' < '.join(b['order'])}")
    return r["lr_consistent"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", type=Path, nargs="+", required=True)
    ap.add_argument("--t", type=float, nargs="+", default=[5.0], help="要看的秒數（可多個）")
    args = ap.parse_args(argv)
    settings = dataclasses.replace(load_settings(), runs_dir=Path("/nonexistent"))
    ok = True
    try:
        for video in args.video:
            print(f"video: {video.name}")
            for t in args.t:
                ok &= _report(check(video, settings, t))
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 2
    print("lr_check: PASS" if ok else "lr_check: FAIL (left/right swapped in some frame)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
