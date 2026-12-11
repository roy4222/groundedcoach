"""逐幀分析核心（ROY-684）：上傳與即時用同一份，結果和整支批次一樣。

一幀的流程：姿勢後端 process → frame_features → counter_feature → RepCounter.update →
（這一幀剛完成一下時）視角判定 → 每下把關 RepGate → build_rep_row → 觀察者。
計次、特徵、rep row 都呼叫期中的同一份函式，這裡只負責把它們一幀一幀串起來。

即時模式直接用 push：核心不假設影片有結尾，每完成一下當幀就拿得到那一下的 RepRow。
上傳模式由 pipeline.analyze_video 逐幀讀影片後一樣呼叫 push，最後 finish 組 session。
"""

from __future__ import annotations

import importlib
import importlib.util
import secrets
import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

import numpy as np

from groundedcoach.config import Settings, load_settings
from groundedcoach.counting.calibration import rules_for_backend
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_metrics import fill_from_history
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.session import build_session, check_extra
from groundedcoach.counting.state_machine import RepCounter, RepEvent
from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose, RepRow
from groundedcoach.vision.backends import PoseBackend
from groundedcoach.vision.view import (
    DEFAULT_VIEW_THRESHOLDS,
    ViewThresholds,
    classify_view,
    shoulder_torso_ratio,
)


@dataclass
class AnalysisResult:
    """一組的分析結果。路徑在寫檔之後才有（FrameProcessor.finish 不寫檔）。"""

    session: dict
    rows: list[RepRow]
    json_path: Path | None = None
    csv_path: Path | None = None
    poses_csv: Path | None = None


@dataclass(frozen=True)
class FrameOutput:
    """push 一幀的結果。features 是唯讀檢視（計次視窗也用同一份，不可改）。"""

    frame_idx: int
    t_sec: float
    pose: FramePose
    features: Mapping[str, Any]  # 每幀特徵（frame_features）
    value: float | None  # 計次值（counter_feature）；看不到 ⇒ None
    side: str  # 計次用哪一側
    state: str  # 這一幀處理完後的計次狀態（TOP／ATTEMPT／BOTTOM／PAUSED）
    view_ratio: float | None  # 肩寬／軀幹長（視角判定用）
    rep: RepRow | None = None  # 這一幀剛完成的那一下；沒有 ⇒ None
    event: RepEvent | None = None  # 同上，把關之後的 RepEvent


@runtime_checkable
class FrameObserver(Protocol):
    """掛在核心上的觀察者（關鍵幀 D2a3、序列 D2a4、每組指標 D13、取景 D2d）。

    每幀：先 on_frame（這一幀若剛完成一下，out.rep 已經有值），再 on_rep。
    finish 回要加進 session 的鍵（只能用 schema.SESSION_EXTRA_FIELDS 列的鍵；不得含影像）。
    """

    def on_frame(self, rgb: np.ndarray, out: FrameOutput) -> None: ...

    def on_rep(self, event: RepEvent, row: RepRow) -> None: ...

    def finish(self) -> dict: ...


@dataclass(frozen=True)
class RepContext:
    """RepGate.review 拿到的上下文：這一下剛完成的那一幀、視角、之前完成的每一下。"""

    exercise: str
    rules: ExerciseRules
    frame: FrameOutput  # 完成這一下的那一幀（rep、event 還是 None）
    view: str  # 這一下的視角（和 rep row 的 view 相同）
    view_confidence: float | None
    rows: tuple[RepRow, ...]  # 之前完成的每一下（含被退的）


@runtime_checkable
class RepGate(Protocol):
    """每下把關（D2d 的計次界線等）：在組數據列之前呼叫，可以退件、不能救回。

    回 (counted, reject_reason)。退件（counted=False）一定要給 reject_reason；
    已經被狀態機或前一個把關退掉的下，再回 True 也維持退件、原因不變。
    把關物件如果也實作 FrameObserver，會自動當觀察者（只掛一次）。

    選填 `finalize(rows) -> {rep 編號: reject_reason}`：finish 一開始呼叫（在觀察者 finish 之前），
    回頭補判當時還沒有基準的下（D2d 計次界線：上傳模式）。只能退件；已退的下不變。
    """

    def review(self, event: RepEvent, ctx: RepContext) -> tuple[bool, str | None]: ...


