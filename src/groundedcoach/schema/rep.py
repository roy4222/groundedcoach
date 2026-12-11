"""一下（rep）的量測列：rep table 欄位與 RepRow。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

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
