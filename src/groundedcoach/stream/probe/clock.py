"""時間碼：把一個毫秒數畫成畫面最上面的一條黑白方塊，壓縮、縮放後還解得回來（ROY-630 X6a）。

送端（診斷頁、scripts/live_replay.py）用自己的時鐘取毫秒數，取 2**32 的餘數，畫在每一幀的最上面；
後端解出來原樣回傳（probe_echo 的 t_encoded），送端用同一個時鐘算來回時間，兩台不必對時。

版面只跟畫面「寬」有關，所以 WebRTC 中途把解析度降一半也解得回來：
- 一條 ROWS 列 × COLS 欄的正方形格子，格寬 = 畫面寬 / COLS，貼齊畫面左上角。
- 第 0 格白、第 1 格黑（解碼時拿來定黑白的分界），接著 32 格是數值（高位在前），
  最後 16 格是 CRC-16/CCITT-FALSE（擋掉真鏡頭畫面被誤讀成時間碼）。白＝1、黑＝0。
- 解碼只取每格中間一半的平均亮度，邊緣被壓糊也不影響。

診斷頁的 JavaScript 照同一份版面畫（static/probe.html 的 drawClock），改這裡要一起改。
"""

from __future__ import annotations

import numpy as np

COLS = 25
ROWS = 2
VALUE_BITS = 32
CRC_BITS = 16
MODULUS = 1 << VALUE_BITS
MIN_CONTRAST = 60  # 白格和黑格的亮度差（0–255）不到這個就當作沒有時間碼

_N_CELLS = 2 + VALUE_BITS + CRC_BITS
assert _N_CELLS == COLS * ROWS


def crc16(value: int) -> int:
    """CRC-16/CCITT-FALSE（多項式 0x1021、初值 0xFFFF），算在 4 個位元組（高位在前）上。"""
    crc = 0xFFFF
    for byte in value.to_bytes(4, "big"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def cell_bits(ms: int) -> list[int]:
    """畫面上每一格的值（0 黑、1 白），由左到右、由上到下。"""
    value = int(ms) % MODULUS
    data = [(value >> (VALUE_BITS - 1 - i)) & 1 for i in range(VALUE_BITS)]
    crc = crc16(value)
    check = [(crc >> (CRC_BITS - 1 - i)) & 1 for i in range(CRC_BITS)]
    return [1, 0, *data, *check]


def strip_height(width: int) -> int:
    """時間碼條的高度（像素）：ROWS 格高，格寬 = width / COLS。"""
    return round(ROWS * width / COLS)


def _edges(n: int, size: float) -> list[int]:
    return [round(i * size / n) for i in range(n + 1)]


def encode_clock(ms: int, width: int = 640) -> np.ndarray:
    """毫秒數 → 時間碼條（BGR uint8，形狀 (strip_height(width), width, 3)），貼在畫面最上面。"""
    if width < COLS * 4:
        raise ValueError(f"width must be at least {COLS * 4} px, got {width}")
    h = strip_height(width)
    xs, ys = _edges(COLS, width), _edges(ROWS, h)
    strip = np.zeros((h, width, 3), np.uint8)
    for i, bit in enumerate(cell_bits(ms)):
        if bit:
            r, c = divmod(i, COLS)
            strip[ys[r] : ys[r + 1], xs[c] : xs[c + 1]] = 255
    return strip


def stamp_clock(frame: np.ndarray, ms: int) -> np.ndarray:
    """把時間碼條畫進 frame（BGR，原地改）的最上面，回傳 frame。"""
    strip = encode_clock(ms, frame.shape[1])
    frame[: strip.shape[0]] = strip
    return frame


def _cell_means(gray: np.ndarray) -> np.ndarray:
    h_img, width = gray.shape[:2]
    cw = width / COLS
    if strip_height(width) > h_img or cw < 4:
        return np.empty(0)
    means = np.empty(_N_CELLS)
    for i in range(_N_CELLS):
        r, c = divmod(i, COLS)
        x0, y0 = c * cw, r * cw
        x_lo, x_hi = int(x0 + cw / 4), max(int(x0 + 3 * cw / 4), int(x0 + cw / 4) + 1)
        y_lo, y_hi = int(y0 + cw / 4), max(int(y0 + 3 * cw / 4), int(y0 + cw / 4) + 1)
        means[i] = gray[y_lo:y_hi, x_lo:x_hi].mean()
    return means


def decode_clock(bgr: np.ndarray) -> int | None:
    """畫面（BGR 或灰階 uint8）→ 送端編進去的毫秒數（0 ≤ 值 < 2**32）；沒有時間碼或讀不出來回 None。"""
    if bgr is None or bgr.ndim not in (2, 3) or bgr.size == 0:
        return None
    if bgr.ndim == 3:
        # 只要上面那一條；BT.601 亮度，和 cv2.cvtColor(BGR2GRAY) 一樣
        top = bgr[: strip_height(bgr.shape[1]) + 1].astype(np.float32)
        gray = top[..., 0] * 0.114 + top[..., 1] * 0.587 + top[..., 2] * 0.299
    else:
        gray = bgr.astype(np.float32)
    means = _cell_means(gray)
    if means.size == 0:
        return None
    white, black = means[0], means[1]
    if white - black < MIN_CONTRAST:
        return None
    bits = (means[2:] > (white + black) / 2).astype(int)
    value = int("".join(map(str, bits[:VALUE_BITS])), 2)
    check = int("".join(map(str, bits[VALUE_BITS:])), 2)
    return value if check == crc16(value) else None
