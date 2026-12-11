"""X0 一行指令：清單 → 依受試者切 train／test → 每支影片的關鍵點快取。

    uv run python -m groundedcoach.evalkit.build --root <資料集> \\
        --exercises bicep_curl,squat,shoulder,back

同一個指令再跑一次會直接讀快取（summary.json 的 cache_hits）。
計次與切每一下用 ROY-684 的 FrameProcessor 重播快取（evalkit.segment），不重跑模型。

輸出（--out，預設 $GC_RUNS_DIR/x0_mendeley；資料與快取都不進 repo）：
  manifest.csv  選到的影片：受試者、動作、好壞、視角、train／test
  rejects.csv   檔名或資料夾不合規則的影片與原因
  videos.csv    這次每支影片的處理結果（cache／computed／failed）
  reps.csv      每一下（彎舉、深蹲）：起訖秒數、側別、是否計入
  spotcheck/    抽查頁：隨機 N 下 × 3 張縮圖、review.csv（人填過就不覆寫）
  summary.json  統計、快取命中、失敗原因、檔名筆誤註記、內容重複的影片、每支下數分布、耗時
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
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.evalkit.cache import FrameBackend, PoseTrack, load_or_compute, video_sha256
from groundedcoach.evalkit.manifest import (
    SUPPORTED_EXERCISES,
    VideoEntry,
    parse_exercises,
    scan,
    summarize,
)
from groundedcoach.evalkit.segment import count_reps
from groundedcoach.evalkit.split import DEFAULT_SEED, DEFAULT_TEST_FRAC, split_by_subject
from groundedcoach.evalkit.spotcheck import RepSegment, sample_reps, write_spotcheck
from groundedcoach.exercises import list_exercises
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings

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
    "count_status",  # counted／no_plugin（還沒有動作外掛）／excluded／failed
    "n_reps",  # 切出幾下（含被退的）
    "n_counted",
)


REP_FIELDS = (
    *MANIFEST_FIELDS,
    "rep",
    "side",
    "t_start",
    "t_end",
    "counted",
    "reject_reason",
    "flags",
)


def backend_factory(settings: Settings) -> tuple[Any, Callable[[float], FrameBackend]]:
    """(樣本後端, fps → 新的姿勢後端)，都用 ROY-674 的 make_backend（GC_POSE_BACKEND 等設定）。

    樣本後端先建一次：模型檔不在就在這裡停；它的 name 是快取資料夾名，conf_min、view_thresholds、
    meta 給重播計次用。每支影片另建新的（人物鎖定與平滑有狀態）。
    """
    ps = load_pose_settings(settings)
    like = make_backend(settings=ps, fps=30.0)
    like.close()
    return like, lambda fps: make_backend(settings=ps, fps=fps)


def _has_verdicts(review: Path) -> bool:
    if not review.is_file():
        return False
    with review.open(encoding="utf-8") as fh:
        return any((r.get("verdict") or "").strip() for r in csv.DictReader(fh))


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
    p.add_argument("--spotcheck", type=int, default=50, help="抽查幾下（0＝不產生）")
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
        like, new_backend = backend_factory(settings)  # 模型檔不在就先停
        backend_name: str = like.name
        manifest = scan(root)
        selected = manifest.select(exercises)
        # 切分與重複片都看整份清單的四個支援動作，不隨 --exercises／--limit 改變（審查 r1 必修 1、2）
        universe = manifest.select(SUPPORTED_EXERCISES)
        split = split_by_subject(universe, test_frac=args.test_frac, seed=args.seed)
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

    by_sha: dict[str, list[str]] = {}  # 內容一樣、檔名不同 ⇒ 標籤互相矛盾（只讀檔，不跑模型）
    for u in universe:
        try:
            by_sha.setdefault(video_sha256(u.path), []).append(u.rel)
        except OSError:
            continue  # 讀不到的檔在下面處理時會記成 failed
    todo = selected[: args.limit] if args.limit else selected
    videos: list[dict[str, Any]] = []
    tracks: dict[str, PoseTrack] = {}
    for i, e in enumerate(todo, 1):
        row = {**_manifest_row(e, split), "reason": ""}
        t_video = time.perf_counter()
        try:
            track, hit = load_or_compute(
                e.path, cache_dir, backend_name, new_backend, max_fps=args.max_fps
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
            tracks[e.rel] = track
        row["wall_sec"] = round(time.perf_counter() - t_video, 3)
        videos.append(row)
        print(f"[{i}/{len(todo)}] {row['status']:8} {e.rel} {row['reason']}".rstrip(), flush=True)

    dup_groups = sorted(sorted(rels) for rels in by_sha.values() if len(rels) > 1)
    dup_rels = {r for g in dup_groups for r in g}
    for v in videos:
        v["excluded"] = "duplicate_content" if v["rel"] in dup_rels else ""

    # 切每一下：只算沒失敗、沒排除、而且有動作外掛的影片（彎舉、深蹲；肩推、划船等 ROY-613／614）
    plugins = set(list_exercises(settings.exercises_dir))
    rules = {ex: load_exercise(ex, settings.exercises_dir) for ex in exercises if ex in plugins}
    by_rel = {e.rel: e for e in todo}
    rep_rows: list[dict[str, Any]] = []
    segments: list[RepSegment] = []
    rep_counts: dict[str, dict[str, int]] = {}
    for v in videos:
        if v["status"] == "failed":
            v["count_status"] = "failed"
        elif v["excluded"]:
            v["count_status"] = "excluded"
        elif v["exercise"] not in rules:
            v["count_status"] = "no_plugin"
        else:
            e = by_rel[v["rel"]]
            try:
                rows = count_reps(
                    tracks[e.rel], e.exercise, rules[e.exercise], like, settings.exercises_dir
                )
            except Exception as exc:  # 一支重播出錯不能讓整批停在最後；記原因
                v.update(count_status="failed", reason=f"count: {type(exc).__name__}: {exc}")
                continue
            n_counted = sum(r.counted for r in rows)
            v.update(count_status="counted", n_reps=len(rows), n_counted=n_counted)
            hist = rep_counts.setdefault(e.exercise, {})
            hist[str(n_counted)] = hist.get(str(n_counted), 0) + 1
            for r in rows:
                base = {k: v[k] for k in MANIFEST_FIELDS}
                rep_rows.append(
                    {
                        **base,
                        "rep": r.rep,
                        "side": r.side,
                        "t_start": r.t_start,
                        "t_end": r.t_end,
                        "counted": r.counted,
                        "reject_reason": r.reject_reason or "",
                        "flags": ";".join(r.flags),
                    }
                )
                segments.append(RepSegment(e.rel, e.path, r.rep, r.t_start, r.t_end, r.counted))
    _write_csv(out / "videos.csv", VIDEO_FIELDS, videos)
    _write_csv(out / "reps.csv", REP_FIELDS, rep_rows)
    spot_dir = out / "spotcheck"
    if args.spotcheck and segments:
        if _has_verdicts(spot_dir / "review.csv"):
            print(f"spotcheck: {spot_dir / 'review.csv'} 已有人填，不覆寫")
        else:
            write_spotcheck(sample_reps(segments, n=args.spotcheck, seed=args.seed), spot_dir)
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
        "rep_counts": {
            ex: dict(sorted(h.items(), key=lambda kv: int(kv[0]))) for ex, h in rep_counts.items()
        },
        "n_reps": len(rep_rows),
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
