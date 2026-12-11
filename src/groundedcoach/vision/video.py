"""影片讀取（cv2.VideoCapture）：probe 與逐幀產生器（docs/spec.md §6.1）。"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from groundedcoach.errors import GCError


@dataclass
class VideoInfo:
    path: Path
    fps: float
    width: int
    height: int
    n_frames: int
    duration_sec: float


def _open(path: Path) -> cv2.VideoCapture:
    path = Path(path)
    cap = cv2.VideoCapture(str(path)) if path.is_file() else None
    if cap is None or not cap.isOpened():
        if cap is not None:
            cap.release()
        raise GCError(f"cannot open video: {path}")
    return cap


def probe(path: Path) -> VideoInfo:
    cap = _open(path)
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    finally:
        cap.release()
    return VideoInfo(Path(path), fps, w, h, n, n / fps if fps > 0 else 0.0)


def iter_frames(
    path: Path, *, max_fps: float | None = None, bgr: bool = False
) -> Iterator[tuple[int, float, np.ndarray]]:
    """產生 (frame_idx, t_sec, rgb)；bgr=True 改回原始 BGR。

    max_fps 用跳幀降採樣（不重新取樣）；frame_idx 與 t_sec 都照原始影片的幀號與 fps。
    跳掉的幀只 grab（往前移），不 retrieve：省掉轉成 BGR 影像、複製與轉 RGB（ROY-684）。
    壓縮串流本身仍要逐幀解（P／B 幀靠前一幀），這部分省不掉。
    """
    cap = _open(path)
    fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    step = 1.0 / max_fps if max_fps and max_fps < fps else 0.0
    next_t = 0.0
    eps = 0.25 / fps
    idx = 0
    try:
        while cap.grab():
            t = idx / fps
            if t + eps >= next_t:
                next_t += step
                ok, frame = cap.retrieve()
                if not ok:
                    break
                yield idx, t, frame if bgr else cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            idx += 1
    finally:
        cap.release()
