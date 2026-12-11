"""影片 → session JSON／rep table CSV（spec §6.5）。

上傳模式：iter_frames（跳幀只 grab）→ analysis.FrameProcessor.push 一幀一幀餵 → finish 組
session → write_session／rows_to_csv。每一幀怎麼算（PoseBackend.process，人物鎖定與平滑在後端裡
（ROY-674）→ 特徵 → 計次 → 每下的 rep row）在 FrameProcessor，即時模式用同一份（ROY-684）。
"""

from __future__ import annotations

import csv
import inspect
import secrets
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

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
from groundedcoach.vision.backends import PoseBackend, make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.tracker import TORSO
from groundedcoach.vision.video import iter_frames, probe

POSES_CSV_FIELDS = (
    "frame_idx", "t_sec", "torso_x", "torso_y", "torso_conf",
    "crop_y0", "crop_x0", "crop_y1", "crop_x1", "feature_value", "state",
)  # fmt: skip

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


def make_pose_model(settings: Settings, fps: float = 30.0) -> PoseBackend:
    """GC_POSE_BACKEND 選後端（舊變數 GC_POSE_MODEL 有設就以它為準）。

    後端不明、設定不合法、onnx 不存在 ⇒ GCError。
    """
    return make_backend(settings=load_pose_settings(settings), fps=fps)


def _relative(path: Path, root: Path) -> str:
    """root 底下 ⇒ 相對路徑；否則只留檔名（session 不放絕對路徑，spec §5）。"""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).name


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
    backend: PoseBackend | None = None,
    rules: ExerciseRules | None = None,
    max_fps: float | None = None,
    observers: Sequence | None = None,
    rep_gates: Sequence | None = None,
    user_id: str | None = None,
    on_progress: Callable[..., None] | None = None,
    dump_poses: bool = False,
    pose_model: PoseBackend | None = None,
    session_id: str | None = None,
) -> AnalysisResult:
    """整支影片跑完、寫 session JSON 與 rep CSV（dump_poses ⇒ 另寫 poses CSV）。

    backend：姿勢後端（ROY-674）；沒給 ⇒ 照設定建（make_pose_model）。pose_model 是同一件事的
    舊參數名（cli、flaw_run 用）。後端只用一次：一支影片一個（tracker 有狀態），用完就 close。
    observers／rep_gates：None ⇒ 預先登記且模組存在的那些；[] ⇒ 不掛。
    on_progress(done, total)：done＝已讀到第幾幀（含跳過的），total＝影片總幀數。
    有暫時的提示（D2d 取景：分析到第 15 幀起、手機太近），而且回呼收 note（有 note 參數或
    **kwargs）時，改呼叫 on_progress(done, total, note=<提示代碼>)，和 agents 的
    progress(current, total, note) 同一個樣子；只收兩個參數的舊回呼照舊、拿不到提示。
    session_id：呼叫端指定的代號（vision_analyze_set 帶上傳工作的 s_<job_id>，ROY-650 合約）；
    沒給 ⇒ new_session_id(video)。session 檔、序列檔都用它當檔名。
    """
    video = Path(video)
    if backend is not None and pose_model is not None:
        raise GCError("analyze_video: pass backend or pose_model, not both")
    if rules is None:
        rules = load_exercise(exercise, settings.exercises_dir)  # 先規則檔，再影片
    info = probe(video)
    if backend is None:
        backend = pose_model if pose_model is not None else make_pose_model(settings, info.fps)
    session_id = session_id or new_session_id(video)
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
            pose_conf_min=getattr(backend, "conf_min", None),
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
        noters = _progress_noters([*observers, *rep_gates])
        with_note = on_progress is not None and _accepts_note(on_progress)
        for frame_idx, t_sec, rgb in iter_frames(video, max_fps=max_fps):
            out = proc.push(rgb, frame_idx, t_sec)
            if dump_poses:
                dump.append(_dump_row(out))
            if on_progress is not None:
                note = _progress_note(noters) if with_note else None
                if note is None:
                    on_progress(frame_idx + 1, info.n_frames)
                else:
                    on_progress(frame_idx + 1, info.n_frames, note=note)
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


def _accepts_note(fn: Callable) -> bool:
    """回呼收不收 note 參數（有 note 或 **kwargs）。舊的 on_progress(done, total) 就不傳 note。"""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "note" or p.kind is p.VAR_KEYWORD for p in params)


def _progress_noters(objs: Sequence) -> list:
    """有 progress_note() 的觀察者／把關（同一個物件只算一次）。"""
    out: list = []
    for o in objs:
        if callable(getattr(o, "progress_note", None)) and not any(o is x for x in out):
            out.append(o)
    return out


def _progress_note(noters: Sequence) -> str | None:
    """各觀察者暫時的提示代碼，用「;」接起來；都沒有 ⇒ None。"""
    notes = [n for n in (o.progress_note() for o in noters) if n]
    return ";".join(dict.fromkeys(notes)) if notes else None


def _dump_row(out: FrameOutput) -> list:
    """期中 --dump-poses 的一列（POSES_CSV_FIELDS）。"""
    tx, ty, tc = _torso_point(out.pose)
    crop = out.pose.crop_box or (None, None, None, None)
    return (
        [out.frame_idx, _r(out.t_sec, 4), _r(tx, 4), _r(ty, 4), _r(tc, 4)]
        + [_r(c, 4) for c in crop]
        + [_r(out.value, 2), out.state]
    )
