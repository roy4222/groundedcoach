"""config.Settings 的欄位在 ROY-635 之後凍結；新設定寫在各套件的 settings.py。"""

from __future__ import annotations

import dataclasses

from groundedcoach.config import Settings

FROZEN_FIELDS = (
    "data_dir", "video_dir", "model_dir", "pose_model", "pose_onnx", "runs_dir",
    "exercises_dir", "ort_intra_threads", "llm_model", "llm_base_url",
    "price_in_per_m", "price_out_per_m", "lang",
)  # fmt: skip


def test_settings_fields_are_frozen():
    names = tuple(f.name for f in dataclasses.fields(Settings))
    assert names == FROZEN_FIELDS, "Settings 欄位已凍結：新設定放各套件的 settings.py"