# ---- 預先登記：模組存在才載入，之後的票只新增檔（"模組:可呼叫物"，呼叫時傳 AnalysisContext）----
OBSERVER_REGISTRY: tuple[str, ...] = (
    "groundedcoach.vision.keyframes:KeyframeObserver",  # D2a3 關鍵幀
    "groundedcoach.analysis.series:SeriesObserver",  # D2a4 逐幀序列
    "groundedcoach.counting.set_metrics:SetMetricsObserver",  # D13 每組指標
    "groundedcoach.vision.framing:FramingObserver",  # D2d 取景檢查
)
GATE_REGISTRY: tuple[str, ...] = ("groundedcoach.counting.set_bounds:SetBoundary",)  # D2d 計次界線


@dataclass(frozen=True)
class AnalysisContext:
    """建觀察者與把關時傳的上下文（登記的類別用 `Cls(ctx)` 建，回 None ⇒ 這一組不掛）。"""

    session_id: str
    exercise: str
    rules: ExerciseRules | None
    counter_mode: str
    fps: float | None = None  # 上傳＝影片 fps；即時＝收流 fps
    settings: Settings | None = None  # 要寫檔的觀察者用 settings.runs_dir
    source: Mapping | None = None  # session.source
    pose_conf_min: float | None = None  # 姿勢後端的 conf_min（D2d 取景：後端沒給 in_frame 時用）


def _module_exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:  # 上層套件也不存在
        return False


def load_registered(registry: Iterable[str], ctx: AnalysisContext) -> list:
    """照順序建登記的觀察者／把關；模組不存在就跳過。模組在但名稱不對 ⇒ GCError。"""
    out = []
    for ref in registry:
        mod_name, _, attr = ref.partition(":")
        if not _module_exists(mod_name):
            continue
        factory = getattr(importlib.import_module(mod_name), attr, None)
        if not callable(factory):
            raise GCError(f"registered plugin {ref}: {mod_name} has no callable {attr}")
        obj = factory(ctx)
        if obj is not None:
            out.append(obj)
    return out


@dataclass
class FrameStats:
    """跨幀累計：組 session 的 summary 與 perf 要用。不放影像。"""

    ratios: dict[float, float | None] = field(default_factory=dict)  # t_sec → 肩寬／軀幹長
    confs: list[float] = field(default_factory=list)  # 每幀 conf_mean
    pose_ms: list[float] = field(default_factory=list)  # 每幀 FramePose.pose_ms（推論耗時）
    pose_ms_total: float = 0.0  # 後端 process 的牆鐘時間總和（毫秒）
    count_ms_total: float = 0.0  # 特徵＋計次＋把關＋組 rep row 的牆鐘時間總和（毫秒）
    n_frames: int = 0
    elapsed_sec: float = 0.0  # 建立 FrameProcessor 到最後一幀處理完


def _r(v: float | None, nd: int = 3) -> float | None:
    return round(float(v), nd) if v is not None else None


def _classify(
    ratios: Sequence[float | None], thresholds: ViewThresholds | None
) -> tuple[str, float]:
    return classify_view(ratios, thresholds or DEFAULT_VIEW_THRESHOLDS)


def live_session_id(prefix: str = "live") -> str:
    """沒有影片檔名時用：`<prefix>-<UTC yyyymmddTHHMMSS>-<4 hex>`。"""
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{prefix}-{ts}-{secrets.token_hex(2)}"


def assemble_session(
    *,
    session_id: str,
    source: Mapping,
    exercise: str,
    model: Mapping,
    rules: ExerciseRules,
    counter_mode: str,
    rows: list[RepRow],
    stats: FrameStats,
    duration_sec: float,
    view_thresholds: ViewThresholds | None = None,
    extra: Mapping | None = None,
) -> dict:
    """rep rows ＋ 跨幀累計 → session（期中 pipeline.py:148-179 抽出來）。"""
    if rows:
        dominant = Counter(r.view for r in rows).most_common(1)[0][0]
    else:
        dominant = _classify(list(stats.ratios.values()), view_thresholds)[0]
    pose_ms = stats.pose_ms
    elapsed = stats.elapsed_sec
    return build_session(
        session_id=session_id,
        source=source,
        exercise=exercise,
        model=model,
        rules=rules,
        counter_mode=counter_mode,
        rows=rows,
        poses_meta={
            "duration_sec": round(duration_sec, 3),
            "dominant_view": dominant,
            "mean_keypoint_conf": _r(float(np.mean(stats.confs))) if stats.confs else None,
        },
        perf={
            "e2e_fps": round(stats.n_frames / elapsed, 2) if elapsed > 0 else 0.0,
            "pose_ms_p50": _r(float(np.percentile(pose_ms, 50))) if pose_ms else 0.0,
            "pose_ms_p95": _r(float(np.percentile(pose_ms, 95))) if pose_ms else 0.0,
            "pose_ms_total": _r(stats.pose_ms_total),
            "count_ms_total": _r(stats.count_ms_total),
        },
        extra=extra,
    )


