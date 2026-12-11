"""影片 → session JSON／rep table CSV（spec §6.5）。

上傳模式：iter_frames（跳幀只 grab）→ analysis.FrameProcessor.push 一幀一幀餵 → finish 組
session → write_session／rows_to_csv。每一幀怎麼算（後端 → 特徵 → 計次 → 每下的 rep row）
在 FrameProcessor，即時模式用同一份（ROY-684）。
"""

from __future__ import annotations

import csv
import secrets
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from groundedcoach.analysis import frame_processor as _fp
from groundedcoach.analysis.frame_processor import (
    AnalysisContext,
    AnalysisResult,
    FrameOutput,
    FrameProcessor,
)
from groundedcoach.config import Settings
from groundedcoach.counting.rep_table import rows_to_csv
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.session import write_session
from groundedcoach.errors import GCError
from groundedcoach.schema import CounterMode, FramePose
from groundedcoach.vision.fake_pose import FakeSinePose
from groundedcoach.vision.pose import MoveNetORT, PoseModel
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import TORSO, PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.video import iter_frames, probe

POSES_CSV_FIELDS = (
    "frame_idx", "t_sec", "torso_x", "torso_y", "torso_conf",
    "crop_y0", "crop_x0", "crop_y1", "crop_x1", "feature_value", "state",
)  # fmt: skip
POSE_NAMES = {"lightning": "movenet_lightning", "thunder": "movenet_thunder", "fake": "fake_sine"}

__all__ = [
    "AnalysisResult",
    "POSES_CSV_FIELDS",
    "analyze_video",
    "make_pose_model",
    "new_session_id",
]


def new_session_id(video: Path) -> str:
    """ "<stem 前 40 字>-<UTC yyyymmddTHHMMSS>-<4 hex>"；兩個程序同一秒也不撞檔。"""
    stem = Path(video).stem[:40].lstrip(".") or "video"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{stem}-{ts}-{secrets.token_hex(2)}"


def make_pose_model(settings: Settings, fps: float = 30.0) -> PoseModel:
    """GC_POSE_MODEL=fake ⇒ FakeSinePose；否則 MoveNetORT（onnx 不存在 ⇒ GCError）。"""
    if settings.pose_model == "fake":
        return FakeSinePose(fps=fps or 30.0)
    return MoveNetORT(settings.resolved_pose_onnx, settings)


def _relative(path: Path, root: Path) -> str:
    """root 底下 ⇒ 相對路徑；否則只留檔名（session 不放絕對路徑，spec §5）。"""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).name


def _model_meta(pose_model: PoseModel, settings: Settings) -> dict:
    if isinstance(pose_model, FakeSinePose):
        return {"pose": "fake_sine", "onnx": None, "threads": settings.ort_intra_threads}
    onnx = getattr(pose_model, "onnx_path", None)
    return {
        "pose": POSE_NAMES.get(settings.pose_model, settings.pose_model),
        "onnx": _relative(onnx, settings.resolved_model_dir) if onnx else None,
        "threads": settings.ort_intra_threads,
    }


class _TrackerBackend:
    """ROY-674 合併前的暫時轉接：期中的 PoseModel＋PrimaryPersonTracker（含 5 幀平滑）包成後端介面。

    沒有 conf_min／view_thresholds ⇒ FrameProcessor 退回規則檔的 conf_min 與預設門檻（＝期中）。
    """

    def __init__(self, model: PoseModel, settings: Settings):
        # FakeSinePose 回的是全幀座標：永遠全幀、不建 crop（spec §6.1 lost_frames=0）
        cfg = TrackerConfig(lost_frames=0) if isinstance(model, FakeSinePose) else TrackerConfig()
        self._tracker = PrimaryPersonTracker(model, cfg, smoother=KeypointSmoother())
        self._meta = _model_meta(model, settings)

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        return self._tracker.process(rgb_frame, frame_idx, t_sec)

    def meta(self) -> dict:
        return dict(self._meta)

    def close(self) -> None:
        """沒有要釋放的東西。"""


