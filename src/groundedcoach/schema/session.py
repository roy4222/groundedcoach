"""一次分析的 session JSON 欄位（不得含影像或 base64）。"""

from __future__ import annotations

# ---- session JSON（brief §5；不得含影像或 base64）----
SESSION_FIELDS: tuple[str, ...] = (
    "session_id", "source", "exercise", "model", "rules_version", "counter_mode", "summary",
    "reps", "unobservable", "perf",
)  # counter_mode 是本規格新增（brief §5 沒有）：F5 評估要知道這份 session 用哪種計次  # fmt: skip
SESSION_SOURCE_FIELDS = ("type", "path_or_url", "license")
SESSION_MODEL_FIELDS = ("pose", "onnx", "threads")
SESSION_SUMMARY_FIELDS = (
    "reps_counted",
    "reps_rejected",
    "duration_sec",
    "dominant_view",
    "mean_keypoint_conf",
)
SESSION_PERF_FIELDS = ("e2e_fps", "pose_ms_p50", "pose_ms_p95")
