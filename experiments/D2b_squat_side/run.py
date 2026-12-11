#!/usr/bin/env python3
"""ROY-713: squat side choice, before ("best") vs after ("deepest"), on the 9 midterm clips.

Pose inference runs once per (video, backend); the recorded poses are replayed so "before" and
"after" count exactly the same keypoints through the product flow (pipeline.analyze_video).
"Before" uses a temporary copy of the exercises folder with squat's side_policy set back to
"best"; "after" uses the repo's rules. Curl rules use "min" and are not touched, so curl rows
must come out identical (that is a check, not a result).

  uv run python experiments/D2b_squat_side/run.py --videos $GC_VIDEO_DIR \
      --backends mediapipe,movenet [--exercise squat] [--out experiments/D2b_squat_side/raw]

Writes <out>/counts.csv and prints a markdown table. Sessions go to a temp dir (not the repo).
Videos and models are not in the repo: point GC_VIDEO_DIR / GC_MODEL_DIR at the data disk.
The "mediapipe" backend comes from ROY-670 (D2b1): run after it is merged (or stacked), otherwise
it stops at the first clip with "unknown pose backend: mediapipe".
Exit: 0 ok; 1 a curl row changed (must not happen); 2 missing videos, unknown backend or model
error (one line, no traceback; the rows finished so far are still written to counts.csv).
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import FramePose
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.video import probe

HERE = Path(__file__).resolve().parent
# The 9 clips of the ROY-670 (D2b2) comparison: docs/standards/SOURCES.md, curl 5 + squat 4.
VIDEOS = (
    ("bicep_curl", "bicep_curl/bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4"),
    ("bicep_curl", "bicep_curl/bicep_curl_front_half_full_isohold_emily_yt-4FVoeYP6ywM.mp4"),
    ("bicep_curl", "bicep_curl/bicep_curl_front_alternating_fitnessyard_yt-U86brJSUk2o.mp4"),
    ("bicep_curl", "bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4"),
    ("bicep_curl", "bicep_curl/bicep_curl_34side_hammer_kimmerle_yt-tAQBdzlCMyU.mp4"),
    ("squat", "squat/squat_side_bodyweight_barbelllogic_yt-OnPFvBJ1YmQ.mp4"),
    ("squat", "squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4"),
    ("squat", "squat/squat_34front_bodyweight_kimmerle_yt-zawXRtyOTuA.mp4"),
    ("squat", "squat/squat_34front_air_squat_sandburg_yt-_cejdPlc4qw.mp4"),
)
BEFORE_POLICY = "best"
FIELDS = (
    "video", "exercise", "backend", "model_pose", "frames",
    "policy_before", "counted_before", "rejected_before", "sides_before",
    "policy_after", "counted_after", "rejected_after", "sides_after",
)  # fmt: skip


class Recorder:
    """Wraps a real PoseBackend and keeps every FramePose it returns."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.view_thresholds = inner.view_thresholds
        self.conf_min = getattr(inner, "conf_min", None)
        self.poses: list[FramePose] = []
        self._closed = False

    def process(self, rgb, frame_idx: int, t_sec: float) -> FramePose:
        p = self.inner.process(rgb, frame_idx, t_sec)
        self.poses.append(p)
        return p

    def meta(self) -> dict:
        return self.inner.meta()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.inner.close()


class Replay:
    """Gives back the recorded poses in order; refuses if the frames do not line up."""

    def __init__(self, rec: Recorder):
        self.name = rec.name
        self.view_thresholds = rec.view_thresholds
        self.conf_min = rec.conf_min
        self._meta = rec.meta()
        self._poses = rec.poses
        self._i = 0

    def process(self, rgb, frame_idx: int, t_sec: float) -> FramePose:
        if self._i >= len(self._poses) or self._poses[self._i].frame_idx != frame_idx:
            raise GCError(f"replay out of sync at frame {frame_idx} (call {self._i})")
        p = self._poses[self._i]
        self._i += 1
        return p

    def meta(self) -> dict:
        return dict(self._meta)

    def close(self) -> None:
        """Nothing to free."""


