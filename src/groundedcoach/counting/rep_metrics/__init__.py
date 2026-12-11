"""每下指標註冊表（D13）：加一個指標＝在這個資料夾加一個 .py 檔，不改別的檔。

指標檔（檔名不以 _ 開頭）有兩種寫法。

一個檔一個指標：

    NAME = "lr_diff_deg"       # 小寫英數與底線；每下＋每組的全部指標裡不能重複
    UNIT = "deg"               # 只能用 METRIC_UNITS（＝合約 contracts/src/common.ts 的 Unit）
    DESCRIPTION = "..."        # 英文（只收 ASCII），寫清楚怎麼量
    def compute(window, side, rules, plugin, view): ...

一個檔多個指標：`METRICS = [Metric(name=..., unit=..., description=..., compute=...), ...]`。

compute 回數字；看不到或不適用時回 `(None, 原因代碼)`。原因代碼只能用 NULL_REASONS
（合約 MetricMeta.null_reason 的列舉；要新代碼先開合約變更）。
回別的東西（字串、NaN、無限大、沒帶原因的 None）或丟例外 ⇒ 這個值存 None、原因記 compute_error，
這一下照常產生（不讓整下失敗）。
`Metric(relative_to="rom_deg")` 是「和這組第一下比」的百分比：不寫 compute，由 SetMetricsObserver
在每一下進來時，用這組第一個計入（counted）而且有值的那一下當分母填值；單位固定 pct_of_first_rep。
`Metric(other_side_of="rom_deg")` 是左右差：compute 先在這一下的視窗裡比兩側；另一側在這個視窗裡
沒做完一下（交替式）時回 `(None, "too_few_reps")`，由 SetMetricsObserver 改拿這一下的 rom_deg
和另一側最近一下（正面、計入）的 rom_deg 相減取絕對值；單位要和 rom_deg 一樣。

compute 的參數：window＝這一下每幀的 (t_sec, feats)（RepEvent.window）；side＝這一下用哪一側
（left／right／both）；rules＝ExerciseRules；plugin＝exercises.load_plugin 回的 ExercisePlugin（讀 concentric）；
view＝這一下的視角（front／side／34／unknown）。

這裡只量不判：門檻與規則不放在指標檔。
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import logging
import math
import numbers
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError

log = logging.getLogger(__name__)

# 合約 C1 步驟 1 contracts/src/common.ts 的 Unit；沒有長度單位（公尺、公分不量，12/10 決定 23）
METRIC_UNITS: tuple[str, ...] = (
    "deg",
    "sec",
    "deg_per_sec",
    "pct",
    "pct_of_first_rep",
    "torso_len",
    "count",
    "ratio",
)
# 合約 C1 MetricMeta.null_reason 的列舉；指標回了列舉以外的代碼一律當 compute_error。
VIEW_NOT_FRONT = "view_not_front"
LOW_CONFIDENCE = "low_confidence"
TOO_FEW_REPS = "too_few_reps"
COMPUTE_ERROR = "compute_error"
NULL_REASONS: tuple[str, ...] = (VIEW_NOT_FRONT, LOW_CONFIDENCE, TOO_FEW_REPS, COMPUTE_ERROR)

ROUND_DIGITS = 3
MIN_POINTS = 3  # 一段序列至少幾個看得到的點才算
MAX_DESCRIPTION = 500
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_HERE = Path(__file__).parent

# 掃描哪些資料夾；測試可以換成暫存資料夾（registry() 每次呼叫都讀這個值）
METRIC_DIRS: list[Path] = [_HERE]


@dataclass(frozen=True)
class Metric:
    name: str
    unit: str
    description: str
    compute: Callable[..., Any] | None = None
    relative_to: str | None = None  # 只給每下指標：和這組第一下的哪個指標比
    other_side_of: str | None = None  # 只給每下指標：交替式時和另一側最近一下的哪個指標比
    origin: str = ""  # 從哪個檔載入（報錯用），載入時填

    def meta(self, null_reason: str | None) -> dict[str, Any]:
        """session 的 metrics_meta 一筆（合約 C1 MetricMeta；label 是英文，就是 NAME，中文由前端照 key 對）。"""
        return {
            "key": self.name,
            "label": self.name,
            "unit": self.unit,
            "description": self.description,
            "null_reason": null_reason,
        }


# ---- 載入 ----


def _where(path: Path) -> str:
    return f"{path.parent.name}/{path.name}"


def _import(path: Path, package: str, package_dir: Path):
    try:
        if path.parent.resolve() == package_dir.resolve():
            return importlib.import_module(f"{package}.{path.stem}")
        mod_name = f"_gc_metric_{abs(hash(str(path.resolve())))}_{path.stem}"
        spec = importlib.util.spec_from_file_location(mod_name, path)
        if spec is None or spec.loader is None:
            raise ImportError("no loader")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = (
            mod  # dataclass 等要從 sys.modules 找得到自己的模組（同 exercises._exec）
        )
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(mod_name, None)
            raise
        return mod
    except Exception as e:  # 指標檔本身壞掉：啟動就報，指出檔名
        raise GCError(f"metric file {_where(path)}: import failed: {type(e).__name__}: {e}") from e


def _validate(m: Metric, where: str, kind: str) -> None:
    tag = f"metric file {where}"
    if not isinstance(m.name, str) or not _NAME_RE.match(m.name):
        raise GCError(f"{tag}: NAME {m.name!r} must be lowercase letters, digits and _")
    tag = f"{tag} ({m.name})"
    if m.unit not in METRIC_UNITS:
        raise GCError(f"{tag}: UNIT {m.unit!r} is not in the contract Unit list {METRIC_UNITS}")
    d = m.description
    if not isinstance(d, str) or not d.strip() or not d.isascii() or len(d) > MAX_DESCRIPTION:
        raise GCError(f"{tag}: DESCRIPTION must be non-empty English (ASCII), <= {MAX_DESCRIPTION}")
    if (m.relative_to or m.other_side_of) and kind != "rep":
        raise GCError(f"{tag}: relative_to and other_side_of are only for per-rep metrics")
    if m.relative_to is not None and m.other_side_of is not None:
        raise GCError(f"{tag}: use relative_to or other_side_of, not both")
    if m.relative_to is not None:
        if m.unit != "pct_of_first_rep" or m.compute is not None:
            raise GCError(f"{tag}: relative_to needs UNIT 'pct_of_first_rep' and no compute")
    elif not callable(m.compute):
        raise GCError(f"{tag}: compute must be a function")


def _metrics_in(mod, where: str, kind: str) -> list[Metric]:
    if hasattr(mod, "METRICS"):
        items = mod.METRICS
        if not isinstance(items, list | tuple) or not items:
            raise GCError(f"metric file {where}: METRICS must be a non-empty list of Metric")
        if not all(isinstance(m, Metric) for m in items):
            raise GCError(f"metric file {where}: METRICS must be a non-empty list of Metric")
        found = list(items)
    else:
        missing = [a for a in ("NAME", "UNIT", "DESCRIPTION", "compute") if not hasattr(mod, a)]
        if missing:
            raise GCError(f"metric file {where}: missing {', '.join(missing)}")
        found = [
            Metric(
                name=mod.NAME,
                unit=mod.UNIT,
                description=mod.DESCRIPTION,
                compute=mod.compute,
            )
        ]
    out = []
    for m in found:
        _validate(m, where, kind)
        out.append(dataclasses.replace(m, origin=where))
    return out


def load_metrics(
    dirs: Sequence[Path], *, kind: str, package: str, package_dir: Path
) -> tuple[Metric, ...]:
    """掃描 dirs 底下的 *.py（不含 _ 開頭），照檔名排序載入。有問題 ⇒ GCError，指出檔名。"""
    seen: dict[str, str] = {}
    out: list[Metric] = []
    for d in dirs:
        d = Path(d)
        if not d.is_dir():
            raise GCError(f"metric folder not found: {d}")
        for path in sorted(d.glob("*.py")):
            if path.name.startswith("_"):
                continue
            where = _where(path)
            for m in _metrics_in(_import(path, package, package_dir), where, kind):
                if m.name in seen:
                    raise GCError(f"duplicate metric NAME {m.name!r}: {seen[m.name]} and {where}")
                seen[m.name] = where
                out.append(m)
    by_name = {m.name: m for m in out}
    for m in out:
        for attr in ("relative_to", "other_side_of"):
            ref = getattr(m, attr)
            base = by_name.get(ref) if ref else None
            if ref and (base is None or base.relative_to or base.other_side_of):
                raise GCError(
                    f"metric file {m.origin} ({m.name}): {attr} {ref!r} "
                    "must name a per-rep metric that has its own compute"
                )
            if ref and attr == "other_side_of" and base is not None and base.unit != m.unit:
                raise GCError(
                    f"metric file {m.origin} ({m.name}): UNIT {m.unit!r} must equal the unit "
                    f"of {ref!r} ({base.unit!r})"
                )
    return tuple(out)


@lru_cache(maxsize=32)
def _registry(dirs: tuple[str, ...]) -> tuple[Metric, ...]:
    return load_metrics([Path(d) for d in dirs], kind="rep", package=__name__, package_dir=_HERE)


def registry() -> tuple[Metric, ...]:
    """目前 METRIC_DIRS 的每下指標（同一組資料夾只載入一次）。"""
    return _registry(tuple(str(Path(d)) for d in METRIC_DIRS))


# ---- 計算 ----


def clean_value(raw: Any) -> tuple[float | None, str | None]:
    """指標的回傳值 → (值, 原因)。數字四捨五入到 ROUND_DIGITS 位；不合格式 ⇒ (None, compute_error)。"""
    if isinstance(raw, tuple) and len(raw) == 2 and raw[0] is None:
        reason = raw[1]
        if reason in NULL_REASONS:
            return None, reason
        return None, COMPUTE_ERROR
    if isinstance(raw, bool) or not isinstance(raw, numbers.Real):
        return None, COMPUTE_ERROR
    v = float(raw)
    if not math.isfinite(v):
        return None, COMPUTE_ERROR
    return round(v, ROUND_DIGITS), None


def run_metric(m: Metric, args: tuple, context: str) -> tuple[float | None, str | None]:
    """跑一個指標；例外與不合格式的回傳都變成 (None, compute_error)，並記一行 warning。"""
    assert m.compute is not None
    try:
        raw = m.compute(*args)
    except Exception as e:  # 指標出錯不讓整下（或整組）失敗
        log.warning(
            "metric %s (%s) raised on %s: %s: %s", m.name, m.origin, context, type(e).__name__, e
        )
        return None, COMPUTE_ERROR
    val, reason = clean_value(raw)
    if reason == COMPUTE_ERROR:
        log.warning("metric %s (%s) returned %.80r on %s", m.name, m.origin, raw, context)
    return val, reason


def compute_rep_metrics(
    window: list[tuple[float, dict]],
    side: str,
    rules,
    plugin,
    view: str,
    *,
    metrics: Sequence[Metric] | None = None,
) -> tuple[dict[str, float | None], dict[str, str]]:
    """一下的全部指標 → (metrics, 每個 None 的原因)。relative_to 指標先填 None，等 SetMetricsObserver。"""
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for m in registry() if metrics is None else metrics:
        if m.relative_to is not None:
            values[m.name] = None
            continue
        val, reason = run_metric(m, (window, side, rules, plugin, view), "a rep")
        values[m.name] = val
        if reason is not None:
            reasons[m.name] = reason
    return values, reasons


# ---- 給指標檔用的小工具 ----


def counter_key(rules, side: str) -> str:
    """計次角度在每幀特徵裡的鍵（例：elbow_angle_left）。"""
    return f"{rules.counter['feature']}_{side}"


def visible_series(
    window: list[tuple[float, dict]], key: str, rules
) -> list[tuple[float, float]] | None:
    """window 裡 key 看得到的 (t, 值)。看不到的幀比例超過規則檔 max_invisible_ratio，
    或看得到的點少於 MIN_POINTS ⇒ None（呼叫端回 low_confidence）。
    每幀特徵在關節信心低於 conf_min 時已經是 None（counting/features.py）。"""
    if not window:
        return None
    pts = [(float(t), float(f[key])) for t, f in window if f.get(key) is not None]
    hidden = 1.0 - len(pts) / len(window)
    if len(pts) < MIN_POINTS or hidden > float(rules.counter.get("max_invisible_ratio", 0.3)):
        return None
    return pts


def split_at_turn(pts: list[tuple[float, float]], rules, plugin):
    """以計次角度的極值點把一下切成兩段，回 (收縮段, 離心段)；兩段都含極值點。

    極值點：direction 是 down_then_up 取最小值、up_then_down 取最大值；連續幾幀同值時取那一段的
    中間時間（停在頂點的時間兩段各半）。哪一段是收縮段看外掛的 concentric（features.py 的 CONCENTRIC：decreasing／increasing）。
    極值點在頭或尾 ⇒ None。
    後段只算到角度回到前段起點的那個值為止（兩幀之間內插時間）：計次視窗從角度剛離開上門檻
    開始，結尾卻多收了計次確認用的幾幀；不切掉的話，對稱的動作會量成後段比較長。
    """
    direction = rules.counter.get("direction", "down_then_up")
    if direction not in ("down_then_up", "up_then_down"):
        raise ValueError(f"unknown counter direction {direction!r}")
    concentric = getattr(plugin, "concentric", None)
    if concentric not in ("decreasing", "increasing"):
        raise ValueError(f"plugin concentric must be decreasing or increasing, got {concentric!r}")
    down_up = direction == "down_then_up"
    vals = [v for _, v in pts]
    ext = min(vals) if down_up else max(vals)
    lo = hi = vals.index(ext)
    while hi + 1 < len(vals) and vals[hi + 1] == ext:
        hi += 1
    if lo == 0 or hi == len(pts) - 1:
        return None
    turn = ((pts[lo][0] + pts[hi][0]) / 2, ext)
    first = [p for p in pts[: hi + 1] if p[0] < turn[0]] + [turn]
    second = [turn] + [p for p in pts[lo:] if p[0] > turn[0]]
    second = _until_level(second, pts[0][1], rising=down_up)
    first_dir = "decreasing" if down_up else "increasing"
    return (first, second) if concentric == first_dir else (second, first)


def _until_level(seg: list[tuple[float, float]], level: float, *, rising: bool):
    """seg 從極值點開始；截到第一次回到 level 的時間（內插），沒回到就整段。"""
    for j in range(1, len(seg)):
        (ta, va), (tb, vb) = seg[j - 1], seg[j]
        if (vb >= level) if rising else (vb <= level):
            t = tb if vb == va else ta + (tb - ta) * (level - va) / (vb - va)
            return seg[:j] + [(t, level)]
    return seg


def turn_range(pts: list[tuple[float, float]], rules, plugin) -> float | None:
    """split_at_turn 那兩段的最大減最小：和節奏量同一段，不含計次確認多收的幾幀。切不出兩段 ⇒ None。

    取整個視窗的最大減最小的話，上端會是最後幾幀轉到哪裡，放得越快幅度越大（審查 r1 必修 1）。"""
    phases = split_at_turn(pts, rules, plugin)
    if phases is None:
        return None
    vals = [v for seg in phases for _, v in seg]
    return max(vals) - min(vals)


def passes_enter(pts: list[tuple[float, float]], rules) -> bool:
    """這一側在視窗裡有沒有做到一下的深度：角度越過 enter 門檻（down_then_up 低於、up_then_down 高於）。"""
    enter = float(rules.counter["enter_threshold"])
    vals = [v for _, v in pts]
    if rules.counter.get("direction", "down_then_up") == "up_then_down":
        return max(vals) > enter
    return min(vals) < enter
