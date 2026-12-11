"""關鍵點快取：每個姿勢模型各一份；同一支影片第二次直接讀檔、不建模型、不解碼。

快取鍵＝(格式版本, 姿勢模型名, 影片內容 sha256, max_fps)。影片內容變了、換模型、換取樣率都會重算；
快取檔壞掉當成沒有快取，重算後覆寫（批次不因為一個壞檔中斷）。
檔案：`<cache_dir>/<姿勢模型名>/<sha256 前 24 碼>_fps-<all|N>.npz`，原子寫入。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose
from groundedcoach.vision.video import iter_frames, probe

FORMAT_VERSION = 1
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


class FrameBackend(Protocol):
    """ROY-674 的 PoseBackend 只用到這一個方法：一幀影像 → 一幀姿勢（原始幀相對座標）。"""

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float, /) -> FramePose: ...


@dataclass
class PoseTrack:
    """一支影片的逐幀關鍵點；keypoints 形狀 (N, 17, 3) = (y, x, score)。"""

    keypoints: np.ndarray
    frame_idx: np.ndarray
    t_sec: np.ndarray
    pose_ms: np.ndarray
    frame_w: int
    frame_h: int
    fps: float
    meta: dict[str, Any]  # key（快取鍵）、compute_sec、video_name

    def poses(self) -> Iterator[FramePose]:
        for i in range(len(self.frame_idx)):
            yield FramePose(
                frame_idx=int(self.frame_idx[i]),
                t_sec=float(self.t_sec[i]),
                keypoints=self.keypoints[i],
                frame_w=self.frame_w,
                frame_h=self.frame_h,
                pose_ms=float(self.pose_ms[i]),
            )


def video_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cache_path(cache_dir: Path, backend_name: str, sha: str, max_fps: float | None) -> Path:
    if not _SAFE_NAME.match(backend_name):
        raise GCError(f"姿勢模型名不能當資料夾名：{backend_name!r}")
    tag = "all" if not max_fps else f"{max_fps:g}"
    return Path(cache_dir) / backend_name / f"{sha[:24]}_fps-{tag}.npz"


def load_or_compute(
    video: Path,
    cache_dir: Path,
    backend_name: str,
    make_backend: Callable[[float], FrameBackend],
    *,
    max_fps: float | None = None,
) -> tuple[PoseTrack, bool]:
    """回 (關鍵點, 是否讀快取)。make_backend(fps) 只在沒有快取時才呼叫，每支影片建一個新的。"""
    video = Path(video)
    if not video.is_file():
        raise GCError(f"cannot open video: {video}")
    sha = video_sha256(video)
    key = {
        "format": FORMAT_VERSION,
        "backend": backend_name,
        "video_sha256": sha,
        "max_fps": max_fps,
    }
    path = cache_path(cache_dir, backend_name, sha, max_fps)
    track = _load(path, key)
    if track is not None:
        return track, True
    track = _compute(video, make_backend, key)
    _save(path, track)
    return track, False


def _compute(
    video: Path, make_backend: Callable[[float], FrameBackend], key: dict[str, Any]
) -> PoseTrack:
    info = probe(video)
    backend = make_backend(info.fps)
    poses: list[FramePose] = []
    t0 = time.perf_counter()
    try:
        for frame_idx, t_sec, rgb in iter_frames(video, max_fps=key["max_fps"]):
            poses.append(backend.process(rgb, frame_idx, t_sec))
    finally:
        close = getattr(backend, "close", None)
        if callable(close):
            close()
    if not poses:
        raise GCError(f"沒有解出任何一幀：{video.name}")
    return PoseTrack(
        keypoints=np.stack([p.keypoints for p in poses]).astype(np.float32),
        frame_idx=np.array([p.frame_idx for p in poses], dtype=np.int32),
        t_sec=np.array([p.t_sec for p in poses], dtype=np.float64),
        pose_ms=np.array([p.pose_ms for p in poses], dtype=np.float32),
        frame_w=poses[0].frame_w,
        frame_h=poses[0].frame_h,
        fps=info.fps,
        meta={
            "key": key,
            "compute_sec": round(time.perf_counter() - t0, 3),
            "video_name": video.name,
        },
    )


def _save(path: Path, track: PoseTrack) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {**track.meta, "frame_w": track.frame_w, "frame_h": track.frame_h, "fps": track.fps}
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            np.savez_compressed(
                fh,
                keypoints=track.keypoints,
                frame_idx=track.frame_idx,
                t_sec=track.t_sec,
                pose_ms=track.pose_ms,
                meta=np.array(json.dumps(meta, ensure_ascii=False)),
            )
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _load(path: Path, key: dict[str, Any]) -> PoseTrack | None:
    """沒有檔、鍵不符、檔壞掉 ⇒ None（呼叫端重算）。"""
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
            if meta.get("key") != key:
                return None
            return PoseTrack(
                keypoints=z["keypoints"],
                frame_idx=z["frame_idx"],
                t_sec=z["t_sec"],
                pose_ms=z["pose_ms"],
                frame_w=int(meta["frame_w"]),
                frame_h=int(meta["frame_h"]),
                fps=float(meta["fps"]),
                meta={k: meta[k] for k in ("key", "compute_sec", "video_name")},
            )
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
        return None