def before_exercises(src: Path, dst: Path) -> Path:
    """Copy of the exercises folder with squat's side_policy put back to "best"."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
    p = dst / "squat" / "rules.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    data["counter"]["side_policy"] = BEFORE_POLICY
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return dst


def _summary(res) -> tuple[int, int, str]:
    s = res.session["summary"]
    sides = Counter(r.side for r in res.rows if r.counted)
    return (
        s["reps_counted"],
        s["reps_rejected"],
        " ".join(f"{k}:{v}" for k, v in sorted(sides.items())),
    )


def run_one(video: Path, exercise: str, backend: str, base: Settings, ex_before: Path, a) -> dict:
    fps = probe(video).fps
    rec = Recorder(make_backend(backend, settings=load_pose_settings(base), fps=fps))
    try:
        before = analyze_video(
            video,
            exercise,
            settings=dataclasses.replace(base, exercises_dir=ex_before),
            pose_model=rec,
            max_fps=a.max_fps,
        )
    finally:
        rec.close()
    after = analyze_video(video, exercise, settings=base, pose_model=Replay(rec), max_fps=a.max_fps)
    rules_after = json.loads((base.exercises_dir / exercise / "rules.json").read_text("utf-8"))
    rules_before = json.loads((ex_before / exercise / "rules.json").read_text("utf-8"))
    cb, rb, sb = _summary(before)
    ca, ra, sa = _summary(after)
    return {
        "video": video.name,
        "exercise": exercise,
        "backend": backend,
        "model_pose": after.session["model"]["pose"],
        "frames": len(rec.poses),
        "policy_before": rules_before["counter"]["side_policy"],
        "counted_before": cb,
        "rejected_before": rb,
        "sides_before": sb,
        "policy_after": rules_after["counter"]["side_policy"],
        "counted_after": ca,
        "rejected_after": ra,
        "sides_after": sa,
    }


def table(rows: list[dict]) -> str:
    out = [
        "| video | backend | before (counted / rejected) | after (counted / rejected) | diff | sides after |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        d = r["counted_after"] - r["counted_before"]
        out.append(
            f"| {r['video'].split('_yt-')[0]} | {r['model_pose']} "
            f"| {r['counted_before']} / {r['rejected_before']} ({r['policy_before']}) "
            f"| {r['counted_after']} / {r['rejected_after']} ({r['policy_after']}) "
            f"| {d:+d} | {r['sides_after'] or '-'} |"
        )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--videos", default=os.environ.get("GC_VIDEO_DIR"), help="default $GC_VIDEO_DIR")
    p.add_argument("--backends", default="mediapipe,movenet")
    p.add_argument("--exercise", choices=("squat", "bicep_curl"), default=None)
    p.add_argument("--out", type=Path, default=HERE / "raw")
    p.add_argument("--max-fps", type=float, default=None)
    a = p.parse_args(argv)
    if not a.videos:
        print("error: give --videos or set GC_VIDEO_DIR", file=sys.stderr)
        return 2
    root = Path(a.videos)
    todo = [(ex, rel) for ex, rel in VIDEOS if a.exercise in (None, ex)]
    missing = [rel for _, rel in todo if not (root / rel).is_file()]
    if missing:
        print(
            f"error: {len(missing)} video(s) missing under --videos: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 2
    rows: list[dict] = []
    error = None
    with tempfile.TemporaryDirectory(prefix="gc-d2b-side-") as tmp:
        base = dataclasses.replace(Settings(), runs_dir=Path(tmp) / "runs")
        ex_before = before_exercises(base.exercises_dir, Path(tmp) / "exercises_before")
        try:
            for ex, rel in todo:
                for be in [b.strip() for b in a.backends.split(",") if b.strip()]:
                    r = run_one(root / rel, ex, be, base, ex_before, a)
                    print(
                        f"{r['video']} {r['model_pose']}: {r['counted_before']} -> {r['counted_after']}",
                        flush=True,
                    )
                    rows.append(r)
        except GCError as e:
            error = e
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "counts.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(table(rows))
    print(f"wrote {a.out / 'counts.csv'} ({len(rows)} row(s))")
    if error is not None:
        print(f"GCError: {error}", file=sys.stderr)
        return 2
    curl_changed = [
        r
        for r in rows
        if r["exercise"] == "bicep_curl" and r["counted_before"] != r["counted_after"]
    ]
    if curl_changed:
        print(f"check FAILED: curl counts changed for {len(curl_changed)} row(s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
