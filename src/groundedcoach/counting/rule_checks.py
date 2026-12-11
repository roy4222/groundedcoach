"""規則逐條判定（D2d 步驟 2）：每一下、規則檔每一條 form_check 各一筆 RuleCheck。

一條規則的判法，照順序：
1. 這一下的視角不在 `required_view` ⇒ unobservable（view_not_supported）。
2. `required_joints` 任一個關節在這一下「落在畫面內」的比例低於 `GC_INFRAME_MIN_RATIO`
   ⇒ unobservable（joint_out_of_frame）。比例來自每幀的 `inframe_<側>_<關節>`
   （`FramePose.in_frame`）；後端分不出在不在畫面內（MoveNet、假後端）時不把關，和期中相同。
   不拿可信度代替：12/10 實測髖點可信度 0.72–0.89，卻只有 35–57% 的幀落在畫面內。
3. 主要條件成立 ⇒ flagged（triggered_by="primary"）；不成立再依序看 `or` 條件，
   第一個成立的 ⇒ flagged（triggered_by="or:<feature>"）。判法和期中
   `rep_table.check_triggered` 相同（時間序列的特徵要連續成立 `min_duration_sec`，且不看 or）。
4. 都不成立：主要特徵算不出來（None，關節可信度不夠）⇒ unobservable（low_confidence）；
   否則 ok。

flagged 的那筆，feature／op／threshold／value 記「觸發的那個條件」；其他狀態記主要條件。
unobservable 的 value 一律 None（看不到就不給數字）。時間序列的特徵記「持續夠久的極值」，
所以 ok 的那筆數字不會越過門檻；非有限值（例：深蹲比值除以 0 得到的 inf）記 None。
"""

from __future__ import annotations

import math
import numbers
import operator
import os
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from groundedcoach.errors import GCError
from groundedcoach.schema import KEYPOINT_NAMES

STATUSES = ("flagged", "ok", "unobservable")
REASONS = ("view_not_supported", "joint_out_of_frame", "low_confidence")

ENV_INFRAME_MIN_RATIO = "GC_INFRAME_MIN_RATIO"
DEFAULT_INFRAME_MIN_RATIO = 0.8  # proposed，未校正（票面提案值）

# 有左右兩側的關鍵點（shoulder、elbow、…）；每幀的 inframe_<側>_<關節> 用它
PAIRED_JOINTS: tuple[str, ...] = tuple(
    n.removeprefix("left_") for n in KEYPOINT_NAMES if n.startswith("left_")
)
SIDES = ("left", "right")

OPS: dict[str, Callable[[float, float], bool]] = {
    ">": operator.gt,
    "<": operator.lt,
    ">=": operator.ge,
    "<=": operator.le,
}


@dataclass(frozen=True)
class RuleCheck:
    """一條規則在一下裡的判定（合約 C1 RepRow.rule_checks[] 的一筆）。"""

    rule_id: str
    status: str  # flagged｜ok｜unobservable
    reason: str | None  # unobservable 才有：view_not_supported｜joint_out_of_frame｜low_confidence
    feature: str
    op: str
    threshold: float  # 門檻（規則檔的 value）
    value: float | None  # 這一下量到的值
    triggered_by: str | None  # flagged 才有：primary｜or:<feature>

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def inframe_min_ratio() -> float:
    """GC_INFRAME_MIN_RATIO（0–1）；沒設 ⇒ 0.8。設成 0 ⇒ 等於不把關。"""
    raw = os.environ.get(ENV_INFRAME_MIN_RATIO)
    if not raw:
        return DEFAULT_INFRAME_MIN_RATIO
    try:
        v = float(raw)
    except ValueError:
        v = math.nan
    if not 0.0 <= v <= 1.0:
        raise GCError(f"{ENV_INFRAME_MIN_RATIO} must be a number between 0 and 1, got {raw!r}")
    return v


def _real(v: Any) -> float | None:
    """實數（含 numpy 的數字型別與 ±inf）⇒ float；None、NaN、bool、其他型別 ⇒ None。"""
    if isinstance(v, bool) or not isinstance(v, numbers.Real):
        return None
    x = float(v)
    return None if math.isnan(x) else x


def _finite(x: float | None) -> float | None:
    """記到 rule_checks 與頂層的數字只放有限值（JSON 沒有 Infinity）。"""
    return x if x is not None and math.isfinite(x) else None


def _r(v: float | None, nd: int = 3) -> float | None:
    return round(v, nd) if v is not None else None


def _cond(value, op: str, th: float) -> bool:
    return value is not None and OPS[op](value, th)


def _series_triggered(val: list, cond: Mapping) -> bool:
    """時間序列：連續成立超過 min_duration_sec（期中 check_triggered 的判法，原樣）。"""
    need = float(cond.get("min_duration_sec", 0.0))
    run_start = prev_t = None
    for t, v in val:
        if _cond(_real(v), cond["op"], cond["value"]):
            if run_start is None:
                run_start = prev_t if prev_t is not None else t
            if t - run_start > need:
                return True
        else:
            run_start = None
        prev_t = t
    return False


def _sustained(val: list, op: str, need: float) -> float | None:
    """時間序列「持續超過 need 秒」的極值：每段連續（沒有 None）且夠長的區間取區間內最不極端的值，
    再取各段中最極端的。和 _series_triggered 一致：這個值 op 門檻 ⇔ 觸發（起點的算法同期中）。
    沒有夠長的區間 ⇒ None。
    """
    pts = [(float(t), _real(v)) for t, v in val]
    high = op in (">", ">=")
    best: float | None = None
    for i, (t_i, v_i) in enumerate(pts):
        if v_i is None:
            continue
        start = pts[i - 1][0] if i > 0 else t_i
        worst = v_i
        for t_j, v_j in pts[i:]:
            if v_j is None:
                break
            worst = min(worst, v_j) if high else max(worst, v_j)
            if t_j - start > need and (best is None or (worst > best if high else worst < best)):
                best = worst
    return best


