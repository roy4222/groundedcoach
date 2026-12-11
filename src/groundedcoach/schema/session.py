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

# ---- 期末新增（ROY-684）：只增不改 ----
# 頂層新鍵只能接在期中 10 鍵後面，順序照這份清單；不在清單內 ⇒ build_session 丟 GCError。
# 一次列完之後各票要用的鍵；鍵名與形狀以 C1 合約（ROY-618，contracts/src/session.ts）為準。
SESSION_EXTRA_FIELDS: tuple[str, ...] = (
    "schema_version", "user_id", "created_at", "keyframes", "set_metrics", "metrics_meta",
    "framing", "set_bounds", "series_ref", "media",
)  # fmt: skip
# perf 新欄（網頁「骨架」「計次」兩步的耗時，毫秒）：有給才輸出，期中 3 欄不變
SESSION_PERF_EXTRA_FIELDS = ("pose_ms_total", "count_ms_total")
# media 的兩欄（C1 合約必填）：分析核心不輸出，存檔那一站補齊（沒有影片網址就兩欄 None）
SESSION_MEDIA_FIELDS = ("video_url", "expires_at")
