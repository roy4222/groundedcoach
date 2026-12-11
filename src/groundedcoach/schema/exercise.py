"""動作規則檔欄位與計次模式。"""

from __future__ import annotations

from typing import Literal

CounterMode = Literal["hysteresis", "single_threshold"]


# ---- 動作規則檔 exercises/<name>/rules.json（brief §5）----
EXERCISE_FILE_FIELDS = ("exercise", "rules_version", "counter", "form_checks", "unobservable")
COUNTER_FIELDS = (
    "mode",
    "feature",
    "enter_threshold",
    "exit_threshold",
    "direction",
    "min_frames_in_state",
    "min_rep_sec",
    "max_rep_sec",
    "conf_min",
    "max_invisible_ratio",
    "side_policy",
    "single_threshold",
    "pause_sec",
)
FORM_CHECK_FIELDS = (
    "id",
    "feature",
    "op",
    "value",
    "message",
    "required_joints",
    "required_view",
    "source",
    "value_status",
)
VALUE_STATUS = ("source", "proposed", "calibrated")
