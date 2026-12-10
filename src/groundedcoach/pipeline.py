"""影片 → session JSON／rep table CSV（spec §6.5）。

組裝順序：iter_frames → PrimaryPersonTracker.process（內含 5 幀平滑）→ frame_features →
counter_feature → RepCounter.update → 每個 RepEvent 配 classify_view(window 內的 ratios) →
build_rep_row → build_session → write_session／rows_to_csv。
"""

from __future__ import annotations

import csv
import secrets
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from groundedcoach.config import Settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row, rows_to_csv
from groundedcoach.counting.rules import ExerciseRules, load_exercise
from groundedcoach.counting.session import build_session, write_session
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.schema import CounterMode, FramePose, RepRow
from groundedcoach.vision.fake_pose import FakeSinePose
from groundedcoach.vision.pose import MoveNetORT, PoseModel
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import TORSO, PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.video import iter_frames, probe
from groundedcoach.vision.view import classify_view, shoulder_torso_ratio

POSES_CSV_FIELDS = (
    "frame_idx", "t_sec", "torso_x", "torso_y", "torso_conf",
    "crop_y0", "crop_x0", "crop_y1", "crop_x1", "feature_value", "state",
)  # fmt: skip
POSE_NAMES = {"lightning": "movenet_lightning", "thunder": "movenet_thunder", "fake": "fake_sine"}


@dataclass
class AnalysisResult:
    session: dict
    rows: list[RepRow]
    json_path: Path
    csv_path: Path
    poses_csv: Path | None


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
    pose_model: PoseModel | None = None,
    max_fps: float | None = None,
    dump_poses: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> AnalysisResult:
    video = Path(video)
    rules: ExerciseRules = load_exercise(exercise, settings.exercises_dir)  # 先規則檔，再影片
    info = probe(video)
    if pose_model is None:
        pose_model = make_pose_model(settings, info.fps)
    # FakeSinePose 回的是全幀座標：永遠全幀、不建 crop（spec §6.1 lost_frames=0）
    cfg = TrackerConfig(lost_frames=0) if isinstance(pose_model, FakeSinePose) else TrackerConfig()
    tracker = PrimaryPersonTracker(pose_model, cfg, smoother=KeypointSmoother())
    counter = RepCounter(rules, counter_mode)
    conf_min = float(rules.counter["conf_min"])
    session_id = new_session_id(video)

    ratios: dict[float, float | None] = {}  # t_sec → 肩寬／軀幹長
    events = []
    pose_ms: list[float] = []
    confs: list[float] = []
    dump: list[list] = []
    n = 0
    t0 = time.perf_counter()
    t_last = t0
    for frame_idx, t_sec, rgb in iter_frames(video, max_fps=max_fps):
        pose = tracker.process(rgb, frame_idx, t_sec)
        pose_ms.append(pose.pose_ms)
        feats = frame_features(pose, exercise, conf_min)
        confs.append(feats["conf_mean"])
        ratios[t_sec] = shoulder_torso_ratio(pose.keypoints, pose.frame_w, pose.frame_h, conf_min)
        value, side = counter_feature(feats, rules)
        ev = counter.update(t_sec, value, side, feats)
        t_last = time.perf_counter()
        n += 1
        if ev is not None:
            events.append(ev)
        if dump_poses:
            tx, ty, tc = _torso_point(pose)
            crop = pose.crop_box or (None, None, None, None)
            dump.append(
                [frame_idx, _r(t_sec, 4), _r(tx, 4), _r(ty, 4), _r(tc, 4)]
                + [_r(c, 4) for c in crop]
                + [_r(value, 2), counter.state]
            )
        if on_progress is not None:
            on_progress(n, info.n_frames)
    elapsed = t_last - t0

    rows: list[RepRow] = []
    for ev in events:
        view, view_conf = classify_view([ratios.get(t) for t, _ in ev.window])
        rows.append(build_rep_row(ev, rules, exercise, view, _r(view_conf)))
    if rows:
        dominant = Counter(r.view for r in rows).most_common(1)[0][0]
    else:
        dominant = classify_view(list(ratios.values()))[0]

    session = build_session(
        session_id=session_id,
        source={
            "type": "file",
            "path_or_url": _relative(video, settings.resolved_video_dir),
            "license": None,
        },
        exercise=exercise,
        model=_model_meta(pose_model, settings),
        rules=rules,
        counter_mode=counter_mode,
        rows=rows,
        poses_meta={
            "duration_sec": round(info.duration_sec, 3),
            "dominant_view": dominant,
            "mean_keypoint_conf": _r(float(np.mean(confs))) if confs else None,
        },
        perf={
            "e2e_fps": round(n / elapsed, 2) if elapsed > 0 else 0.0,
            "pose_ms_p50": _r(float(np.percentile(pose_ms, 50))) if pose_ms else 0.0,
            "pose_ms_p95": _r(float(np.percentile(pose_ms, 95))) if pose_ms else 0.0,
        },
    )
    json_path = write_session(session, settings.runs_dir)
    csv_path = json_path.with_suffix(".csv")
    rows_to_csv(rows, csv_path)
    poses_csv = None
    if dump_poses:
        poses_csv = json_path.with_name(f"{session_id}.poses.csv")
        with poses_csv.open("w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(POSES_CSV_FIELDS)
            wr.writerows(["" if c is None else c for c in r] for r in dump)
    return AnalysisResult(session, rows, json_path, csv_path, poses_csv)
