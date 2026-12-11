"""D2b2（ROY-670）：MediaPipe 與 MoveNet 在期中 9 支 CC BY 影片上走產品流程比對，產生三張表。

用法（repo 根目錄；說明見 README.md）：
  uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR
  uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR --from-cache
  uv run python experiments/D2b2_pose_backend_compare/run.py --videos $GC_VIDEO_DIR \
      --only coachmisch --verify-cache      # 不用快取重跑一支，和 raw/ 的數字逐項比

每支影片、每個後端呼叫一次 pipeline.analyze_video（產品流程），session JSON 與 rep CSV 存進
raw/<後端>/。表只從 raw/ 算，所以 --from-cache 不跑模型也能重現同樣的三張表。
固定測試片（GC_FIXED_CLIP）每次都現跑、不存檔，只印數字（檔名不印）。
結束碼：0 成功；1 --check／--verify-cache 有差異；2 影片、模型或設定不對。
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import inspect
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from groundedcoach.config import REPO_ROOT, Settings, load_settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
from groundedcoach.eval.eval_counts import load_labels
from groundedcoach.pipeline import analyze_video
from groundedcoach.vision.backends import make_backend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.view import DEFAULT_VIEW_THRESHOLDS, shoulder_torso_ratio

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
RESULT = HERE / "RESULT.md"
# ROY-712：次數真值（AI判斷，Claude 看縮圖逐下判斷；Boss 決定不做人工複核）。不是人工標註。
TRUTH_COUNTS = HERE / "truth_counts.csv"  # 欄位同 eval/labels/manual_counts.csv
TRUTH_REPS = HERE / "truth_reps.csv"  # 每一下的起訖秒數；true_rep=0 是看到但不算的動作
BEGIN = "<!-- D2b2:tables:begin (run.py --write; do not edit by hand) -->"
END = "<!-- D2b2:tables:end -->"

# 期中 9 支 CC BY 片段（docs/standards/SOURCES.md）：(相對 GC_VIDEO_DIR 的路徑, 動作, 拍攝角度)
VIDEOS: tuple[tuple[str, str, str], ...] = (
    ("bicep_curl/bicep_curl_front_alternating_amandaking_yt-owqeyGCYUlE.mp4", "bicep_curl", "front"),
    ("bicep_curl/bicep_curl_front_half_full_isohold_emily_yt-4FVoeYP6ywM.mp4", "bicep_curl", "front"),
    ("bicep_curl/bicep_curl_front_alternating_fitnessyard_yt-U86brJSUk2o.mp4", "bicep_curl", "front"),
    ("bicep_curl/bicep_curl_34side_dumbbell_kimmerle_yt-P8MNX2ocp2U.mp4", "bicep_curl", "34"),
    ("bicep_curl/bicep_curl_34side_hammer_kimmerle_yt-tAQBdzlCMyU.mp4", "bicep_curl", "34"),
    ("squat/squat_side_bodyweight_barbelllogic_yt-OnPFvBJ1YmQ.mp4", "squat", "side"),
    ("squat/squat_side_air_squat_coachmisch_yt-aznbQpkS2Wc.mp4", "squat", "side"),
    ("squat/squat_34front_bodyweight_kimmerle_yt-zawXRtyOTuA.mp4", "squat", "34"),
    ("squat/squat_34front_air_squat_sandburg_yt-_cejdPlc4qw.mp4", "squat", "34"),
)  # fmt: skip
BACKENDS = ("mediapipe", "movenet")  # 第一個是新預設
EXERCISES = ("bicep_curl", "squat")
IOU_MIN = 0.3  # proposed：兩個後端的一下，時間 IoU 至少這麼多才算「同一下」
SMALL_N = 20  # 一致率的分母小於這個數 ⇒ 標「樣本不足」
# 結論門檻（票面提案值）
MAX_REP_DIFF = 1
MIN_VIDEOS_WITHIN = 8
MIN_CURL_AGREEMENT = 0.90


def _stem(rel: str) -> str:
    return Path(rel).stem


def _short(rel: str) -> str:
    """表裡的短名：動作_角度_作者（去掉 yt id）。"""
    return _stem(rel).rsplit("_yt-", 1)[0]


# ---- 跑模型 ----


class RatioRecorder:
    """包住一個 PoseBackend：照常回 FramePose，順便記下每幀的肩寬／軀幹長比值。"""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.view_thresholds = inner.view_thresholds
        self.conf_min = inner.conf_min
        self.ratios: list[float | None] = []
        self.no_person = 0

    def process(self, rgb, frame_idx, t_sec):
        p = self.inner.process(rgb, frame_idx, t_sec)
        self.ratios.append(shoulder_torso_ratio(p.keypoints, p.frame_w, p.frame_h, self.conf_min))
        self.no_person += int(not np.any(p.keypoints[:, 2]))
        return p

    def meta(self) -> dict:
        return self.inner.meta()

    def close(self) -> None:
        self.inner.close()


def _backend_kw(backend) -> dict:
    """analyze_video 收後端的參數名：D2a2（ROY-684）之後是 backend，D2a1 是 pose_model。"""
    params = inspect.signature(analyze_video).parameters
    return {"backend": backend} if "backend" in params else {"pose_model": backend}


def _ratio_stats(ratios: list[float | None], no_person: int) -> dict:
    vals = np.array([r for r in ratios if r is not None], dtype=float)
    out = {"n_frames": len(ratios), "n_valid": int(vals.size), "no_person_frames": no_person}
    if vals.size:
        for k, v in (
            ("median", np.median(vals)),
            ("p10", np.percentile(vals, 10)),
            ("p90", np.percentile(vals, 90)),
            ("min", vals.min()),
            ("max", vals.max()),
        ):
            out[k] = round(float(v), 4)
    return out


def run_one(video: Path, exercise: str, backend_name: str, base: Settings) -> dict:
    """一支影片、一個後端走產品流程；回 {"session", "csv", "ratios"}。"""
    backend = RatioRecorder(make_backend(backend_name, settings=load_pose_settings(base)))
    with tempfile.TemporaryDirectory(prefix="d2b2-") as td:
        s = dataclasses.replace(base, runs_dir=Path(td))
        res = analyze_video(video, exercise, settings=s, **_backend_kw(backend))
        csv_text = res.csv_path.read_text(encoding="utf-8")
    return {
        "session": res.session,
        "csv": csv_text,
        "ratios": _ratio_stats(backend.ratios, backend.no_person),
        "conf_min": backend.conf_min,
        "view_thresholds": dataclasses.asdict(backend.view_thresholds),
    }


def _versions() -> dict:
    import cv2
    import onnxruntime

    v = {
        "python": platform.python_version(),
        "onnxruntime": onnxruntime.__version__,
        "opencv": cv2.__version__,
    }
    try:
        import mediapipe

        v["mediapipe"] = mediapipe.__version__
    except ImportError:
        v["mediapipe"] = None
    return v


def _machine() -> str:
    model = ""
    if sys.platform == "darwin":
        try:
            model = subprocess.run(
                ["sysctl", "-n", "hw.model"], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            model = ""
    mac = platform.mac_ver()[0]
    os_name = f"macOS {mac}" if mac else f"{platform.system()} {platform.release()}"
    return " ".join(x for x in (model, os_name, platform.machine()) if x)


def _commit() -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, check=True, cwd=REPO_ROOT,
        ).stdout.strip()  # fmt: skip
        # raw/ 是這支腳本自己的輸出（完整重跑會先清掉），不算 dirty
        raw_rel = RAW.relative_to(REPO_ROOT).as_posix()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no", "--", ".", f":!{raw_rel}"],
            capture_output=True, text=True, check=True, cwd=REPO_ROOT,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return sha + ("+dirty" if dirty else "")


def _sha256_prefix(path: Path) -> str | None:
    import hashlib

    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def run_all(videos_dir: Path, base: Settings, selected) -> dict:
    """跑選到的影片，寫 raw/；回 run_meta。"""
    meta = {
        "date": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %z"),
        "machine": _machine(),
        "commit": _commit(),
        "versions": _versions(),
        "backends": {},
        "iou_min": IOU_MIN,
    }
    for rel, exercise, _ in selected:
        video = videos_dir / rel
        if not video.is_file():
            raise GCError(f"test video not found: {video} (set --videos or GC_VIDEO_DIR)")
        for name in BACKENDS:
            r = run_one(video, exercise, name, base)
            label = r["session"]["model"]["pose"]
            meta["backends"][name] = {
                "pose": label,
                "model_file": r["session"]["model"]["onnx"],
                "model_sha256_12": _sha256_prefix(
                    base.resolved_model_dir / (r["session"]["model"]["onnx"] or "")
                ),
                "conf_min_for_ratio": r["conf_min"],
                "view_thresholds": r["view_thresholds"],
            }
            out = RAW / label
            out.mkdir(parents=True, exist_ok=True)
            stem = _stem(rel)
            (out / f"{stem}.session.json").write_text(
                json.dumps(r["session"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            (out / f"{stem}.reps.csv").write_text(r["csv"], encoding="utf-8")
            (out / f"{stem}.ratios.json").write_text(
                json.dumps(r["ratios"], indent=2) + "\n", encoding="utf-8"
            )
            s = r["session"]["summary"]
            print(
                f"ran {label:<16} {_short(rel):<44} counted={s['reps_counted']} "
                f"rejected={s['reps_rejected']} view={s['dominant_view']}",
                flush=True,
            )
    return meta


# ---- 從 raw/ 讀回來 ----


def load_cache(meta: dict) -> dict:
    """{後端名: {影片 stem: {"session", "ratios"}}}；缺檔 ⇒ GCError。"""
    data: dict = {}
    for name in BACKENDS:
        label = meta["backends"][name]["pose"]
        data[name] = {}
        for rel, _, _ in VIDEOS:
            stem = _stem(rel)
            sp = RAW / label / f"{stem}.session.json"
            rp = RAW / label / f"{stem}.ratios.json"
            if not sp.is_file() or not rp.is_file():
                raise GCError(f"cache missing: {sp.relative_to(HERE)} (run without --from-cache)")
            data[name][stem] = {
                "session": json.loads(sp.read_text(encoding="utf-8")),
                "ratios": json.loads(rp.read_text(encoding="utf-8")),
            }
    return data


def load_truth(counts_csv: Path = TRUTH_COUNTS, reps_csv: Path = TRUTH_REPS) -> dict:
    """{影片 stem: {"true_reps": int, "reps": [{"rep", "t_start", "t_end", "true_rep"}]}}。

    沒有真值檔 ⇒ {}（表上印 TBD）。逐下檔裡算數的下數和總數檔對不上 ⇒ GCError。
    """
    labels = load_labels(counts_csv)
    reps: dict[str, list[dict]] = {}
    if reps_csv.is_file():
        with reps_csv.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                reps.setdefault(row["video"].strip(), []).append(
                    {
                        "rep": int(row["rep"]),
                        "t_start": float(row["t_start"]),
                        "t_end": float(row["t_end"]),
                        "true_rep": row["true_rep"].strip() == "1",
                    }
                )
    truth = {}
    for stem, lab in labels.items():
        rs = reps.get(stem, [])
        n = sum(r["true_rep"] for r in rs)
        if n != lab["true_reps"]:
            raise GCError(
                f"truth mismatch for {stem}: {counts_csv.name} says {lab['true_reps']}, "
                f"{reps_csv.name} has {n} reps with true_rep=1"
            )
        truth[stem] = {"true_reps": lab["true_reps"], "reps": rs}
    extra = sorted(set(reps) - set(labels))
    if extra:
        raise GCError(f"{reps_csv.name} has videos not in {counts_csv.name}: {extra[0]}")
    return truth


# ---- 對齊每一下 ----


def _iou(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["t_end"], b["t_end"]) - max(a["t_start"], b["t_start"]))
    union = max(a["t_end"], b["t_end"]) - min(a["t_start"], b["t_start"])
    return inter / union if union > 0 else 0.0


def align(reps_a: list[dict], reps_b: list[dict], iou_min: float = IOU_MIN):
    """時間 IoU 由大到小一對一配對；回 (pairs, 只有 a 的, 只有 b 的)。"""
    cands = sorted(
        ((_iou(a, b), i, j) for i, a in enumerate(reps_a) for j, b in enumerate(reps_b)),
        reverse=True,
    )
    used_a: set[int] = set()
    used_b: set[int] = set()
    pairs = []
    for iou, i, j in cands:
        if iou < iou_min:
            break
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((reps_a[i], reps_b[j]))
    only_a = [r for i, r in enumerate(reps_a) if i not in used_a]
    only_b = [r for j, r in enumerate(reps_b) if j not in used_b]
    return pairs, only_a, only_b


# ---- 三張表 ----


def _fmt(v, nd: int = 3) -> str:
    if v is None:
        return "TBD"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def _reject_counts(session: dict) -> str:
    c = Counter(r["reject_reason"] for r in session["reps"] if not r["counted"])
    return ", ".join(f"{k}×{v}" for k, v in sorted(c.items())) or "-"


def table1(data: dict, meta: dict, truth: dict | None = None) -> tuple[str, int]:
    truth = truth or {}
    a, b = (meta["backends"][n]["pose"] for n in BACKENDS)
    lines = [
        f"| Video | Exercise | Filmed | AI truth | {a} counted | rejected | view | conf | ms p50 "
        f"| {b} counted | rejected | view | conf | ms p50 | Δ counted "
        f"| {a} − truth | {b} − truth | Rejects ({a} / {b}) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    within = 0
    for rel, exercise, filmed in VIDEOS:
        stem = _stem(rel)
        cells = []
        counted = []
        for name in BACKENDS:
            sess = data[name][stem]["session"]
            s, perf = sess["summary"], sess["perf"]
            counted.append(s["reps_counted"])
            cells += [
                str(s["reps_counted"]),
                str(s["reps_rejected"]),
                s["dominant_view"],
                _fmt(s["mean_keypoint_conf"], 2),
                _fmt(perf["pose_ms_p50"], 1),
            ]
        diff = counted[0] - counted[1]
        within += abs(diff) <= MAX_REP_DIFF
        rejects = " / ".join(_reject_counts(data[n][stem]["session"]) for n in BACKENDS)
        t = truth.get(stem, {}).get("true_reps")
        errs = ["TBD" if t is None else f"{c - t:+d}" for c in counted]
        lines.append(
            f"| {_short(rel)} | {exercise} | {filmed} | {'TBD' if t is None else t} | "
            + " | ".join(cells)
            + f" | {diff:+d} | {errs[0]} | {errs[1]} | {rejects} |"
        )
    return "\n".join(lines), within


def _overlap(a: dict, b: dict) -> float:
    return max(0.0, min(a["t_end"], b["t_end"]) - max(a["t_start"], b["t_start"]))


def match_truth(true_reps: list[dict], events: list[dict]) -> dict:
    """一支影片：AI 判斷的每一下 vs 一個後端的 rep 事件（算數的和被退的）。

    每個事件歸給時間重疊最多的那一下（沒有重疊就不歸）。之後：
    hit：真的一下（true_rep=1）至少分到一個算數的事件。
    extra：其餘算數的事件（同一下被切成兩個以上、歸給 true_rep=0 的不完整動作、或不和任何一下重疊）。
    missed_rejected：真的一下沒分到算數的事件，但有被退的事件和它重疊（含一個事件跨兩下）。
    missed_none：真的一下沒分到算數的事件，也沒有被退的事件和它重疊。
    恆等式：hit + extra ＝ 後端算的下數；hit + missed ＝ 真值。
    """
    assigned: list[list[dict]] = [[] for _ in true_reps]
    out = {"hit": 0, "missed_rejected": 0, "missed_none": 0, "extra": 0}
    for e in events:
        best = max(
            range(len(true_reps)), key=lambda k: _overlap(true_reps[k], e), default=None
        )  # fmt: skip
        if best is None or _overlap(true_reps[best], e) <= 0:
            out["extra"] += int(e["counted"])
        else:
            assigned[best].append(e)
    for t, es in zip(true_reps, assigned, strict=True):
        n_counted = sum(1 for e in es if e["counted"])
        if not t["true_rep"]:
            out["extra"] += n_counted
        elif n_counted:
            out["hit"] += 1
            out["extra"] += n_counted - 1
        elif any(not e["counted"] and _overlap(t, e) > 0 for e in events):
            out["missed_rejected"] += 1
        else:
            out["missed_none"] += 1
    return out


def table_truth(data: dict, meta: dict, truth: dict) -> str:
    """表 1b：和 AI 判斷的真值比。每支影片逐下配對，最後一段是兩個後端的 MAE、差 1 下以內的支數。"""
    names = [meta["backends"][n]["pose"] for n in BACKENDS]
    head = " | ".join(f"{n} hit | missed (rejected / no event) | extra" for n in names)
    lines = [
        f"| Video | AI truth | {head} |",
        "|---|---|" + "---|---|---|" * len(BACKENDS),
    ]
    tot = {n: {"hit": 0, "missed_rejected": 0, "missed_none": 0, "extra": 0} for n in BACKENDS}
    errs: dict[str, list[int]] = {n: [] for n in BACKENDS}
    for rel, _, _ in VIDEOS:
        stem = _stem(rel)
        if stem not in truth:
            lines.append(f"| {_short(rel)} | TBD |" + " TBD | TBD | TBD |" * len(BACKENDS))
            continue
        t = truth[stem]
        cells = []
        for n in BACKENDS:
            sess = data[n][stem]["session"]
            m = match_truth(t["reps"], sess["reps"])
            for k, v in m.items():
                tot[n][k] += v
            errs[n].append(sess["summary"]["reps_counted"] - t["true_reps"])
            missed = m["missed_rejected"] + m["missed_none"]
            cells.append(
                f"{m['hit']} | {missed} ({m['missed_rejected']} / {m['missed_none']}) | {m['extra']}"
            )
        lines.append(f"| {_short(rel)} | {t['true_reps']} | " + " | ".join(cells) + " |")
    k = len(errs[BACKENDS[0]])
    summary = [
        "| Backend | Videos with truth | Within ±1 of truth | MAE (reps) | Sum of (counted − truth) "
        "| Hit | Missed (rejected / no event) | Extra |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for n, label in zip(BACKENDS, names, strict=True):
        e, s = errs[n], tot[n]
        within = sum(abs(x) <= 1 for x in e)
        mae = f"{sum(abs(x) for x in e) / len(e):.2f}" if e else "TBD"
        missed = s["missed_rejected"] + s["missed_none"]
        summary.append(
            f"| {label} | {k} | {within}/{k} | {mae} | {sum(e):+d} | {s['hit']} "
            f"| {missed} ({s['missed_rejected']} / {s['missed_none']}) | {s['extra']} |"
        )
    return (
        "Per-rep match: each backend rep event (counted or rejected) goes to the AI-judged rep it "
        "overlaps most in time. Hit: a real rep got at least one counted event. Extra: every other "
        "counted event (a real rep split in two, an incomplete movement, or no overlap). Missed: a "
        "real rep with no counted event; *rejected* if a rejected event overlaps it. "
        "So hit + extra = counted and hit + missed = truth.\n\n"
        + "\n".join(lines)
        + "\n\n"
        + "\n".join(summary)
    )


def rule_ids(exercise: str) -> list[str]:
    rules = load_exercise(exercise, load_settings().exercises_dir)
    return [c["id"] for c in rules.form_checks]


def table2(data: dict, meta: dict) -> tuple[str, dict]:
    a, b = (meta["backends"][n]["pose"] for n in BACKENDS)
    lines = [
        f"| Exercise | Rule | Aligned reps | Agree | Agreement | Both fired | Only {a} "
        f"| Only {b} | Neither | Pairs with different view | Note |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    unaligned_lines = [
        f"| Exercise | Reps {a} | Reps {b} | Aligned pairs | Only {a} | Only {b} "
        f"| Pairs counted by one backend only |",
        "|---|---|---|---|---|---|---|",
    ]
    agreement: dict = {}
    for exercise in EXERCISES:
        pairs = []
        n_a = n_b = only_a = only_b = 0
        for rel, ex, _ in VIDEOS:
            if ex != exercise:
                continue
            stem = _stem(rel)
            ra = data[BACKENDS[0]][stem]["session"]["reps"]
            rb = data[BACKENDS[1]][stem]["session"]["reps"]
            p, oa, ob = align(ra, rb)
            pairs += p
            n_a, n_b = n_a + len(ra), n_b + len(rb)
            only_a, only_b = only_a + len(oa), only_b + len(ob)
        counted_diff = sum(x["counted"] != y["counted"] for x, y in pairs)
        unaligned_lines.append(
            f"| {exercise} | {n_a} | {n_b} | {len(pairs)} | {only_a} | {only_b} | {counted_diff} |"
        )
        view_diff = sum(x["view"] != y["view"] for x, y in pairs)
        for rid in rule_ids(exercise):
            fa = [rid in x["flags"] for x, _ in pairs]
            fb = [rid in y["flags"] for _, y in pairs]
            both = sum(x and y for x, y in zip(fa, fb, strict=True))
            neither = sum(not x and not y for x, y in zip(fa, fb, strict=True))
            oa = sum(x and not y for x, y in zip(fa, fb, strict=True))
            ob = sum(y and not x for x, y in zip(fa, fb, strict=True))
            n = len(pairs)
            rate = (both + neither) / n if n else None
            agreement[(exercise, rid)] = (rate, n)
            note = "sample too small (n<20)" if n < SMALL_N else ""
            lines.append(
                f"| {exercise} | {rid} | {n} | {both + neither} | "
                f"{'TBD' if rate is None else f'{rate:.0%}'} | {both} | {oa} | {ob} | {neither} "
                f"| {view_diff} | {note} |"
            )
    return "\n".join(lines) + "\n\nUnaligned reps:\n\n" + "\n".join(unaligned_lines), agreement


def _group_range(data: dict, name: str, groups: tuple[str, ...]) -> tuple[float, float, int]:
    meds = [
        data[name][_stem(rel)]["ratios"].get("median")
        for rel, _, filmed in VIDEOS
        if filmed in groups
    ]
    meds = [m for m in meds if m is not None]
    return (min(meds), max(meds), len(meds)) if meds else (None, None, 0)


def table3(data: dict, meta: dict) -> tuple[str, dict]:
    per_video = [
        "| Video | Filmed | "
        + " | ".join(
            f"{meta['backends'][n]['pose']} median (p10–p90), valid/frames" for n in BACKENDS
        )
        + " |",
        "|---|---|" + "---|" * len(BACKENDS),
    ]
    for rel, _, filmed in VIDEOS:
        cells = []
        for n in BACKENDS:
            r = data[n][_stem(rel)]["ratios"]
            cells.append(
                f"{_fmt(r.get('median'))} ({_fmt(r.get('p10'))}–{_fmt(r.get('p90'))}), "
                f"{r['n_valid']}/{r['n_frames']}"
            )
        per_video.append(f"| {_short(rel)} | {filmed} | " + " | ".join(cells) + " |")

    groups = (
        ("front", ("front",)),
        ("not front", ("34", "side")),
        ("34", ("34",)),
        ("side", ("side",)),
    )
    summary = [
        "| Group (per-video medians) | "
        + " | ".join(f"{meta['backends'][n]['pose']} min–max (videos)" for n in BACKENDS)
        + " |",
        "|---|" + "---|" * len(BACKENDS),
    ]
    ranges: dict = {}
    for gname, gs in groups:
        cells = []
        for n in BACKENDS:
            lo, hi, k = _group_range(data, n, gs)
            ranges[(n, gname)] = (lo, hi)
            cells.append(f"{_fmt(lo)}–{_fmt(hi)} ({k})")
        summary.append(f"| {gname} | " + " | ".join(cells) + " |")

    mp = BACKENDS[0]
    proposal = {}
    f_lo, _ = ranges[(mp, "front")]
    _, nf_hi = ranges[(mp, "not front")]
    if f_lo is not None and nf_hi is not None and nf_hi < f_lo:
        proposal["front_min"] = (round((f_lo + nf_hi) / 2, 2), "calibrated")
    else:
        proposal["front_min"] = (None, "proposed (front and not-front overlap)")
    _, s_hi = ranges[(mp, "side")]
    t_lo, _ = ranges[(mp, "34")]
    # 每支影片 MediaPipe 中位數／MoveNet 中位數，取中位數：兩個後端比值的整體比例
    factors = [
        data[mp][_stem(rel)]["ratios"]["median"] / data[BACKENDS[1]][_stem(rel)]["ratios"]["median"]
        for rel, _, _ in VIDEOS
        if data[mp][_stem(rel)]["ratios"].get("median")
        and data[BACKENDS[1]][_stem(rel)]["ratios"].get("median")
    ]
    factor = float(np.median(factors)) if factors else None
    if s_hi is not None and t_lo is not None and s_hi < t_lo:
        proposal["side_max"] = (round((s_hi + t_lo) / 2, 2), "calibrated")
    elif factor is not None:
        base_side = DEFAULT_VIEW_THRESHOLDS.side_max
        proposal["side_max"] = (
            round(base_side * factor, 2),
            f"proposed (side and 3/4 overlap; MoveNet's proposed {base_side} × {factor:.2f})",
        )
    else:
        proposal["side_max"] = (None, "proposed (side and 3/4 overlap)")
    text = (
        "Per video (shoulder width / torso length, original-frame pixels):\n\n"
        + "\n".join(per_video)
        + "\n\nBy filming angle (from docs/standards/SOURCES.md):\n\n"
        + "\n".join(summary)
        + f"\n\nMedian per-video ratio {mp} / {BACKENDS[1]}: {_fmt(factor, 2)}"
        + "\n\nProposed MediaPipe thresholds (midpoint between the two groups when they do not overlap):\n\n"
        + "| Threshold | Value | Status |\n|---|---|---|\n"
        + "\n".join(f"| {k} | {_fmt(v, 2)} | {st} |" for k, (v, st) in proposal.items())
    )
    return text, proposal


def conclusion(within: int, agreement: dict) -> str:
    curl = [(rid, rate, n) for (ex, rid), (rate, n) in agreement.items() if ex == "bicep_curl"]
    rates = [rate for _, rate, _ in curl if rate is not None]
    min_rate = min(rates) if len(rates) == len(curl) and rates else None
    small = [rid for rid, _, n in curl if n < SMALL_N]
    ok_counts = within >= MIN_VIDEOS_WITHIN
    ok_rules = min_rate is not None and min_rate >= MIN_CURL_AGREEMENT
    lines = [
        f"- Videos whose counted reps differ by at most {MAX_REP_DIFF}: **{within}/9** "
        f"(gate: at least {MIN_VIDEOS_WITHIN}) → {'pass' if ok_counts else 'FAIL'}",
        f"- Lowest agreement across the 4 bicep curl rules: **{_fmt(min_rate, 2) if min_rate is None else f'{min_rate:.0%}'}** "
        f"(gate: each at least {MIN_CURL_AGREEMENT:.0%}) → {'pass' if ok_rules else 'FAIL'}"
        + (f"; sample too small for: {', '.join(small)}" if small else ""),
        f"- Gate result: **{'keep mediapipe as the default' if ok_counts and ok_rules else 'gate not met (see the fix list below)'}**",
    ]
    return "\n".join(lines)


def render(data: dict, meta: dict, truth: dict | None = None) -> str:
    truth = truth or {}
    t1, within = table1(data, meta, truth)
    t2, agreement = table2(data, meta)
    t3, _ = table3(data, meta)
    v = meta["versions"]
    setup = [
        "| Item | Value |",
        "|---|---|",
        f"| date | {meta['date']} |",
        f"| machine | {meta['machine']} |",
        f"| commit | `{meta['commit']}` |",
        f"| versions | Python {v['python']}, mediapipe {v['mediapipe']}, onnxruntime {v['onnxruntime']}, opencv {v['opencv']} |",
    ]
    for n in BACKENDS:
        bm = meta["backends"][n]
        setup.append(
            f"| {n} | `{bm['pose']}`, model file `{bm['model_file']}` "
            f"(sha256 `{bm['model_sha256_12']}…`), conf_min for the ratio {bm['conf_min_for_ratio']}, "
            f"view thresholds in use front_min {bm['view_thresholds']['front_min']} / "
            f"side_max {bm['view_thresholds']['side_max']} |"
        )
    setup.append(f"| rep alignment | one-to-one by time IoU ≥ {meta['iou_min']} (proposed) |")
    return "\n\n".join(
        [
            "### Run",
            "\n".join(setup),
            "### Table 1: counts per video",
            "AI truth: rep counts judged by Claude from thumbnail sheets (`truth_counts.csv`, "
            "`truth_reps.csv`); the Boss decided not to have them checked by a person. "
            "They are not human labels.",
            t1,
            "### Table 1b: counts against the AI-judged truth",
            table_truth(data, meta, truth),
            "### Table 2: rule agreement on the same rep",
            t2,
            "### Table 3: shoulder/torso ratio and view thresholds",
            t3,
            "### Gate (pre-registered)",
            conclusion(within, agreement),
        ]
    )


# ---- 固定測試片 ----


def fixed_clip(base: Settings) -> str:
    raw = os.environ.get("GC_FIXED_CLIP")
    if not raw or not Path(raw).expanduser().is_file():
        return "SKIPPED: fixed clip not found"
    clip = Path(raw).expanduser()
    out = []
    for name in BACKENDS:
        r = run_one(clip, "bicep_curl", name, base)
        s = r["session"]
        reps = ", ".join(
            f"#{x['rep']} {x['t_start']:.1f}–{x['t_end']:.1f}s "
            + ("counted" if x["counted"] else f"rejected({x['reject_reason']})")
            for x in s["reps"]
        )
        out.append(
            f"fixed clip {s['model']['pose']}: counted={s['summary']['reps_counted']} "
            f"rejected={s['summary']['reps_rejected']} view={s['summary']['dominant_view']} | {reps}"
        )
    return "\n".join(out)


# ---- 重跑核對 ----

_COMPARE_SUMMARY = ("reps_counted", "reps_rejected", "dominant_view", "mean_keypoint_conf")
_COMPARE_REP = (
    "t_start",
    "t_end",
    "counted",
    "reject_reason",
    "view",
    "flags",
    "min_elbow",
    "min_knee",
)


def verify_cache(videos_dir: Path, base: Settings, selected, meta: dict) -> bool:
    ok = True
    for rel, exercise, _ in selected:
        stem = _stem(rel)
        for name in BACKENDS:
            label = meta["backends"][name]["pose"]
            cached = json.loads((RAW / label / f"{stem}.session.json").read_text(encoding="utf-8"))
            fresh = run_one(videos_dir / rel, exercise, name, base)["session"]
            diffs = [
                f"summary.{k}: cache={cached['summary'][k]} now={fresh['summary'][k]}"
                for k in _COMPARE_SUMMARY
                if cached["summary"][k] != fresh["summary"][k]
            ]
            if len(cached["reps"]) != len(fresh["reps"]):
                diffs.append(f"reps: cache={len(cached['reps'])} now={len(fresh['reps'])}")
            else:
                for x, y in zip(cached["reps"], fresh["reps"], strict=True):
                    diffs += [
                        f"rep {x['rep']}.{k}: cache={x[k]} now={y[k]}"
                        for k in _COMPARE_REP
                        if x[k] != y[k]
                    ]
            ok &= not diffs
            s = fresh["summary"]
            print(
                f"verify {label:<16} {_short(rel)}: {'SAME' if not diffs else 'DIFF'} "
                f"(counted={s['reps_counted']} rejected={s['reps_rejected']} "
                f"view={s['dominant_view']} conf={s['mean_keypoint_conf']} reps={len(fresh['reps'])})"
            )
            for d in diffs:
                print(f"    {d}")
    return ok


# ---- RESULT.md ----


def _block(text: str) -> str:
    return f"{BEGIN}\n\n{text}\n\n{END}"


def write_result(text: str) -> None:
    doc = RESULT.read_text(encoding="utf-8")
    i, j = doc.index(BEGIN), doc.index(END) + len(END)
    RESULT.write_text(doc[:i] + _block(text) + doc[j:], encoding="utf-8")


def check_result(text: str) -> bool:
    doc = RESULT.read_text(encoding="utf-8")
    i, j = doc.index(BEGIN), doc.index(END) + len(END)
    return doc[i:j] == _block(text)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--videos", type=Path, default=None, help="GC_VIDEO_DIR（期中測試影片資料夾）")
    ap.add_argument("--from-cache", action="store_true", help="不跑模型，只從 raw/ 算表")
    ap.add_argument("--only", nargs="+", default=None, help="只跑檔名含這些字的影片")
    ap.add_argument(
        "--verify-cache", action="store_true", help="重跑 --only 的影片，和 raw/ 逐項比"
    )
    ap.add_argument("--write", action="store_true", help="把表寫進 RESULT.md 的標記區")
    ap.add_argument("--check", action="store_true", help="表和 RESULT.md 標記區不同 ⇒ 結束碼 1")
    ap.add_argument("--no-fixed-clip", action="store_true", help="不跑 GC_FIXED_CLIP")
    args = ap.parse_args(argv)

    base = load_settings()
    videos_dir = args.videos or base.resolved_video_dir
    selected = [v for v in VIDEOS if not args.only or any(k in v[0] for k in args.only)]
    meta_path = RAW / "run_meta.json"
    try:
        if args.verify_cache:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            return 0 if verify_cache(videos_dir, base, selected, meta) else 1
        if not args.from_cache:
            if args.only:
                raise GCError("--only is for --verify-cache; a full run writes all 9 videos")
            missing = [rel for rel, _, _ in selected if not (videos_dir / rel).is_file()]
            if missing:  # 先擋，再清 raw/：影片資料夾設錯時不會把快取清掉
                raise GCError(
                    f"test video not found: {videos_dir / missing[0]} "
                    f"({len(missing)} missing; set --videos or GC_VIDEO_DIR)"
                )
            if RAW.exists():
                shutil.rmtree(RAW)
            meta = run_all(videos_dir, base, selected)
            RAW.mkdir(parents=True, exist_ok=True)
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = render(load_cache(meta), meta, load_truth())
        print(text)
        if not args.no_fixed_clip:
            print()
            print(fixed_clip(base))
    except GCError as e:
        print(f"GCError: {e}", file=sys.stderr)
        return 2
    if args.write:
        write_result(text)
        print(f"\nwrote {RESULT.relative_to(REPO_ROOT)}")
    if args.check:
        same = check_result(text)
        print(f"\ncheck RESULT.md: {'SAME' if same else 'DIFF'}")
        return 0 if same else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