def _shown_value(val: Any, cond: Mapping) -> float | None:
    """記在 rule_checks 與頂層的數字：純量原樣；時間序列記持續夠久的極值（_sustained），
    所以 ok 的那筆不會出現越過門檻的數字。非有限值 ⇒ None。
    """
    if isinstance(val, list):
        need = float(cond.get("min_duration_sec", 0.0))
        return _finite(_sustained(val, str(cond["op"]), need))
    return _finite(_real(val))


def _trigger(check: Mapping, feats: Mapping) -> tuple[Mapping, str] | None:
    """第一個成立的條件與 triggered_by；都不成立 ⇒ None。判法同期中 check_triggered：
    主要條件是時間序列時要連續成立 min_duration_sec，而且不看 or。
    """
    primary = feats.get(check["feature"])
    if isinstance(primary, list):
        return (check, "primary") if _series_triggered(primary, check) else None
    if _cond(_real(primary), check["op"], check["value"]):
        return check, "primary"
    for alt in check.get("or", []):
        if _cond(_real(feats.get(alt["feature"])), alt["op"], alt["value"]):
            return alt, f"or:{alt['feature']}"
    return None


def triggered(check: Mapping, feats: Mapping) -> bool:
    """只看條件、不看視角與入鏡的觸發判斷（期中 rep_table.check_triggered 改呼叫這個）。"""
    return _trigger(check, feats) is not None


def _check(cond: Mapping, rule_id: str, status: str, value, reason=None, trig=None) -> RuleCheck:
    return RuleCheck(
        rule_id=rule_id,
        status=status,
        reason=reason,
        feature=str(cond["feature"]),
        op=str(cond["op"]),
        threshold=float(cond["value"]),
        value=_r(value),
        triggered_by=trig,
    )


def evaluate(
    check: Mapping,
    feats: Mapping,
    view: str,
    inframe_ratio: Mapping[str, float | None] | None,
    *,
    min_ratio: float | None = None,
) -> RuleCheck:
    """一條 form_check 在一下裡的判定。

    feats：這一下的彙總特徵（rep_table.rep_features）。inframe_ratio：關節名（不分側，例 "hip"）
    → 這一下落在畫面內的比例；None 或缺鍵 ⇒ 分不出來，不把關。min_ratio 沒給 ⇒ GC_INFRAME_MIN_RATIO。
    """
    rid = str(check["id"])
    if view not in check.get("required_view", []):
        return _check(check, rid, "unobservable", None, "view_not_supported")
    th = inframe_min_ratio() if min_ratio is None else float(min_ratio)
    ratios = inframe_ratio or {}
    for j in check.get("required_joints", []):
        r = ratios.get(j)
        if r is not None and r < th:
            return _check(check, rid, "unobservable", None, "joint_out_of_frame")
    hit = _trigger(check, feats)
    if hit is not None:
        cond, trig = hit
        return _check(
            cond, rid, "flagged", _shown_value(feats.get(cond["feature"]), cond), trig=trig
        )
    shown = _shown_value(feats.get(check["feature"]), check)
    if shown is None:
        return _check(check, rid, "unobservable", None, "low_confidence")
    return _check(check, rid, "ok", shown)


def rep_inframe_ratios(
    window: Sequence[tuple[float, Mapping]], side: str, joints: Iterable[str]
) -> dict[str, float | None]:
    """這一下每個關節落在畫面內的比例（每幀 inframe_<側>_<關節> 的平均）。

    side 是 left／right ⇒ 只看那一側；both ⇒ 兩側取較低的。整下都分不出來 ⇒ None。
    """
    sides = (side,) if side in SIDES else SIDES
    out: dict[str, float | None] = {}
    for j in joints:
        per_side: list[float] = []
        for s in sides:
            xs = [float(x) for _, f in window if (x := f.get(f"inframe_{s}_{j}")) is not None]
            if xs:
                per_side.append(sum(xs) / len(xs))
        out[j] = min(per_side) if per_side else None
    return out


def evaluate_all(
    form_checks: Sequence[Mapping],
    feats: Mapping,
    view: str,
    window: Sequence[tuple[float, Mapping]],
    side: str,
    *,
    min_ratio: float | None = None,
) -> list[RuleCheck]:
    """規則檔每一條各一筆，順序同 form_checks（看不到的也留一筆並寫原因，不拿掉）。"""
    joints = sorted({j for c in form_checks for j in c.get("required_joints", [])})
    ratios = rep_inframe_ratios(window, side, joints)
    th = inframe_min_ratio() if min_ratio is None else float(min_ratio)
    return [evaluate(c, feats, view, ratios, min_ratio=th) for c in form_checks]


def evidence_values(
    form_checks: Sequence[Mapping], checks: Sequence[RuleCheck], feats: Mapping
) -> dict[str, float | None]:
    """數據列頂層要放的證據值（PM 12/11）：看得到的規則，每個條件（主要＋or）用到的特徵 → 數字。

    值和 rule_checks 判定時用的一樣（同樣取三位小數；時間序列取同一個極端值）。
    unobservable 的規則不放（看不到就不給數字）。同名特徵只放一次。
    """
    out: dict[str, float | None] = {}
    by_id = {str(c["id"]): c for c in form_checks}
    for rc in checks:
        if rc.status == "unobservable":
            continue
        check = by_id[rc.rule_id]
        for cond in (check, *check.get("or", [])):
            name = str(cond["feature"])
            if name not in out:
                out[name] = _r(_shown_value(feats.get(name), cond))
    return out
