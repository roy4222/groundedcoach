"""一下（rep）的量測列：rep table 欄位與 RepRow。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# ---- rep table（brief §5）----
# 前 18 欄是期中的欄位，名稱與順序不改；之後的欄只往後加（合約 C1 RepRow）。
# metrics：指標名 → 數字或 None，由 counting/rep_metrics 的指標檔決定有哪些鍵（D13）。
REP_ROW_FIELDS: tuple[str, ...] = (
    "rep", "exercise", "side", "t_start", "t_end", "counted", "reject_reason",
    "min_elbow", "max_elbow", "shoulder_rise", "trunk_swing_deg", "body_line_deg",
    "min_knee", "keypoint_conf", "view", "view_confidence", "visible_joints", "flags",
    "metrics",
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
    metrics: dict[str, float | None] = field(default_factory=dict)
    # 只在記憶體：metrics 裡是 None 的那些鍵為什麼是 None（原因代碼）。不輸出到 session／CSV；
    # SetMetricsObserver 把它彙總進 session 的 metrics_meta[].null_reason。
    metric_reasons: dict[str, str] = field(default_factory=dict, repr=False, compare=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        del d["metric_reasons"]
        assert tuple(d) == REP_ROW_FIELDS
        return d
