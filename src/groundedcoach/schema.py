"""共用資料結構（brief §5）。欄位名稱不分語言；不適用填 None，不省略 key。

這個檔只放型別與欄位清單，沒有演算法。所有票都 import 這裡，不得各自另定義。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import numpy as np

# ---- MoveNet 17 點（COCO 順序，form_standards §0.1） ----
KEYPOINT_NAMES: tuple[str, ...] = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
)  # fmt: skip
KP = {name: i for i, name in enumerate(KEYPOINT_NAMES)}

View = Literal["front", "side", "34", "unknown"]
Side = Literal["left", "right", "both"]
CounterMode = Literal["hysteresis", "single_threshold"]
Verdict = Literal["supported", "contradicted", "unsupported", "unobservable"]


@dataclass
class FramePose:
    """一幀的姿勢。keypoints 形狀 (17, 3) = (y, x, score)，y／x 為 0–1 的影像相對座標。"""

    frame_idx: int
    t_sec: float
    keypoints: np.ndarray  # shape (17, 3), float32, columns y, x, score；y／x 是「原始幀」相對座標
    frame_w: int = 0  # 原始幀寬（像素）；算距離時 x*frame_w、y*frame_h
    frame_h: int = 0
    crop_box: tuple[float, float, float, float] | None = None  # (y0, x0, y1, x1) 相對座標
    pose_ms: float = 0.0  # 這一幀 ORT 推論耗時
    # 以下兩欄由 ROY-674（姿勢後端介面）新增；MoveNet 與 fake 都給 None。
    # extra_keypoints：17 點以外的點，名稱 → (y, x, score)，座標規則同 keypoints。
    extra_keypoints: dict[str, tuple[float, float, float]] | None = None
    # in_frame：shape (17,) bool，這個點有沒有落在畫面內；後端分不出來 ⇒ None。
    # 可信度高不代表點在畫面內（12/10 MediaPipe 實測），所以另外給這欄，不拿 score 當閘門。
    in_frame: np.ndarray | None = None


# ---- rep table（brief §5）----
REP_ROW_FIELDS: tuple[str, ...] = (
    "rep", "exercise", "side", "t_start", "t_end", "counted", "reject_reason",
    "min_elbow", "max_elbow", "shoulder_rise", "trunk_swing_deg", "body_line_deg",
    "min_knee", "keypoint_conf", "view", "view_confidence", "visible_joints", "flags",
)  # fmt: skip


@dataclass
class RepRow:
    rep: int
    exercise: str
    side: str
    t_start: float
    t_end: float
    counted: bool
    reject_reason: str | None
    min_elbow: float | None
    max_elbow: float | None
    shoulder_rise: float | None
    trunk_swing_deg: float | None
    body_line_deg: float | None
    min_knee: float | None
    keypoint_conf: float | None
    view: str
    view_confidence: float | None
    visible_joints: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        assert tuple(d) == REP_ROW_FIELDS
        return d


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


# ---- LLM 呼叫紀錄（每次呼叫一列，T3）----
LLM_CALL_FIELDS: tuple[str, ...] = (
    "call_id", "ts", "model", "mode", "lang", "session_id", "prompt_ref",
    "prompt_tokens", "completion_tokens", "cost_usd", "cost_usd_reported", "latency_ms",
    "n_images", "text",
)  # fmt: skip


# ---- System 2 coach 輸出（brief §5）----
ClaimType = Literal["form", "count", "tempo", "safety", "encouragement"]
COACH_OUTPUT_FIELDS = ("summary", "claims", "cannot_judge", "next_set_tip", "lang")
CLAIM_FIELDS = ("id", "text", "type", "evidence", "rule_id", "joint", "required_view")
EVIDENCE_FIELDS = ("rep", "field", "value")


# ---- Verification Log v1.0（brief §4）----
VLOG_FIELDS: tuple[str, ...] = (
    "log_id", "date", "system_version", "mode", "test_case", "input_source", "exercise", "view",
    "prompt_ref", "llm_output_verbatim", "claim", "ground_truth", "verdict", "error_type",
    "severity", "root_cause", "planned_fix", "status_after_fix", "evidence_file",
)  # fmt: skip
ERROR_TYPES = ("hallucination", "logic_error", "prompt_injection", "context_loss", "counting_error")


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