class FrameProcessor:
    """一組訓練一個 FrameProcessor：push 一幀一幀餵，finish 組 session。

    backend：姿勢後端（vision.backends.PoseBackend，ROY-674）。用到 process、meta、
    conf_min、view_thresholds；後端沒給（None）才退回規則檔的 conf_min 與預設門檻。
    backend 由呼叫端建立與 close。exercises_dir：動作外掛的資料夾（沒給 ⇒ GC_EXERCISES_DIR），
    呼叫端手上有 Settings.exercises_dir 就傳進來，外掛才會和規則檔來自同一個資料夾。
    """

    def __init__(
        self,
        exercise: str,
        rules: ExerciseRules,
        backend: PoseBackend,
        counter_mode: str = "hysteresis",
        observers: Sequence = (),
        rep_gates: Sequence = (),
        *,
        session_id: str | None = None,
        exercises_dir: Path | None = None,
    ):
        self.exercise = exercise
        self.exercises_dir = exercises_dir  # 動作外掛的資料夾；要和規則檔同一個（D2c）
        # 換成這個姿勢後端的門檻（calibration.json 的 by_backend；ROY-714）。上傳、即時都走這裡
        rules = rules_for_backend(
            rules,
            backend.meta().get("pose"),
            exercises_dir if exercises_dir is not None else load_settings().exercises_dir,
        )
        self.rules = rules
        self.backend = backend
        self.counter_mode = counter_mode
        self.session_id = session_id
        self._counter = RepCounter(rules, counter_mode)
        conf_min = getattr(backend, "conf_min", None)
        self._conf_min = float(conf_min if conf_min is not None else rules.counter["conf_min"])
        self._view_th = getattr(backend, "view_thresholds", None)
        self._model_meta = dict(backend.meta())
        self._gates = list(rep_gates or ())
        self._observers = list(observers or ())
        for g in self._gates:
            if isinstance(g, FrameObserver) and not any(g is o for o in self._observers):
                self._observers.append(g)
        self._rows: list[RepRow] = []
        self._pre_history: list[tuple[dict, dict]] = []  # 每一下回填 history 指標前的 metrics、原因
        self._stats = FrameStats()
        self._t0 = time.perf_counter()
        self._finished = False

    @property
    def rows(self) -> list[RepRow]:
        """到目前為止完成的每一下（含被退的）。"""
        return list(self._rows)

    def push(self, rgb: np.ndarray, frame_idx: int, t_sec: float) -> FrameOutput:
        if self._finished:
            raise GCError("FrameProcessor already finished; use a new one for the next set")
        st = self._stats
        t_a = time.perf_counter()
        pose = self.backend.process(rgb, frame_idx, t_sec)
        t_b = time.perf_counter()
        feats = frame_features(
            pose, self.exercise, self._conf_min, exercises_dir=self.exercises_dir
        )
        ratio = shoulder_torso_ratio(pose.keypoints, pose.frame_w, pose.frame_h, self._conf_min)
        st.ratios[t_sec] = ratio
        value, side = counter_feature(feats, self.rules)
        ev = self._counter.update(t_sec, value, side, feats)
        out = FrameOutput(
            frame_idx=frame_idx,
            t_sec=t_sec,
            pose=pose,
            features=MappingProxyType(feats),
            value=value,
            side=side,
            state=self._counter.state,
            view_ratio=ratio,
        )
        row = None
        if ev is not None:
            ev, row = self._close_rep(ev, out)
            out = replace(out, rep=row, event=ev)
        t_c = time.perf_counter()
        st.pose_ms.append(pose.pose_ms)
        st.confs.append(feats["conf_mean"])
        st.pose_ms_total += (t_b - t_a) * 1000.0
        st.count_ms_total += (t_c - t_b) * 1000.0
        st.n_frames += 1
        for o in self._observers:
            o.on_frame(rgb, out)
        if row is not None:
            for o in self._observers:
                o.on_rep(ev, row)
        st.elapsed_sec = time.perf_counter() - self._t0
        return out

    def _close_rep(self, ev: RepEvent, frame: FrameOutput) -> tuple[RepEvent, RepRow]:
        """視角（視窗內每幀比值的中位數，和期中相同）→ 每下把關 → rep row。"""
        view, view_conf = _classify(
            [self._stats.ratios.get(t) for t, _ in ev.window], self._view_th
        )
        view_conf = _r(view_conf)
        if self._gates:
            ctx = RepContext(self.exercise, self.rules, frame, view, view_conf, tuple(self._rows))
            for gate in self._gates:
                counted, reason = gate.review(ev, ctx)
                if counted or not ev.counted:
                    continue
                if not reason:
                    raise GCError(
                        f"rep gate {type(gate).__name__} rejected rep {ev.rep_index} "
                        "without a reject_reason"
                    )
                ev = replace(ev, counted=False, reject_reason=str(reason))
        row = build_rep_row(
            ev, self.rules, self.exercise, view, view_conf, exercises_dir=self.exercises_dir
        )
        # 回填前的原值留一份：finalize 回頭補判改了 counted 時要還原、照順序重算（D2d）
        self._pre_history.append((dict(row.metrics), dict(row.metric_reasons)))
        fill_from_history(row, self._rows)  # D13：和第一下比、交替式左右差要看前面幾下
        self._rows.append(row)
        return ev, row

    def _finalize_gates(self) -> None:
        """把關的選填 finalize：回頭補判。改的是同一個 RepRow 物件，觀察者手上的也一起變。

        有任何一下被改判時，照順序重算每一下的 history 指標（D13 的「和第一下比」、交替式左右差），
        分母才會是補判後第一個還算數的下。
        """
        by_rep = {r.rep: r for r in self._rows}
        changed = False
        for gate in self._gates:
            fin = getattr(gate, "finalize", None)
            if not callable(fin):
                continue
            for rep, reason in dict(fin(tuple(self._rows))).items():
                row = by_rep.get(rep)
                if row is None:
                    raise GCError(f"rep gate {type(gate).__name__} finalized unknown rep {rep}")
                if not reason:
                    raise GCError(
                        f"rep gate {type(gate).__name__} rejected rep {rep} without a reject_reason"
                    )
                if not row.counted:
                    continue
                row.counted = False
                row.reject_reason = str(reason)
                row.flags = [row.reject_reason, *(f for f in row.flags if f != row.reject_reason)]
                changed = True
        if changed:
            self._refill_history()

    def _refill_history(self) -> None:
        """每一下的 metrics 還原成回填前的原值，再照順序 fill_from_history（和逐幀時同一個函式）。"""
        for i, (row, (metrics, reasons)) in enumerate(
            zip(self._rows, self._pre_history, strict=True)
        ):
            row.metrics.clear()
            row.metrics.update(metrics)
            row.metric_reasons.clear()
            row.metric_reasons.update(reasons)
            fill_from_history(row, self._rows[:i])

    def finish(
        self,
        source: Mapping,
        duration_sec: float,
        *,
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> AnalysisResult:
        """組 session（不寫檔）。之後不能再 push。

        新鍵只有 user_id（有給才放）與各觀察者 finish 回的鍵。這還不是完整的 Session：
        C1 合約必填的其他鍵（schema_version、created_at、media 等）由存檔那一站補齊後再驗合約。
        """
        if self._finished:
            raise GCError("FrameProcessor already finished")
        self._finished = True
        self._finalize_gates()
        extra: dict = {}
        if user_id is not None:
            extra["user_id"] = user_id
        for o in self._observers:
            name = type(o).__name__
            got = check_extra(o.finish(), where=f"observer {name}")
            dup = sorted(set(got) & set(extra))
            if dup:
                raise GCError(f"observer {name}: session key already set: {', '.join(dup)}")
            extra.update(got)
        session = assemble_session(
            session_id=session_id or self.session_id or live_session_id(),
            source=source,
            exercise=self.exercise,
            model=self._model_meta,
            rules=self.rules,
            counter_mode=self.counter_mode,
            rows=self._rows,
            stats=self._stats,
            duration_sec=duration_sec,
            view_thresholds=self._view_th,
            extra=extra,
        )
        return AnalysisResult(session, list(self._rows))
