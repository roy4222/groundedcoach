"""逐幀序列（ROY-662 D2a4 步驟 2）：每一幀的 17 點與角度、每一下的四個階段、手腕軌跡。

SeriesObserver 掛在分析核心（D2a2 的 OBSERVER_REGISTRY 預先登記），finish() 寫
`<runs_dir>/sessions/<session_id>.series.json`，回 {"series_ref": "sessions/<id>.series.json"}
（相對 runs_dir）。檔案格式照合約 C1 的 Series（contracts/src/series.ts）。

單位只有角度（度）、秒、畫面相對座標（0 到 1），以及計次值不是角度的動作（例：側平舉的手肘
高度）用的軀幹長倍數（合約 Unit 的 torso_len）；沒有尺度校正，不出長度。

每一下的階段（名字照動作的意思，不照角度大小）：
- 第一段是出力還是下放：看計次方向（rules.counter.direction，先變小或先變大）和外掛的
  CONCENTRIC（出力時計次角度變小或變大）。彎舉先出力 ⇒ ascent、top、descent、bottom；
  深蹲先下放 ⇒ descent、bottom、ascent、top。
- 起訖用狀態機的這一下（＝session 那一列的 t_start、t_end）。
- 極值：這一下計次值最極端的那一幀（t_peak）。極值附近（差距在這一下幅度的 10% 以內、
  且和極值連在一起的幀）是第二段（停在頂或底）。
- 回程越過狀態機的 exit 門檻那一幀起是第四段（回到起始姿勢）；沒越過就是零長度，落在 t_end。
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from groundedcoach.config import load_settings
from groundedcoach.counting.session import assert_no_image
from groundedcoach.errors import GCError
from groundedcoach.exercises import ExercisePlugin, load_plugin
from groundedcoach.schema import KEYPOINT_NAMES, KP

SERIES_DIR = "sessions"  # 和 session 檔同一個資料夾（runs_dir 底下）
SERIES_SUFFIX = ".series.json"
NDIGITS = 4  # 數字四捨五入到小數 4 位
PEAK_BAND = 0.10  # 停在極值的範圍：這一下幅度的 10%
PEAK_BAND_MIN_DEG = 1.0  # 幅度很小時至少 1 度
# 極值範圍的下限照計次值的單位：軀幹長倍數的幅度約 0.5，下限若照 1（度）整下都會算成停在極值
PEAK_BAND_MIN = {"deg": PEAK_BAND_MIN_DEG, "torso_len": 0.01, "ratio": 0.01}
# 合約 Unit 裡角度說明可用的單位（contracts/src/common.ts）
ANGLE_META_UNITS = ("deg", "torso_len", "ratio")
TRACK_SOURCE = "wrist"

# 階段名：第一段是出力（ascent）⇒ 彎舉這種；第一段是下放（descent）⇒ 深蹲這種
PHASES_CONCENTRIC_FIRST = ("ascent", "top", "descent", "bottom")
PHASES_ECCENTRIC_FIRST = ("descent", "bottom", "ascent", "top")
_META_KEYS = ("label", "marker", "anchor", "side", "unit")


def series_relpath(session_id: str) -> str:
    """series_ref：相對 runs_dir 的路徑。"""
    return f"{SERIES_DIR}/{session_id}{SERIES_SUFFIX}"


def valid_session_id(session_id: object) -> bool:
    """能不能拿來當檔名：和 counting.session.write_session 同一套（不能空、不能有 / 或 \\、
    不能以 . 開頭），另擋 NUL。寫得出來的就讀得回來（session_id 來自影片檔名，可能有 . 或中文）。"""
    sid = session_id if isinstance(session_id, str) else ""
    return bool(sid) and not (set(sid) & {"/", "\\", "\x00"}) and not sid.startswith(".")


def _check_session_id(session_id: str) -> str:
    if not valid_session_id(session_id):
        raise GCError(f"invalid session_id for a file name: {session_id!r}")
    return session_id


def series_path(runs_dir: Path, session_id: str) -> Path:
    return Path(runs_dir) / SERIES_DIR / f"{_check_session_id(session_id)}{SERIES_SUFFIX}"


def _r(v: Any, nd: int = NDIGITS) -> float | None:
    if v is None:
        return None
    f = float(v)
    return round(f, nd) if np.isfinite(f) else None


# ---- 角度說明 --------------------------------------------------------------------------


def _side_of(key: str) -> str | None:
    if key.endswith("_left"):
        return "left"
    if key.endswith("_right"):
        return "right"
    return None


def feature_unit(key: str) -> str:
    """外掛沒寫單位時，照特徵名判斷：名字有 angle、tilt（或 _deg 結尾）是角度（deg）；
    其他的幾何特徵在引擎裡都除以軀幹長（沒有尺度校正），是 torso_len。
    計次值是別種單位（例：像素、比例）的外掛，要在 ANGLES_META 寫 unit。"""
    return "deg" if "angle" in key or "tilt" in key or key.endswith("_deg") else "torso_len"


def plugin_angles_meta(plugin: ExercisePlugin) -> dict | None:
    """外掛選填的 ANGLES_META（features.py 的模組變數）；沒寫 ⇒ None。

    載入器（groundedcoach.exercises）不認這個名字，從外掛函式所屬的模組讀，不改載入器。
    """
    mod = sys.modules.get(getattr(plugin.frame_features, "__module__", ""))
    meta = getattr(mod, "ANGLES_META", None)
    if meta is None:
        return None
    if not isinstance(meta, dict) or not all(isinstance(v, dict) for v in meta.values()):
        raise GCError(f"exercise plugin {plugin.folder}: ANGLES_META must be a dict of dicts")
    return meta


def angle_meta(plugin: ExercisePlugin) -> list[dict]:
    """angle_meta[]：外掛寫了 ANGLES_META 就照它（順序也照它）。

    沒寫的外掛：計次值左右兩側＋引擎的軀幹傾角（trunk_tilt），label、marker、anchor 填 null。
    unit 沒寫 ⇒ feature_unit(key)。
    """
    meta = plugin_angles_meta(plugin)
    if meta is None:
        feat = plugin.rules.counter["feature"]
        meta = {f"{feat}_left": {}, f"{feat}_right": {}, "trunk_tilt": {}}
    out = []
    for key, m in meta.items():
        unknown = set(m) - set(_META_KEYS)
        if unknown:
            raise GCError(f"exercise plugin {plugin.folder}: ANGLES_META[{key!r}] has {unknown}")
        anchor = m.get("anchor")
        if anchor is not None and anchor not in KP:
            raise GCError(
                f"exercise plugin {plugin.folder}: ANGLES_META[{key!r}] anchor {anchor!r}"
            )
        unit = m.get("unit", feature_unit(key))
        if unit not in ANGLE_META_UNITS:
            raise GCError(
                f"exercise plugin {plugin.folder}: ANGLES_META[{key!r}] unit {unit!r}"
                f" (use one of {ANGLE_META_UNITS})"
            )
        out.append(
            {
                "key": key,
                "label": m.get("label"),
                "unit": unit,
                "marker": m.get("marker"),
                "anchor": anchor,
                "side": m.get("side", _side_of(key)),
            }
        )
    return out


# ---- 每一下的階段 ----------------------------------------------------------------------


def first_move_is_concentric(direction: str, concentric: str) -> bool:
    """第一段是不是出力：先變小（down_then_up）且出力是變小，或先變大且出力是變大。"""
    first_decreasing = direction != "up_then_down"
    return first_decreasing == (concentric == "decreasing")


@dataclass(frozen=True)
class RepPhases:
    phases: list[dict]  # [{name, t_start, t_end}] 四段，照時間順序
    key_times: dict  # {bottom, mid, top}
    t_peak: float | None


def rep_phases(
    times: Sequence[float],
    values: Sequence[float | None],
    t_start: float,
    t_end: float,
    *,
    direction: str,
    concentric: str,
    exit_threshold: float,
    min_band: float = PEAK_BAND_MIN_DEG,
) -> RepPhases:
    """一下的四個階段、關鍵時間、t_peak。times／values 是這一下（含起訖）每一幀的時間與計次值。

    計次值 None 的幀不參與。輸出的時間都夾在 [t_start, t_end] 內，四段首尾相接、不重疊。
    min_band：極值範圍的下限，單位和計次值相同（PEAK_BAND_MIN）。
    """
    names = (
        PHASES_CONCENTRIC_FIRST
        if first_move_is_concentric(direction, concentric)
        else PHASES_ECCENTRIC_FIRST
    )
    rest_name, peak_name = names[3], names[1]  # 起始姿勢、極值姿勢
    sign = -1.0 if direction == "up_then_down" else 1.0  # 和狀態機一樣：先變大的取負號
    pts = [(float(t), sign * float(v)) for t, v in zip(times, values, strict=True) if v is not None]

    def clamp(t: float) -> float:
        return min(max(t, t_start), t_end)

    if not pts:  # 整下都看不到：第一段佔滿，其餘零長度
        phases = [{"name": names[0], "t_start": _r(t_start), "t_end": _r(t_end)}]
        phases += [{"name": n, "t_start": _r(t_end), "t_end": _r(t_end)} for n in names[1:]]
        return RepPhases(phases, {"bottom": None, "mid": None, "top": None}, None)
    ts = [p[0] for p in pts]
    vs = [p[1] for p in pts]
    i_peak = int(np.argmin(vs))  # 先往下的方向裡，極值＝最小
    v_peak = vs[i_peak]
    band = max(PEAK_BAND * (max(vs) - v_peak), min_band)
    i0 = i_peak
    while i0 > 0 and vs[i0 - 1] <= v_peak + band:
        i0 -= 1
    i1 = i_peak
    while i1 < len(vs) - 1 and vs[i1 + 1] <= v_peak + band:
        i1 += 1
    exit_v = sign * float(exit_threshold)
    back = next((ts[k] for k in range(i1 + 1, len(vs)) if vs[k] > exit_v), t_end)

    bounds = [t_start, clamp(ts[i0]), clamp(ts[i1]), clamp(back), t_end]
    for k in range(1, len(bounds)):  # 首尾相接、不倒退
        bounds[k] = max(bounds[k], bounds[k - 1])
    phases = [
        {"name": names[k], "t_start": _r(bounds[k]), "t_end": _r(bounds[k + 1])} for k in range(4)
    ]
    t_peak = clamp(ts[i_peak])
    # mid：第一段裡計次值走到起點與極值中間的那一幀
    half = (vs[0] + v_peak) / 2.0
    t_mid = next((ts[k] for k in range(0, i_peak + 1) if vs[k] <= half), t_peak)
    key_times = {"bottom": None, "mid": _r(clamp(t_mid)), "top": None}
    key_times[rest_name] = _r(t_start)
    key_times[peak_name] = _r(t_peak)
    return RepPhases(phases=phases, key_times=key_times, t_peak=_r(t_peak))


def phase_at(t: float, phases: Sequence[dict]) -> str | None:
    """t 落在哪一段：每段含起點不含終點，最後一段含終點。"""
    for k, p in enumerate(phases):
        last = k == len(phases) - 1
        if p["t_start"] <= t < p["t_end"] or (last and p["t_start"] <= t <= p["t_end"]):
            return p["name"]
    return None


# ---- 觀察者 ----------------------------------------------------------------------------


@dataclass
class _Frame:
    frame_idx: int
    t_sec: float
    kp: list  # 17 × [y, x, score]，夾到 0–1
    in_frame: list | None
    angles: dict
    value: float | None
    side: str


@dataclass
class _Rep:
    row: Any  # RepRow
    t0: float  # 狀態機的起訖（沒四捨五入），拿來挑這一下的幀
    t1: float


class SeriesObserver:
    """D2a2 的觀察者：每幀記下 17 點、角度、計次值；finish 寫序列檔並回 series_ref。

    用 `SeriesObserver(ctx)` 建（ctx 是 analysis.AnalysisContext）。序列檔不放影像。
    """

    def __init__(self, ctx):
        self.session_id = _check_session_id(ctx.session_id)
        self.settings = ctx.settings if ctx.settings is not None else load_settings()
        self.plugin = load_plugin(ctx.exercise, self.settings.exercises_dir)
        self.rules = ctx.rules if ctx.rules is not None else self.plugin.rules
        self.fps = float(ctx.fps) if ctx.fps else None
        self.angle_meta = angle_meta(self.plugin)
        self._angle_keys = [m["key"] for m in self.angle_meta]
        self._conf_min = float(self.rules.counter["conf_min"])
        self._frames: list[_Frame] = []
        self._reps: list[_Rep] = []

    # ---- FrameObserver ----
    def on_frame(self, rgb, out) -> None:
        kp = np.asarray(out.pose.keypoints, dtype=np.float64)[:, :3]
        kp = np.clip(np.nan_to_num(kp, nan=0.0), 0.0, 1.0)  # 合約：0–1；補邊會略超出
        in_frame = out.pose.in_frame
        self._frames.append(
            _Frame(
                frame_idx=int(out.frame_idx),
                t_sec=float(out.t_sec),
                kp=[[round(float(c), NDIGITS) for c in p] for p in kp],
                in_frame=[bool(b) for b in in_frame] if in_frame is not None else None,
                angles={k: _r(out.features.get(k)) for k in self._angle_keys},
                value=_r(out.value),
                side=out.side,
            )
        )

    def on_rep(self, event, row) -> None:
        self._reps.append(_Rep(row=row, t0=float(event.t_start), t1=float(event.t_end)))

    def finish(self) -> dict:
        series = self.build()
        assert_no_image(series)
        path = series_path(self.settings.runs_dir, self.session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(series, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
        return {"series_ref": series_relpath(self.session_id)}

    # ---- 組序列 ----
    def _idx_step(self) -> float:
        """相鄰兩筆差幾個原始幀（跳幀時 > 1）。"""
        idx = [f.frame_idx for f in self._frames]
        step = float(np.median(np.diff(idx))) if len(idx) > 1 else 1.0
        return step if step >= 1 else 1.0

    def _fps(self) -> float:
        """原始影片的 fps：上傳＝ctx.fps；沒給（即時）時用 幀號差／時間差 估。"""
        if self.fps:
            return self.fps
        ts = [f.t_sec for f in self._frames]
        dt = float(np.median(np.diff(ts))) if len(ts) > 1 else 0.0
        return self._idx_step() / dt if dt > 0 else 30.0

    def _sample_fps(self, fps: float) -> float:
        return fps / self._idx_step()

    def _rep_entry(self, rep: _Rep) -> dict:
        row = rep.row
        frames = [f for f in self._frames if rep.t0 - 1e-9 <= f.t_sec <= rep.t1 + 1e-9]
        c = self.rules.counter
        ph = rep_phases(
            [f.t_sec for f in frames],
            [f.value for f in frames],
            float(row.t_start),
            float(row.t_end),
            direction=c.get("direction", "down_then_up"),
            concentric=self.plugin.concentric,
            exit_threshold=float(c["exit_threshold"]),
            min_band=PEAK_BAND_MIN.get(self._counter_unit(), PEAK_BAND_MIN_DEG),
        )
        return {
            "rep": int(row.rep),
            "side": row.side,
            "counted": bool(row.counted),
            "t_start": row.t_start,
            "t_end": row.t_end,
            "phases": ph.phases,
            "key_times": ph.key_times,
            "t_peak": ph.t_peak,
        }

    def _counter_unit(self) -> str:
        """計次值的單位：angle_meta 裡有計次特徵就照它，沒有照名字判斷。"""
        feat = self.rules.counter["feature"]
        for m in self.angle_meta:
            if m["key"] in (feat, f"{feat}_left", f"{feat}_right"):
                return m["unit"]
        return feature_unit(feat)

    def _frame_phases(self, reps: list[dict]) -> list[str | None]:
        out: list[str | None] = []
        for f in self._frames:
            phase = None
            for rep, entry in zip(self._reps, reps, strict=True):
                if rep.t0 - 1e-9 <= f.t_sec <= rep.t1 + 1e-9:
                    t = min(max(f.t_sec, entry["t_start"]), entry["t_end"])
                    phase = phase_at(t, entry["phases"])  # 後面的下蓋前面的（起訖同一幀時）
            out.append(phase)
        return out

    def _track(self, reps: list[dict]) -> dict:
        def unavailable(reason: str) -> dict:
            return {
                "available": False,
                "source": TRACK_SOURCE,
                "points": [],
                "rep_times": [],
                "unavailable_reason": reason,
            }

        if TRACK_SOURCE not in self.plugin.joints:
            return unavailable("wrist_not_used_by_exercise")
        side = self._track_side()
        i = KP[f"{side}_wrist"]
        points = []
        last_t = -1.0
        for f in self._frames:
            y, x, score = f.kp[i]
            t = _r(f.t_sec)
            if score >= self._conf_min and t > last_t:
                points.append({"t_sec": t, "x": x, "y": y})
                last_t = t
        if not points:
            return unavailable("wrist_not_visible")
        rep_times = []
        for entry in reps:
            dur = {p["name"]: p["t_end"] - p["t_start"] for p in entry["phases"]}
            rep_times.append(
                {
                    "rep": entry["rep"],
                    "ascent_sec": _r(dur["ascent"]) if "ascent" in dur else None,
                    "descent_sec": _r(dur["descent"]) if "descent" in dur else None,
                }
            )
        return {
            "available": True,
            "source": TRACK_SOURCE,
            "points": points,
            "rep_times": rep_times,
            "unavailable_reason": None,
        }

    def _track_side(self) -> str:
        """跟哪一隻手腕：計入的那幾下最常用的一側；沒有就看每幀計次用的一側；再沒有取平均信心高的。"""
        for sides in (
            [r.row.side for r in self._reps if r.row.counted],
            [f.side for f in self._frames if f.value is not None],
        ):
            common = [
                s for s, _ in Counter(s for s in sides if s in ("left", "right")).most_common()
            ]
            if common:
                return common[0]
        score = {
            s: float(np.mean([f.kp[KP[f"{s}_wrist"]][2] for f in self._frames] or [0.0]))
            for s in ("left", "right")
        }
        return max(score, key=lambda s: score[s])

    def build(self) -> dict:
        fps = self._fps()
        reps = [self._rep_entry(r) for r in self._reps]
        phases = self._frame_phases(reps)
        last_t = self._frames[-1].t_sec if self._frames else 0.0
        duration = max([last_t + (1.0 / fps if self._frames else 0.0)] + [r["t_end"] for r in reps])
        frames = [
            {
                "t_sec": _r(f.t_sec),
                "kp": f.kp,
                "angles": f.angles,
                "frame_idx": f.frame_idx,
                "in_frame": f.in_frame,
                "counter_value": f.value,
                "phase": ph,
            }
            for f, ph in zip(self._frames, phases, strict=True)
        ]
        return {
            "session_id": self.session_id,
            "fps": _r(fps),
            "sample_fps": _r(self._sample_fps(fps)),
            "duration_sec": _r(duration),
            "keypoint_names": list(KEYPOINT_NAMES),
            "frames": frames,
            "angle_meta": self.angle_meta,
            "reps": reps,
            "track": self._track(reps),
        }
