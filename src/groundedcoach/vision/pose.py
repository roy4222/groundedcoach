"""MoveNet（onnxruntime）包裝與 letterbox（docs/spec.md §6.1）。

ORT 設定照 brief §6：intra 4／inter 1／spinning 關。輸入 layout 由 get_inputs() 實測決定，不寫死。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np
import onnxruntime as ort

from groundedcoach.config import Settings
from groundedcoach.errors import GCError

SPINNING_KEY = "session.intra_op.allow_spinning"


class PoseModel(Protocol):
    input_size: int  # 192 或 256

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        """(S,S,3) uint8 → (17,3) [y,x,score]，y／x 為正方形輸入的相對座標。"""
        ...


def make_session_options(settings: Settings) -> ort.SessionOptions:
    so = ort.SessionOptions()
    so.intra_op_num_threads = settings.ort_intra_threads
    so.inter_op_num_threads = 1
    so.add_session_config_entry(SPINNING_KEY, "0")
    return so


def assert_ort_options(so: ort.SessionOptions, settings: Settings | None = None) -> None:
    """不符合 brief §6 就 raise GCError（AC-02 反向測試用）。"""
    problems = []
    if settings is not None and so.intra_op_num_threads != settings.ort_intra_threads:
        problems.append(f"intra_op_num_threads={so.intra_op_num_threads}")
    if so.inter_op_num_threads != 1:
        problems.append(f"inter_op_num_threads={so.inter_op_num_threads}")
    spinning = so.get_session_config_entry(SPINNING_KEY)
    if spinning != "0":
        problems.append(f"{SPINNING_KEY}={spinning!r}")
    if problems:
        raise GCError("ORT options violate brief §6: " + ", ".join(problems))


class MoveNetORT:
    def __init__(self, onnx_path: Path, settings: Settings):
        onnx_path = Path(onnx_path)
        if not onnx_path.exists():
            raise GCError(f"pose onnx not found: {onnx_path} (set GC_MODEL_DIR or GC_POSE_ONNX)")
        self.onnx_path = onnx_path
        self.session_options = make_session_options(settings)
        assert_ort_options(self.session_options, settings)
        self._sess = ort.InferenceSession(
            str(onnx_path), sess_options=self.session_options, providers=["CPUExecutionProvider"]
        )
        inp = self._sess.get_inputs()[0]
        shape = list(inp.shape)
        if len(shape) == 4 and shape[3] == 3 and shape[1] == shape[2]:
            self.layout, size = "NHWC", shape[1]
        elif len(shape) == 4 and shape[1] == 3 and shape[2] == shape[3]:
            self.layout, size = "NCHW", shape[2]
        else:
            raise GCError(f"unsupported pose input shape {shape} in {onnx_path}")
        if not isinstance(size, int):
            raise GCError(f"dynamic pose input size {shape} in {onnx_path}")
        self.input_size: int = size
        self._input_name = inp.name
        self._shape = shape
        self._dtype = {"tensor(float)": "float32"}.get(inp.type, inp.type)
        self.last_run_ms: float = 0.0  # 只量 session.run（FramePose.pose_ms 用）

    @property
    def input_spec(self) -> dict:
        return {
            "name": self._input_name,
            "shape": self._shape,
            "layout": self.layout,
            "dtype": self._dtype,
        }

    def infer(self, rgb_square: np.ndarray) -> np.ndarray:
        s = self.input_size
        if rgb_square.shape != (s, s, 3):
            raise ValueError(f"expected ({s},{s},3) input, got {rgb_square.shape}")
        x = rgb_square.astype(np.float32)[None]  # 0–255 直接餵（spec §2 實測）
        if self.layout == "NCHW":
            x = np.ascontiguousarray(x.transpose(0, 3, 1, 2))
        t0 = time.perf_counter()
        out = self._sess.run(None, {self._input_name: x})[0]
        self.last_run_ms = (time.perf_counter() - t0) * 1000.0
        return np.asarray(out, dtype=np.float32).reshape(17, 3)


@dataclass(frozen=True)
class LetterboxInfo:
    """原圖（src_w×src_h）縮放後貼進 size×size 正方形的位置；sx／sy 是實際縮放比。"""

    src_w: int
    src_h: int
    size: int
    new_w: int
    new_h: int
    pad_x: int
    pad_y: int

    @property
    def sx(self) -> float:
        return self.new_w / self.src_w

    @property
    def sy(self) -> float:
        return self.new_h / self.src_h


def letterbox(rgb: np.ndarray, size: int) -> tuple[np.ndarray, LetterboxInfo]:
    """等比縮放到長邊＝size，置中補黑邊，不壓扁。"""
    h, w = rgb.shape[:2]
    scale = size / max(h, w)
    new_w = max(1, min(size, round(w * scale)))
    new_h = max(1, min(size, round(h * scale)))
    pad_x = (size - new_w) // 2
    pad_y = (size - new_h) // 2
    out = np.zeros((size, size, 3), dtype=np.uint8)
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
    out[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = cv2.resize(
        rgb, (new_w, new_h), interpolation=interp
    )
    return out, LetterboxInfo(w, h, size, new_w, new_h, pad_x, pad_y)


def unletterbox(kp_sq: np.ndarray, info: LetterboxInfo) -> np.ndarray:
    """正方形相對座標 → 原圖相對座標；score 欄不變。"""
    out = np.array(kp_sq, dtype=np.float64, copy=True)
    out[:, 0] = (out[:, 0] * info.size - info.pad_y) / info.sy / info.src_h
    out[:, 1] = (out[:, 1] * info.size - info.pad_x) / info.sx / info.src_w
    return out.astype(np.float32) if np.asarray(kp_sq).dtype == np.float32 else out
