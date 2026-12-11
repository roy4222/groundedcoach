"""imageprep：送出前把關鍵幀轉正、縮到上限、壓到 300 KB 以下；太小或太多就擋下。"""

from __future__ import annotations

import struct

import cv2
import numpy as np
import pytest

from groundedcoach.judge.imageprep import (
    LIMITS,
    ImageRejected,
    prepare_frames,
    prepare_image,
)


def _jpeg(w: int, h: int, *, noise: bool = False) -> bytes:
    if noise:
        img = np.random.default_rng(0).integers(0, 256, (h, w, 3), dtype=np.uint8)
    else:
        img = np.full((h, w, 3), 128, np.uint8)
        img[:, : w // 2] = (0, 0, 255)  # 左半紅：看得出有沒有轉
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 100])
    assert ok
    return buf.tobytes()


def _with_exif_orientation(jpeg: bytes, orientation: int) -> bytes:
    """在 SOI 後面插一段只有 Orientation 標籤的 EXIF（APP1）。"""
    ifd = struct.pack(">H", 1) + struct.pack(">HHIHH", 0x0112, 3, 1, orientation, 0)
    tiff = b"MM\x00\x2a" + struct.pack(">I", 8) + ifd + struct.pack(">I", 0)
    payload = b"Exif\x00\x00" + tiff
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload + jpeg[2:]


def _decode(data: bytes) -> np.ndarray:
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert img is not None
    return img


def test_ok_frame_becomes_jpeg_data_url():
    img = prepare_image(_jpeg(512, 288), name="f1.jpg")
    assert (img.width, img.height) == (512, 288)
    assert img.mime == "image/jpeg"
    assert img.data.startswith(b"\xff\xd8\xff")
    assert img.data_url.startswith("data:image/jpeg;base64,")
    assert len(img.sha256) == 64
    assert img.name == "f1.jpg"


def test_200x200_is_rejected_before_sending():
    with pytest.raises(ImageRejected) as e:
        prepare_image(_jpeg(200, 200), name="small.jpg")
    assert e.value.code == "image_too_small"
    assert "200×200" in e.value.detail
    assert "256" in e.value.detail
    assert "small.jpg" in e.value.detail


def test_large_frame_is_scaled_down_to_max_side():
    img = prepare_image(_jpeg(3000, 1500))
    assert max(img.width, img.height) == LIMITS.max_side
    assert (img.width, img.height) == (1568, 784)


def test_noisy_frame_is_compressed_under_300kb():
    raw = _jpeg(1500, 1000, noise=True)
    assert len(raw) > LIMITS.max_bytes  # 前提：原圖超過上限
    img = prepare_image(raw)
    assert len(img.data) <= LIMITS.max_bytes
    assert min(img.width, img.height) >= LIMITS.min_side


def test_exif_orientation_is_applied_and_stripped():
    # 6 號方向＝拍的時候轉了 90°：存的是 300×200 橫圖，看的人要看到 200×300 直圖
    raw = _with_exif_orientation(_jpeg(300 * 2, 200 * 2), 6)
    img = prepare_image(raw)
    assert (img.width, img.height) == (400, 600)
    assert b"Exif" not in img.data  # 重新編碼後沒有 EXIF，Jev 拿到的就是轉正的像素
    out = _decode(img.data)
    assert out.shape[:2] == (600, 400)
    # 原本左半紅 → 順時針轉 90° 後在上半
    top, bottom = out[:100].mean(axis=(0, 1)), out[-100:].mean(axis=(0, 1))
    assert top[2] > 200 and bottom[2] < 200


def test_png_input_is_accepted_and_sent_as_jpeg():
    ok, buf = cv2.imencode(".png", np.full((300, 300, 4), 200, np.uint8))
    assert ok
    img = prepare_image(buf.tobytes())
    assert img.mime == "image/jpeg"


def test_unreadable_bytes_are_rejected():
    with pytest.raises(ImageRejected) as e:
        prepare_image(b"not an image", name="x.jpg")
    assert e.value.code == "unreadable_image"


def test_missing_file_is_rejected(tmp_path):
    with pytest.raises(ImageRejected) as e:
        prepare_image(tmp_path / "nope.jpg")
    assert e.value.code == "frame_not_found"


def test_reads_from_path(tmp_path):
    p = tmp_path / "f.jpg"
    p.write_bytes(_jpeg(400, 300))
    img = prepare_image(p)
    assert img.name == "f.jpg"
    assert (img.width, img.height) == (400, 300)


def test_more_than_four_frames_is_rejected():
    frames = [_jpeg(300, 300)] * (LIMITS.max_images + 1)
    with pytest.raises(ImageRejected) as e:
        prepare_frames(frames)
    assert e.value.code == "too_many_images"


def test_no_frames_is_rejected():
    with pytest.raises(ImageRejected) as e:
        prepare_frames([])
    assert e.value.code == "no_frames"


def test_same_input_gives_same_bytes():
    raw = _jpeg(640, 360)
    assert prepare_image(raw).sha256 == prepare_image(raw).sha256
