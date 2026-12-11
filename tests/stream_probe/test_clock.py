"""時間碼（ROY-630 X6a）：壓縮、縮放後解得回原值；不是時間碼的畫面回 None；頁面的 JS 和 Python 同一套。"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
import pytest

from groundedcoach.stream.probe import clock
from groundedcoach.stream.probe.clock import decode_clock, encode_clock, stamp_clock

PAGE = Path(__file__).resolve().parents[2] / "src/groundedcoach/stream/probe/static/probe.html"


def _jpeg(img: np.ndarray, quality: int) -> np.ndarray:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def test_1000_values_survive_jpeg_quality_60_on_a_noisy_frame():
    rng = np.random.default_rng(630)
    values = [0, 1, clock.MODULUS - 1, 0x80000000, 0x55555555, 0xAAAAAAAA]
    values += [int(v) for v in rng.integers(0, clock.MODULUS, 1000 - len(values), dtype=np.int64)]
    wrong = []
    for v in values:
        frame = rng.integers(0, 256, (480, 640, 3), dtype=np.uint8)  # 最難的背景：每個像素都是雜訊
        got = decode_clock(_jpeg(stamp_clock(frame, v), 60))
        if got != v:
            wrong.append((v, got))
    assert len(values) == 1000
    assert wrong == []


@pytest.mark.parametrize(
    ("size", "scaled", "quality"),
    [((1280, 720), (1280, 720), 60), ((1280, 720), (640, 360), 40), ((640, 480), (320, 240), 30)],
)
def test_survives_the_resolution_drop_webrtc_does_under_low_bandwidth(size, scaled, quality):
    rng = np.random.default_rng(1)
    for v in rng.integers(0, clock.MODULUS, 100, dtype=np.int64):
        frame = np.full((size[1], size[0], 3), 90, np.uint8)
        stamp_clock(frame, int(v))
        small = cv2.resize(frame, scaled, interpolation=cv2.INTER_AREA)
        assert decode_clock(_jpeg(small, quality)) == int(v)


def test_survives_vp8_and_h264_at_the_page_bitrate_cap():
    av = pytest.importorskip("av", reason="av comes with the live extra (aiortc)")
    ran = []
    for codec in ("libvpx", "libx264"):
        try:
            out = av.CodecContext.create(codec, "w")
        except Exception:  # 這台的 av 沒編這個編碼器
            continue
        out.width, out.height, out.pix_fmt = 640, 480, "yuv420p"
        out.bit_rate = 1_500_000
        out.time_base = Fraction(1, 15)
        dec = av.CodecContext.create("vp8" if codec == "libvpx" else "h264", "r")
        sent, got = [], []
        for i in range(30):
            v = 1_000_000 + i * 67
            img = np.full((480, 640, 3), (i * 7) % 255, np.uint8)
            sent.append(v)
            frame = av.VideoFrame.from_ndarray(stamp_clock(img, v), format="bgr24")
            frame = frame.reformat(format="yuv420p")
            frame.pts = i
            for pkt in out.encode(frame):
                got += [decode_clock(f.to_ndarray(format="bgr24")) for f in dec.decode(pkt)]
        for pkt in out.encode(None):
            got += [decode_clock(f.to_ndarray(format="bgr24")) for f in dec.decode(pkt)]
        assert len(got) >= 20 and got == sent[: len(got)], codec
        ran.append(codec)
    if not ran:
        pytest.skip("this av build has neither libvpx nor libx264")
    print("codecs checked:", ran)


def test_frames_without_a_time_code_decode_to_none():
    rng = np.random.default_rng(2)
    assert decode_clock(np.zeros((480, 640, 3), np.uint8)) is None
    assert decode_clock(np.full((480, 640, 3), 255, np.uint8)) is None
    noise = [rng.integers(0, 256, (480, 640, 3), dtype=np.uint8) for _ in range(300)]
    assert sum(decode_clock(n) is not None for n in noise) == 0
    assert decode_clock(np.zeros((10, 640, 3), np.uint8)) is None  # 畫面比時間碼條還矮
    assert decode_clock(np.zeros((480, 50, 3), np.uint8)) is None  # 格子小於 4 像素


def test_one_flipped_cell_is_rejected_by_the_crc():
    frame = np.full((480, 640, 3), 100, np.uint8)
    stamp_clock(frame, 123456789)
    cw = 640 / clock.COLS
    x = int(10 * cw + cw / 2)  # 第 10 格（資料位元）
    y = int(cw / 2)
    frame[int(y - cw / 4) : int(y + cw / 4), int(x - cw / 4) : int(x + cw / 4)] ^= 255
    assert decode_clock(frame) is None


def test_strip_layout_depends_only_on_width():
    assert encode_clock(5, 640).shape == (clock.strip_height(640), 640, 3)
    assert clock.strip_height(1280) == 2 * clock.strip_height(640)
    assert encode_clock(clock.MODULUS + 5, 640).tobytes() == encode_clock(5, 640).tobytes()
    with pytest.raises(ValueError):
        encode_clock(1, 64)


def test_page_draws_the_same_strip_as_python():
    html = PAGE.read_text(encoding="utf-8")
    m = re.search(r"const COLS = (\d+), ROWS = (\d+), MOD = 2 \*\* (\d+);", html)
    assert m, "probe.html must declare COLS, ROWS, MOD like clock.py"
    assert (int(m[1]), int(m[2]), int(m[3])) == (clock.COLS, clock.ROWS, clock.VALUE_BITS)
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: only the constants were compared")
    code = re.search(r"// ---- time code:.*?\nconst nowMs", html, re.S)
    assert code, "probe.html must keep the time-code block before nowMs"
    values = [0, 1, 4294967295, 2147483648, 123456789, 3000000000]
    script = code[0].removesuffix("const nowMs") + (
        "const out = {};"
        f"for (const v of {values}) {{ const rects = [];"
        " const ctx = { fillStyle: '', fillRect(x, y, w, h) { rects.push([this.fillStyle, x, y, w, h]); } };"
        " drawClock(ctx, 640, v); out[v] = rects; }"
        "console.log(JSON.stringify(out));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    for v, rects in json.loads(out.stdout).items():
        img = np.full((clock.strip_height(640), 640, 3), 7, np.uint8)
        for color, x, y, w, h in rects:
            img[y : y + h, x : x + w] = 255 if color == "#fff" else 0
        assert img.tobytes() == encode_clock(int(v), 640).tobytes(), v
