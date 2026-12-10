"""測試用合成 mp4：彩色漸層背景＋移動方塊，OpenCV mp4v 寫出。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def write_synth_mp4(path: Path, seconds: float = 2.0, fps: int = 30, w: int = 640, h: int = 360):
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    assert out.isOpened()
    xs = np.linspace(60, 200, w, dtype=np.float32)
    ys = np.linspace(80, 180, h, dtype=np.float32)
    base = np.zeros((h, w, 3), np.uint8)
    base[..., 0] = xs[None, :]
    base[..., 1] = ys[:, None]
    base[..., 2] = 150
    for i in range(round(seconds * fps)):
        frame = base.copy()
        x = 20 + (i * 5) % (w - 80)
        cv2.rectangle(frame, (x, h // 2 - 30), (x + 60, h // 2 + 30), (30, 200, 230), -1)
        out.write(frame)
    out.release()
    return path
