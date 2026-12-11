"""每組指標註冊表與 SetMetricsObserver（D13）。

每組指標檔放這個資料夾（檔名不以 _ 開頭），寫法同每下指標（見 counting/rep_metrics），
只差 compute 的參數：`compute(rows, rules)`。rows＝這一組每一下的 rep row（dict，含 metrics），
照下的順序；rules＝ExerciseRules（觀察者沒拿到時是 None）。回數字，或 `(None, 原因代碼)`。

SetMetricsObserver 照 D2a2 的觀察者介面：on_frame(rgb, out)、on_rep(event, row)、finish() -> dict。
finish 回要加進 session 頂層的兩個鍵：set_metrics（名稱 → 數字或 None）、
metrics_meta（陣列，每個每下與每組指標一筆：key、label、unit、description、null_reason）。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from groundedcoach.counting import rep_metrics
from groundedcoach.counting.rep_metrics import (
    COMPUTE_ERROR,
    ROUND_DIGITS,
    TOO_FEW_REPS,
    Metric,
    load_metrics,
    run_metric,
)
from groundedcoach.errors import GCError
from groundedcoach.schema import RepRow

_HERE = Path(__file__).parent
SET_METRIC_DIRS: list[Path] = [_HERE]
SESSION_KEYS: tuple[str, ...] = ("set_metrics", "metrics_meta")


@lru_cache(maxsize=32)
def _registry(dirs: tuple[str, ...]) -> tuple[Metric, ...]:
    return load_metrics([Path(d) for d in dirs], kind="set", package=__name__, package_dir=_HERE)


def registry() -> tuple[Metric, ...]:
    """目前 SET_METRIC_DIRS 的每組指標。"""
    return _registry(tuple(str(Path(d)) for d in SET_METRIC_DIRS))


def compute_set_metrics(
    rows: list[dict], rules, *, metrics: Sequence[Metric] | None = None
) -> tuple[dict[str, float | None], dict[str, str]]:
    """一組的全部每組指標 → (set_metrics, 每個 None 的原因)。"""
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for m in registry() if metrics is None else metrics:
        val, reason = run_metric(m, (rows, rules), "the set")
        values[m.name] = val
        if reason is not None:
            reasons[m.name] = reason
    return values, reasons


def _null_reason(rows: list[RepRow], key: str) -> str | None:
    """這個每下指標在各下是 None 的原因彙總成一個：有 compute_error 就是它，否則取最多的。"""
    reasons = [
        r.metric_reasons[key]
        for r in rows
        if r.metrics.get(key) is None and key in r.metric_reasons
    ]
    if not reasons:
        return None
    if COMPUTE_ERROR in reasons:
        return COMPUTE_ERROR
    return Counter(reasons).most_common(1)[0][0]


class SetMetricsObserver:
    """一組（一次分析）一個；不能跨組重用。"""

    def __init__(
        self,
        rules=None,
        *,
        rep_metrics_list: Sequence[Metric] | None = None,
        set_metrics_list: Sequence[Metric] | None = None,
    ):
        # 建構時就載入兩份註冊表：指標檔有問題在分析一開始就報錯
        self.rules = rules
        self.rep_metrics = tuple(
            rep_metrics.registry() if rep_metrics_list is None else rep_metrics_list
        )
        self.set_metrics = tuple(registry() if set_metrics_list is None else set_metrics_list)
        rep_origin = {m.name: m.origin for m in self.rep_metrics}
        for m in self.set_metrics:
            if m.name in rep_origin:
                raise GCError(
                    f"duplicate metric NAME {m.name!r}: {rep_origin[m.name]} and {m.origin}"
                )
        self._rows: list[RepRow] = []
        self._first: dict[str, float] = {}  # relative_to 的指標名 → 這組第一個計入的那一下的值

    def on_frame(self, rgb, out) -> None:
        return None

    def on_rep(self, event, row: RepRow) -> None:
        """填 relative_to 指標（和第一下比的百分比），再收下這一列。直接改 row.metrics。"""
        for m in self.rep_metrics:
            if m.relative_to is None:
                continue
            val, reason = self._relative(m.relative_to, row)
            row.metrics[m.name] = val
            if reason is None:
                row.metric_reasons.pop(m.name, None)
            else:
                row.metric_reasons[m.name] = reason
        self._rows.append(row)

    def _relative(self, base_key: str, row: RepRow) -> tuple[float | None, str | None]:
        base = row.metrics.get(base_key)
        if base is None:
            return None, row.metric_reasons.get(base_key, COMPUTE_ERROR)
        first = self._first.get(base_key)
        if first is None:
            if not row.counted or base <= 0:
                return None, TOO_FEW_REPS  # 還沒有計入的第一下可以當分母
            first = self._first[base_key] = base
        return round(base / first * 100.0, ROUND_DIGITS), None

    def finish(self) -> dict[str, Any]:
        rows = [r.to_dict() for r in self._rows]
        values, set_reasons = compute_set_metrics(rows, self.rules, metrics=self.set_metrics)
        meta = [m.meta(_null_reason(self._rows, m.name)) for m in self.rep_metrics]
        meta += [m.meta(set_reasons.get(m.name)) for m in self.set_metrics]
        out = {"set_metrics": values, "metrics_meta": meta}
        assert tuple(out) == SESSION_KEYS
        return out
