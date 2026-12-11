"""一下（rep）的量測列：rep table 欄位與 RepRow。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

# ---- rep table（brief §5）----
# 前 18 欄是期中的欄位，名稱與順序不改；之後的欄只往後加（合約 C1 RepRow）。
# rule_checks：規則檔每一條 form_check 一筆判定（D2d 步驟 2，counting/rule_checks.py）。
REP_ROW_FIELDS: tuple[str, ...] = (
    "rep", "exercise", "side", "t_start", "t_end", "counted", "reject_reason",
    "min_elbow", "max_elbow", "shoulder_rise", "trunk_swing_deg", "body_line_deg",
    "min_knee", "keypoint_conf", "view", "view_confidence", "visible_joints", "flags",
    "rule_checks",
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
    rule_checks: list[dict[str, Any]] = field(default_factory=list)
    # 證據值（PM 12/11）：規則條件用到的特徵 → 數字，輸出時攤平成數據列的頂層欄位，
    # 接在 REP_ROW_FIELDS 後面；和前面同名的不放（例：trunk_swing_deg 已經是期中欄位）。
    evidence: dict[str, float | None] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        evidence = d.pop("evidence")
        assert tuple(d) == REP_ROW_FIELDS
        for k, v in evidence.items():
            d.setdefault(k, v)
        return d
