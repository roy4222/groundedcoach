"""送進決策模型之前處理關鍵幀：轉正、縮放、壓到 300 KB 以下，不合格就擋下。

三家都拿到同一份處理後的圖（X1b 才比得起來），所以限制取三家最嚴的
（OpenRouter Decisions 指南，2026-12-11 讀）：
  - Jev：只收 JPEG／PNG，每邊 256–1,568 px，不套用 EXIF 方向。
  - Clef-flash：每次最多 4 張，每張編碼前約 300 KB 以下（超過回 413）。
一律重新編碼成 JPEG：OpenCV 解碼時套用 EXIF 方向，重新編碼後沒有 EXIF，Jev 拿到的就是轉正的像素。
太小的圖不放大（放大不會多出細節），直接擋下回原因。
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from groundedcoach.errors import GCError

JPEG_QUALITIES = (90, 85, 80, 70, 60, 50)
SHRINK_STEP = 0.8  # 品質壓到底還太大時，每次縮成 0.8 倍


@dataclass(frozen=True)
class ImageLimits:
    min_side: int = 256
    max_side: int = 1568
    max_bytes: int = 300_000
    max_images: int = 4


LIMITS = ImageLimits()


class ImageRejected(GCError):
    """這張（或這組）圖不能送。code 給程式判斷，detail 給人看。"""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class PreparedImage:
    data: bytes  # 轉正、縮放後的 JPEG，沒有 EXIF
    width: int
    height: int
    name: str  # 只放檔名，不放路徑
    mime: str = "image/jpeg"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def data_url(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode()}"


def _read(source: Path | bytes, name: str | None) -> tuple[bytes, str]:
    if isinstance(source, bytes):
        return source, name or "frame"
    path = Path(source)
    if not path.is_file():
        raise ImageRejected("frame_not_found", f"找不到關鍵幀 {path.name}")
    try:
        return path.read_bytes(), name or path.name
    except OSError as e:
        raise ImageRejected(
            "unreadable_image", f"{path.name} 讀不到（{type(e).__name__}）"
        ) from None


def _encode(img: np.ndarray, quality: int) -> bytes:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ImageRejected("unreadable_image", "JPEG 編碼失敗")
    return buf.tobytes()


def _resize(img: np.ndarray, scale: float) -> np.ndarray:
    h, w = img.shape[:2]
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    return cv2.resize(img, size, interpolation=cv2.INTER_AREA)


def prepare_image(
    source: Path | bytes, *, name: str | None = None, limits: ImageLimits = LIMITS
) -> PreparedImage:
    """一張圖：讀檔 → 轉正（EXIF）→ 長邊縮到 max_side → JPEG 壓到 max_bytes 以下。"""
    raw, name = _read(source, name)
    # IMREAD_COLOR 會套用 EXIF 方向、丟掉 alpha；看檔頭判斷格式，不看副檔名
    try:
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
    except cv2.error:  # 0 byte 或壞掉的檔，OpenCV 會直接丟例外
        img = None
    if img is None:
        raise ImageRejected("unreadable_image", f"{name} 讀不出來（要是 JPEG 或 PNG）")
    h, w = img.shape[:2]
    if min(w, h) < limits.min_side:
        raise ImageRejected(
            "image_too_small",
            f"{name} 是 {w}×{h}，每邊要至少 {limits.min_side} px（Jev 的限制）",
        )
    if max(w, h) > limits.max_side:
        img = _resize(img, limits.max_side / max(w, h))
    while True:
        h, w = img.shape[:2]
        if min(w, h) < limits.min_side:
            raise ImageRejected(
                "image_too_small",
                f"{name} 縮到 {w}×{h} 才放得進上限，短邊不到 {limits.min_side} px",
            )
        for q in JPEG_QUALITIES:
            data = _encode(img, q)
            if len(data) <= limits.max_bytes:
                return PreparedImage(data=data, width=w, height=h, name=name)
        if min(w, h) * SHRINK_STEP < limits.min_side:
            raise ImageRejected(
                "image_too_large",
                f"{name} 壓到品質 {JPEG_QUALITIES[-1]}、{w}×{h} 還有 {len(data)} bytes，"
                f"超過 {limits.max_bytes}（Clef-flash 的限制）",
            )
        img = _resize(img, SHRINK_STEP)


def prepare_frames(
    sources: Sequence[Path | bytes], *, limits: ImageLimits = LIMITS
) -> list[PreparedImage]:
    """一組關鍵幀：張數先檢查（Clef-flash 最多 4 張），再一張一張處理。"""
    if not sources:
        raise ImageRejected("no_frames", "沒有關鍵幀")
    if len(sources) > limits.max_images:
        raise ImageRejected(
            "too_many_images",
            f"{len(sources)} 張關鍵幀，一次最多 {limits.max_images} 張（Clef-flash 的限制）",
        )
    return [
        prepare_image(s, name=f"frame{i}" if isinstance(s, bytes) else None, limits=limits)
        for i, s in enumerate(sources, 1)
    ]
