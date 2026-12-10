"""AC-02 ORT 設定、AC-03 真模型（slow）、AC-04 letterbox。"""

from __future__ import annotations

import numpy as np
import onnxruntime as ort
import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.vision.pose import (
    MoveNetORT,
    assert_ort_options,
    letterbox,
    make_session_options,
    unletterbox,
)

# ---- AC-02 ----


def test_session_options_follow_brief(tmp_path):
    so = make_session_options(Settings(data_dir=tmp_path, ort_intra_threads=4))
    assert so.intra_op_num_threads == 4
    assert so.inter_op_num_threads == 1
    assert so.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert_ort_options(so, Settings(data_dir=tmp_path, ort_intra_threads=4))


def test_session_options_rejects_spinning_on():
    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    so.inter_op_num_threads = 1
    so.add_session_config_entry("session.intra_op.allow_spinning", "1")
    with pytest.raises(GCError, match="allow_spinning"):
        assert_ort_options(so)


def test_session_options_rejects_inter_threads():
    so = ort.SessionOptions()
    so.inter_op_num_threads = 2
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    with pytest.raises(GCError, match="inter_op"):
        assert_ort_options(so)


def test_movenet_missing_onnx_is_one_line_error(tmp_path):
    p = tmp_path / "nope.onnx"
    with pytest.raises(GCError, match=str(p)):
        MoveNetORT(p, Settings(data_dir=tmp_path))


# ---- AC-03（slow）----


@pytest.mark.slow
def test_real_model_lightning(pose_onnx, settings):
    m = MoveNetORT(pose_onnx, settings)
    print(m.input_spec)
    assert m.input_spec == {
        "name": "serving_default_input_0",
        "shape": [1, 192, 192, 3],
        "layout": "NHWC",
        "dtype": "float32",
    }
    img = np.random.default_rng(0).integers(0, 256, (192, 192, 3), dtype=np.uint8)
    kp = m.infer(img)
    assert kp.shape == (17, 3)
    assert np.all((kp >= 0) & (kp <= 1))
    assert m.last_run_ms > 0


@pytest.mark.slow
def test_real_model_thunder_nchw(settings, tmp_path):
    p = Settings(data_dir=tmp_path, model_dir=settings.resolved_model_dir, pose_model="thunder")
    onnx = p.resolved_pose_onnx
    if not onnx.exists():
        pytest.skip(f"thunder onnx not found: {onnx}")
    m = MoveNetORT(onnx, settings)
    assert m.input_spec["layout"] == "NCHW"
    assert m.input_spec["shape"] == [1, 3, 256, 256]
    assert m.input_size == 256
    kp = m.infer(np.full((256, 256, 3), 128, dtype=np.uint8))
    assert kp.shape == (17, 3)
    assert np.all((kp >= 0) & (kp <= 1))


# ---- AC-04 ----


@pytest.mark.parametrize(
    ("w", "h", "block", "pad"),
    [(1280, 720, (192, 108), ("y", 42)), (720, 1280, (108, 192), ("x", 42))],
)
def test_letterbox_keeps_aspect(w, h, block, pad):
    rgb = np.full((h, w, 3), 255, dtype=np.uint8)
    sq, info = letterbox(rgb, 192)
    assert sq.shape == (192, 192, 3)
    assert (info.new_w, info.new_h) == block
    lit = sq[..., 0] > 0
    rows = np.where(lit.any(axis=1))[0]
    cols = np.where(lit.any(axis=0))[0]
    assert (cols.size, rows.size) == block
    axis, n = pad
    if axis == "y":
        assert rows[0] == n and 192 - 1 - rows[-1] == n
    else:
        assert cols[0] == n and 192 - 1 - cols[-1] == n


@pytest.mark.parametrize(("w", "h"), [(1280, 720), (720, 1280), (640, 640)])
def test_unletterbox_roundtrip(w, h):
    _, info = letterbox(np.zeros((h, w, 3), dtype=np.uint8), 192)
    rng = np.random.default_rng(1)
    orig = np.column_stack([rng.random(17), rng.random(17), rng.random(17)])
    # 原圖相對 → 正方形相對（letterbox 的正向換算）
    sq = orig.copy()
    sq[:, 0] = (orig[:, 0] * h * info.sy + info.pad_y) / 192
    sq[:, 1] = (orig[:, 1] * w * info.sx + info.pad_x) / 192
    back = unletterbox(sq, info)
    assert np.max(np.abs(back - orig)) < 1e-6
    assert np.array_equal(back[:, 2], orig[:, 2])


def test_letterbox_pixel_maps_back():
    """在原圖畫一個點，letterbox 後找到它，unletterbox 回到原位（誤差 < 1 原圖像素級）。"""
    h, w = 720, 1280
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    rgb[300:310, 900:910] = 255
    sq, info = letterbox(rgb, 192)
    ys, xs = np.nonzero(sq[..., 0] > 100)
    kp = np.zeros((17, 3))
    kp[0] = [(ys.mean() + 0.5) / 192, (xs.mean() + 0.5) / 192, 1.0]
    back = unletterbox(kp, info)
    assert abs(back[0, 0] * h - 305) < 4
    assert abs(back[0, 1] * w - 905) < 4