def _torso_point(pose: FramePose) -> tuple[float, float, float]:
    pts = pose.keypoints[list(TORSO)]
    return float(pts[:, 1].mean()), float(pts[:, 0].mean()), float(pts[:, 2].mean())


def _r(v: float | None, nd: int = 3) -> float | None:
    return round(float(v), nd) if v is not None else None


def analyze_video(
    video: Path,
    exercise: str,
    *,
    settings: Settings,
    counter_mode: CounterMode = "hysteresis",
    backend=None,
    rules: ExerciseRules | None = None,
    max_fps: float | None = None,
    observers: Sequence | None = None,
    rep_gates: Sequence | None = None,
    user_id: str | None = None,
    on_progress: Callable[..., None] | None = None,
    dump_poses: bool = False,
    pose_model: PoseModel | None = None,
) -> AnalysisResult:
    """整支影片跑完、寫 session JSON 與 rep CSV（dump_poses ⇒ 另寫 poses CSV）。

    backend：姿勢後端；沒給 ⇒ 照設定建。pose_model 是期中的舊參數（cli、flaw_run 用）。
    observers／rep_gates：None ⇒ 預先登記且模組存在的那些；[] ⇒ 不掛。
    on_progress(done, total)：done＝已讀到第幾幀（含跳過的），total＝影片總幀數。
    """
    video = Path(video)
    if backend is not None and pose_model is not None:
        raise GCError("analyze_video: pass backend or pose_model, not both")
    if rules is None:
        rules = load_exercise(exercise, settings.exercises_dir)  # 先規則檔，再影片
    info = probe(video)
    if backend is None:
        backend = _TrackerBackend(pose_model or make_pose_model(settings, info.fps), settings)
    session_id = new_session_id(video)
    source = {
        "type": "upload",  # 本機影片檔一律標 upload（C1 合約：upload｜live｜mock｜fixture）
        "path_or_url": _relative(video, settings.resolved_video_dir),
        "license": None,
    }
    dump: list[list] = []
    try:
        ctx = AnalysisContext(
            session_id=session_id,
            exercise=exercise,
            rules=rules,
            counter_mode=counter_mode,
            fps=info.fps,
            settings=settings,
            source=source,
        )
        if observers is None:
            observers = _fp.load_registered(_fp.OBSERVER_REGISTRY, ctx)
        if rep_gates is None:
            rep_gates = _fp.load_registered(_fp.GATE_REGISTRY, ctx)
        proc = FrameProcessor(
            exercise,
            rules,
            backend,
            counter_mode,
            observers,
            rep_gates,
            session_id=session_id,
            exercises_dir=settings.exercises_dir,
        )
        for frame_idx, t_sec, rgb in iter_frames(video, max_fps=max_fps):
            out = proc.push(rgb, frame_idx, t_sec)
            if dump_poses:
                dump.append(_dump_row(out))
            if on_progress is not None:
                on_progress(frame_idx + 1, info.n_frames)
    finally:
        backend.close()
    res = proc.finish(source, info.duration_sec, user_id=user_id)

    json_path = write_session(res.session, settings.runs_dir)
    csv_path = json_path.with_suffix(".csv")
    rows_to_csv(res.rows, csv_path)
    poses_csv = None
    if dump_poses:
        poses_csv = json_path.with_name(f"{session_id}.poses.csv")
        with poses_csv.open("w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(POSES_CSV_FIELDS)
            wr.writerows(["" if c is None else c for c in r] for r in dump)
    return replace(res, json_path=json_path, csv_path=csv_path, poses_csv=poses_csv)


def _dump_row(out: FrameOutput) -> list:
    """期中 --dump-poses 的一列（POSES_CSV_FIELDS）。"""
    tx, ty, tc = _torso_point(out.pose)
    crop = out.pose.crop_box or (None, None, None, None)
    return (
        [out.frame_idx, _r(out.t_sec, 4), _r(tx, 4), _r(ty, 4), _r(tc, 4)]
        + [_r(c, 4) for c in crop]
        + [_r(out.value, 2), out.state]
    )
