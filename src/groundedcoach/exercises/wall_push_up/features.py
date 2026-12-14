"""扶牆挺身外掛（介面見 `groundedcoach.exercises`；規則與出處見 docs/standards/wall_push_up.md）。

站著對牆推，側拍、牆在畫面一側。計次看肘角（肩-肘-腕）：手臂撐直約 160–175 度，胸口靠近牆時
約 80–100 度，先變小再變大（down_then_up）。推離牆時肘角變大，所以 CONCENTRIC 是 "increasing"。
`side_policy` 用 `deepest`（同深蹲）：兩手信心差不多時取彎得深的那隻；遠側那隻被身體擋、
信心低很多時只看近側。

身體直線照抄 squat/features.py 的 `body_line_{側}`＝angle(肩, 髖, 踝)：一直線是 180 度，
髖往牆塌或往後翹都會變小。只量肩-髖-踝三點，看不到脊椎彎不彎（列在 `unobservable`）。

`max_elbow` 只是這一下的幀裡最大的肘角（rep row 的期中欄位）。一下在肘角回到計次的放開門檻
以上第 3 幀就結束，之後撐直的那段不在這一下的幀裡，所以它量不到「推回去有沒有伸直」。
"""

from __future__ import annotations

from typing import Any

from groundedcoach.counting.features import SIDES
from groundedcoach.counting.rep_table import max_of, min_of, vals
from groundedcoach.counting.rules import ExerciseRules

JOINTS = ("shoulder", "elbow", "wrist", "hip", "ankle")
COUNTER_JOINTS = ("shoulder", "elbow", "wrist")
CONCENTRIC = "increasing"  # 推離牆時肘角變大
# 計次界線（D2d）用預設做法：扶牆挺身肩膀主要是前後移動，上下移動不到半個上臂長


def frame_features(kp, px, h) -> dict[str, float | None]:
    f: dict[str, float | None] = {}
    for s in SIDES:
        f[f"elbow_angle_{s}"] = h.angle(f"{s}_shoulder", f"{s}_elbow", f"{s}_wrist")
    for s in SIDES:
        f[f"body_line_{s}"] = h.angle(f"{s}_shoulder", f"{s}_hip", f"{s}_ankle")
    return f


def rep_features(window, side: str, rules: ExerciseRules) -> dict[str, Any]:
    w, s = window, side
    elbow = vals(w, f"elbow_angle_{s}")
    body_line = min_of(vals(w, f"body_line_{s}"))
    return {
        "min_elbow": min_of(elbow),  # rep row 的期中欄位
        "max_elbow": max_of(elbow),
        "min_body_line": body_line,
        "body_line_deg": body_line,  # 期中欄位：這一下身體直線的最小值
    }
