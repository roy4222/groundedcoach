"""X0 一行指令：清單 → 依受試者切 train／test → 每支影片的關鍵點快取。

    uv run python -m groundedcoach.evalkit.build --root <資料集> \\
        --exercises bicep_curl,squat,shoulder,back

同一個指令再跑一次會直接讀快取（summary.json 的 cache_hits）。
計次與切每一下等 ROY-679（動作外掛）、ROY-684（逐幀核心）合併後再接。

輸出（--out，預設 $GC_RUNS_DIR/x0_mendeley；資料與快取都不進 repo）：
  manifest.csv  選到的影片：受試者、動作、好壞、視角、train／test
  rejects.csv   檔名或資料夾不合規則的影片與原因
  videos.csv    這次每支影片的處理結果（cache／computed／failed）
  summary.json  統計、快取命中、失敗原因、檔名筆誤註記、內容重複的影片、耗時
  pose_cache/   <姿勢模型名>/*.npz
結束碼：0 跑完（個別影片失敗記在 summary.json）；2 用法錯誤。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from groundedcoach.config import Settings, load_settings
from groundedcoach.errors import GCError
from groundedcoach.evalkit.cache import FrameBackend, load_or_compute
from groundedcoach.evalkit.manifest import (
    SUPPORTED_EXERCISES,
    VideoEntry,
    parse_exercises,
    scan,
    summarize,
)
from groundedcoach.evalkit.split import DEFAULT_SEED, DEFAULT_TEST_FRAC, split_by_subject
from groundedcoach.pipeline import POSE_NAMES, make_pose_model
from groundedcoach.vision.fake_pose import FakeSinePose
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig

MANIFEST_FIELDS = ("subject", "exercise", "quality", "view", "split", "rel")
VIDEO_FIELDS = (
    *MANIFEST_FIELDS,
    "status",
    "n_frames",
    "fps",
    "mean_kp_conf",  # 全部幀、17 點 score 的平均；大範圍馬賽克的片會很低
    "pose_compute_sec",
    "wall_sec",
    "reason",
    "excluded",  # duplicate_content：內容和別支完全相同（標籤互相矛盾），整組不進計次與 X2（PM 12/11）
)


def backend_factory(settings: Settings) -> tuple[str, Callable[[float], FrameBackend]]:
    """(快取資料夾名, fps → 新的姿勢後端)。和 pipeline.analyze_video 同一套：模型＋人物鎖定＋平滑。

    ROY-674 合併後改用它的 make_backend。
    """
    name = POSE_NAMES.get(settings.pose_model, settings.pose_model)

    def make(fps: float) -> FrameBackend:
        model = make_pose_model(settings, fps)
        cfg = TrackerConfig(lost_frames=0) if isinstance(model, FakeSinePose) else TrackerConfig()
        return PrimaryPersonTracker(model, cfg, smoother=KeypointSmoother())

    return name, make


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m groundedcoach.evalkit.build", description=(__doc__ or "").split("\n")[0]
    )
    p.add_argument("--root", required=True, help="解壓後的資料集資料夾")
    p.add_argument(
        "--exercises",
        default=",".join(SUPPORTED_EXERCISES),
        help=f"逗號分隔（預設 {','.join(SUPPORTED_EXERCISES)}）",
    )
    p.add_argument("--out", help="輸出資料夾（預設 $GC_RUNS_DIR/x0_mendeley）")
    p.add_argument("--cache-dir", help="關鍵點快取（預設 <out>/pose_cache）")
    p.add_argument("--max-fps", type=float, default=None, help="跳幀降採樣；預設每幀都算")
    p.add_argument("--limit", type=int, default=None, help="只處理前 N 支（試跑用）")
    p.add_argument("--test-frac", type=float, default=DEFAULT_TEST_FRAC)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    return p


def _write_csv(path: Path, fields: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _manifest_row(e: VideoEntry, split: dict[str, str]) -> dict[str, Any]:
    return {
        "subject": e.subject,
        "exercise": e.exercise,
        "quality": e.quality,
        "view": e.view,
        "split": split[e.subject],
        "rel": e.rel,
    }


def main(argv: list[str] | None = None, *, settings: Settings | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = settings or load_settings()
    try:
        root = Path(args.root).expanduser()
        if not root.is_dir():
            raise GCError(f"找不到資料集資料夾：{root}")
        exercises = parse_exercises(args.exercises)
        backend_name, make_backend = backend_factory(settings)
        make_pose_model(settings, 30.0)  # 模型檔不在就先停，不要每支影片各失敗一次
        manifest = scan(root)
        selected = manifest.select(exercises)
        split = split_by_subject(selected, test_frac=args.test_frac, seed=args.seed)
    except GCError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    out = Path(args.out).expanduser() if args.out else settings.runs_dir / "x0_mendeley"
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else out / "pose_cache"
    out.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t0 = time.perf_counter()

    _write_csv(out / "manifest.csv", MANIFEST_FIELDS, [_manifest_row(e, split) for e in selected])
    _write_csv(
        out / "rejects.csv",
        ("rel", "reason"),
        [{"rel": r, "reason": w} for r, w in manifest.rejects],
    )

    todo = selected[: args.limit] if args.limit else selected
    videos: list[dict[str, Any]] = []
    by_sha: dict[str, list[str]] = {}  # 內容一樣、檔名不同 ⇒ 標籤可能有問題
    for i, e in enumerate(todo, 1):
        row = {**_manifest_row(e, split), "reason": ""}
        t_video = time.perf_counter()
        try:
            track, hit = load_or_compute(
                e.path, cache_dir, backend_name, make_backend, max_fps=args.max_fps
            )
        except Exception as exc:  # 一支壞片不能讓整批停下；原因寫進 summary
            row.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
        else:
            row.update(
                status="cache" if hit else "computed",
                n_frames=len(track.frame_idx),
                fps=round(track.fps, 3),
                mean_kp_conf=round(float(track.keypoints[..., 2].mean()), 3),
                pose_compute_sec=track.meta["compute_sec"],
            )
            by_sha.setdefault(track.meta["key"]["video_sha256"], []).append(e.rel)
        row["wall_sec"] = round(time.perf_counter() - t_video, 3)
        videos.append(row)
        print(f"[{i}/{len(todo)}] {row['status']:8} {e.rel} {row['reason']}".rstrip(), flush=True)

    dup_groups = sorted(sorted(rels) for rels in by_sha.values() if len(rels) > 1)
    dup_rels = {r for g in dup_groups for r in g}
    for v in videos:
        v["excluded"] = "duplicate_content" if v["rel"] in dup_rels else ""
    _write_csv(out / "videos.csv", VIDEO_FIELDS, videos)
    elapsed = round(time.perf_counter() - t0, 3)
    failed = [{"rel": v["rel"], "reason": v["reason"]} for v in videos if v["status"] == "failed"]
    summary = {
        "started_at": started,
        "pose_backend": backend_name,
        "exercises": list(exercises),
        "max_fps": args.max_fps,
        "split": {
            "seed": args.seed,
            "test_frac": args.test_frac,
            "train": [s for s, v in split.items() if v == "train"],
            "test": [s for s, v in split.items() if v == "test"],
        },
        "manifest": summarize(selected),
        "n_rejects": len(manifest.rejects),
        "notes": [{"rel": r, "note": n} for r, n in manifest.notes],
        "n_videos": len(todo),
        "cache_hits": sum(v["status"] == "cache" for v in videos),
        "cache_misses": sum(v["status"] == "computed" for v in videos),
        "failed": failed,
        "duplicate_content": dup_groups,
        "n_usable": sum(v["status"] != "failed" and not v["excluded"] for v in videos),
        "elapsed_sec": elapsed,
    }
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"x0: videos={summary['n_videos']} cache_hits={summary['cache_hits']} "
        f"cache_misses={summary['cache_misses']} failed={len(failed)} "
        f"elapsed={elapsed:.1f}s out={out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
