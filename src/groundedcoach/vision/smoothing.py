"""時間軸平滑：每個 y／x 各自取最近 window 幀中位數；score 取當幀（spec §5 門檻表：5 幀中位數）。"""

from __future__ import annotations

from collections import deque

import numpy as np


class KeypointSmoother:
    def __init__(self, window: int = 5):
        if window < 1:
            raise ValueError("window must be >= 1")
        self.window = window
        self._buf: deque[np.ndarray] = deque(maxlen=window)

    def push(self, kp: np.ndarray) -> np.ndarray:
        kp = np.asarray(kp)
        self._buf.append(kp[:, :2].copy())
        out = kp.copy()
        out[:, :2] = np.median(np.stack(self._buf), axis=0)
        return out

    def reset(self) -> None:
        self._buf.clear()
