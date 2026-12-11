"""X2：只靠規則判斷「這支影片做得好不好」有多準（P／R／F1，壞＝正類）。

    uv run python experiments/X2_rule_baseline/run.py [--x0 <X0 輸出>] [--cache-dir <快取>]

只讀 X0（ROY-609）的 manifest.csv 和關鍵點快取，不載入姿勢模型；快取裡沒有的影片記成
no_cache，不重算。重播期中的計次與規則（groundedcoach.counting），門檻只用 train 受試者校正，
P／R／F1 只報 test 受試者。輸出：results.json（數字）、RESULT.md 兩個標記之間的表、
各動作的 calibration.json。做法與怎麼看：見同資料夾 RESULT.md。
結束碼：0 跑完；2 用法或資料錯誤（找不到清單、快取是空的、標記不見）。
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from groundedcoach.config import load_settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import check_triggered, rep_features
from groundedcoach.counting.rules import ExerciseRules
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.errors import GCError
from groundedcoach.exercises import load_plugin
from groundedcoach.schema import FramePose
from groundedcoach.vision.view import classify_view, shoulder_torso_ratio

HERE = Path(__file__).resolve().parent
# 資料集的動作 → 我們的動作外掛；None＝規則還沒做（肩推 D12b、划船 D12c），整列寫 TBD
PLUGIN: dict[str, str | None] = {
    "bicep_curl": "bicep_curl",
    "squat": "squat",
    "shoulder": None,
    "back": None,
}
PENDING = {"shoulder": "等 D12b（肩推規則）", "back": "等 D12c（划船規則）"}
VIEWS = ("front", "side", "diagonal")
MANIFEST_FIELDS = ("subject", "exercise", "quality", "view", "split", "rel")
CACHE_FORMAT = 1  # X0 evalkit/cache.py 的 FORMAT_VERSION
BAD_SHARE = 0.5  # 計入的下裡 ≥ 一半有任一條規則觸發 ⇒ 這支影片判壞（事先定，不校正）
MIN_PER_CLASS = 5  # 一格 test 的好、壞影片各少於這個數 ⇒ TBD
MIN_TRAIN_REPS = 10  # 一個門檻在 train 能用的下少於這個數 ⇒ 不校正、保留原值
PERCENTILES = tuple(range(0, 101, 5))  # 候選門檻＝train 數值的這些百分位數＋原值
MAX_PASSES = 3
BEGIN = "<!-- X2:BEGIN run.py 產生，不要手改 -->"
END = "<!-- X2:END -->"


@dataclass(frozen=True)
class Video:
    subject: str
    exercise: str
    quality: str
    view: str
    split: str
    rel: str


@dataclass
class Rep:
    view: str  # 這一下的視角，和產品一樣用 classify_view 判
    feats: dict[str, Any]  # rep_features；規則的 feature 名對到這裡的鍵
    diag: dict[str, Any]  # 疑點分析用：shoulder_toggle、shift_raw


@dataclass
class Replayed:
    video: Video
    status: str  # ok／no_cache／duplicate（內容和別支相同，整組排除）
    reps: list[Rep] = field(default_factory=list)  # 只放計入的下


@dataclass(frozen=True)
class Knob:
    """一個可校正的門檻：form_check 的主條件（alt=None）或 or[alt]。"""

    check: str
    alt: int | None
    feature: str
    op: str
    value: float

    @property
    def key(self) -> str:
        return self.check if self.alt is None else f"{self.check}.or[{self.alt}]"


@dataclass
class Batch:
    """一個動作、一邊（train 或 test）的影片與攤平的每一下。"""

    videos: list[Replayed]
    reps: list[Rep]
    rep_video: np.ndarray  # 每一下屬於第幾支影片
    truth: np.ndarray  # 每支影片是不是壞


# ---- 讀 X0 ----
def read_manifest(path: Path) -> list[Video]:
    if not path.is_file():
        raise GCError(f"找不到 X0 的清單 {path}（先跑 ROY-609 的 groundedcoach.evalkit.build）")
    with path.open(newline="", encoding="utf-8") as fh:
        rd = csv.DictReader(fh)
        missing = [k for k in MANIFEST_FIELDS if k not in (rd.fieldnames or [])]
        if missing:
            raise GCError(f"{path} 少欄位 {missing}")
        videos = [Video(**{k: row[k] for k in MANIFEST_FIELDS}) for row in rd]
    seen: dict[str, str] = {}
    for v in videos:
        if v.split not in ("train", "test") or v.quality not in ("good", "bad"):
            raise GCError(f"{path}: {v.rel} 的 split／quality 不認得（{v.split}／{v.quality}）")
        if seen.setdefault(v.subject, v.split) != v.split:
            raise GCError(f"受試者 {v.subject} 同時在 train 和 test（{path}）")
    return sorted(videos, key=lambda v: v.rel)


def fps_tag(max_fps: float | None) -> str:
    return "all" if not max_fps else f"{max_fps:g}"


def _meta(path: Path) -> dict | None:
    try:
        with np.load(path, allow_pickle=False) as z:
            return json.loads(str(z["meta"]))
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
        return None


def _key_ok(meta: dict | None, backend: str, max_fps: float | None) -> bool:
    key = meta.get("key") if isinstance(meta, dict) else None
    return (
        isinstance(key, dict)
        and key.get("format") == CACHE_FORMAT
        and key.get("backend") == backend
        and key.get("max_fps") == max_fps
    )


def index_cache(cache_dir: Path, backend: str, max_fps: float | None) -> dict[str, list[Path]]:
    """影片檔名 → 快取檔（X0 的快取鍵是內容 sha256，檔名記在 meta.video_name）。"""
    out: dict[str, list[Path]] = {}
    for p in sorted((cache_dir / backend).glob(f"*_fps-{fps_tag(max_fps)}.npz")):
        meta = _meta(p)
        if _key_ok(meta, backend, max_fps):
            out.setdefault(str(meta.get("video_name", "")), []).append(p)
    return out


def find_cache(
    v: Video, index: dict[str, list[Path]], root: Path | None, cache_dir: Path, backend: str,
    max_fps: float | None,
) -> Path | None:  # fmt: skip
    """先用檔名找；找不到或同名不只一個、又有給 --root 時，算影片 sha256 直接對快取檔名。"""
    hits = index.get(PurePosixPath(v.rel).name, [])
    if len(hits) == 1:
        return hits[0]
    if root is None or not (root / v.rel).is_file():
        return None
    h = hashlib.sha256()
    with (root / v.rel).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    sha = h.hexdigest()
    p = cache_dir / backend / f"{sha[:24]}_fps-{fps_tag(max_fps)}.npz"
    meta = _meta(p)
    ok = _key_ok(meta, backend, max_fps) and meta["key"].get("video_sha256") == sha
    return p if ok else None


def load_poses(path: Path) -> list[FramePose]:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        kps, fidx, ts = z["keypoints"], z["frame_idx"], z["t_sec"]
    w, h = int(meta["frame_w"]), int(meta["frame_h"])
    return [FramePose(int(fidx[i]), float(ts[i]), kps[i], w, h) for i in range(len(fidx))]


# ---- 重播期中的計次與規則（和 pipeline.analyze_video 同一串函式，只是姿勢來自快取）----
def _diag(window: list[tuple[float, dict]], conf_min: float) -> dict[str, Any]:
    """肩膀可見性有沒有跳（兩肩都看得到／只看得到一邊都出現過）；肩中點水平位移改用像素算。"""
    vis = [
        sum((f.get(f"conf_{s}_shoulder") or 0.0) >= conf_min for s in ("left", "right"))
        for _, f in window
    ]
    xs, tls = [], []
    for _, f in window:
        x, tl = f.get("shoulder_mid_x_norm"), f.get("torso_len")
        if x is not None and tl:
            xs.append(x * tl)
            tls.append(tl)
    raw = (max(xs) - min(xs)) / float(np.median(tls)) if xs else None
    return {"shoulder_toggle": 2 in vis and 1 in vis, "shift_raw": raw}


def replay(
    poses: list[FramePose], exercise: str, rules: ExerciseRules, exercises_dir: Path
) -> list[Rep]:
    conf_min = float(rules.counter["conf_min"])
    counter = RepCounter(rules, "hysteresis")
    ratios: dict[float, float | None] = {}
    events = []
    for pose in poses:
        feats = frame_features(pose, exercise, conf_min, exercises_dir=exercises_dir)
        ratios[pose.t_sec] = shoulder_torso_ratio(
            pose.keypoints, pose.frame_w, pose.frame_h, conf_min
        )
        value, side = counter_feature(feats, rules)
        ev = counter.update(pose.t_sec, value, side, feats)
        if ev is not None:
            events.append(ev)
    reps = []
    for ev in events:
        if not ev.counted:  # 退件的下（partial_range 等）不是動作錯誤，不進判定
            continue
        view, _ = classify_view([ratios.get(t) for t, _ in ev.window])
        feats = rep_features(ev, rules, exercise, exercises_dir=exercises_dir)
        reps.append(Rep(view, feats, _diag(ev.window, conf_min)))
    return reps


def make_batch(items: list[Replayed]) -> Batch:
    ok = [r for r in items if r.status == "ok"]
    reps = [rep for r in ok for rep in r.reps]
    rep_video = np.array([i for i, r in enumerate(ok) for _ in r.reps], dtype=np.int64)
    truth = np.array([r.video.quality == "bad" for r in ok], dtype=bool)
    return Batch(ok, reps, rep_video, truth)


# ---- 判定、門檻 ----
def knobs(rules: ExerciseRules) -> list[Knob]:
    out = []
    for c in rules.form_checks:
        out.append(Knob(c["id"], None, c["feature"], c["op"], float(c["value"])))
        for i, alt in enumerate(c.get("or", [])):
            out.append(Knob(c["id"], i, alt["feature"], alt["op"], float(alt["value"])))
    return out


def with_values(rules: ExerciseRules, th: dict[str, float]) -> list[dict]:
    checks = copy.deepcopy(rules.form_checks)
    for c in checks:
        c["value"] = th[c["id"]]
        for i, alt in enumerate(c.get("or", [])):
            alt["value"] = th[f"{c['id']}.or[{i}]"]
    return checks


def fires(check: dict, reps: list[Rep]) -> np.ndarray:
    """每一下這條規則有沒有觸發；視角不在 required_view 的下不判（和 build_rep_row 一樣）。"""
    views = set(check.get("required_view", []))
    return np.array([r.view in views and check_triggered(check, r.feats) for r in reps], bool)


def predict(rows: list[np.ndarray], batch: Batch) -> np.ndarray:
    """一支影片判壞：至少數到 1 下，且計入的下裡 ≥ BAD_SHARE 有任一條規則觸發。"""
    n = len(batch.videos)
    total = np.bincount(batch.rep_video, minlength=n)
    if not batch.reps or not rows:
        return np.zeros(n, dtype=bool)
    flagged = np.bincount(batch.rep_video, weights=np.any(rows, axis=0), minlength=n)
    return (total > 0) & (flagged >= BAD_SHARE * total)


def _r(x: float | None) -> float | None:
    return None if x is None else round(float(x), 4)


def scores(truth: np.ndarray, pred: np.ndarray) -> dict[str, Any]:
    tp = int(np.sum(truth & pred))
    fp = int(np.sum(~truth & pred))
    fn = int(np.sum(truth & ~pred))
    tn = int(np.sum(~truth & ~pred))
    return {
        "n_good": fp + tn,
        "n_bad": tp + fn,
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": _r(tp / (tp + fp)) if tp + fp else None,
        "recall": _r(tp / (tp + fn)) if tp + fn else None,
        "f1": _r(2 * tp / (2 * tp + fp + fn)) if 2 * tp + fp + fn else None,
    }  # fmt: skip


def _values(knob: Knob, check: dict, reps: list[Rep]) -> tuple[int, list[float]]:
    """(有這個特徵的下數, 攤平後的有限數值)；序列特徵（例 hip_shoulder_rise_ratio）攤平。"""
    views = set(check.get("required_view", []))
    n, out = 0, []
    for r in reps:
        v = r.feats.get(knob.feature)
        if r.view not in views or v is None or v == []:
            continue
        n += 1
        out += [x for _, x in v] if isinstance(v, list) else [v]
    return n, [float(x) for x in out if x is not None and np.isfinite(x)]


def calibrate(rules: ExerciseRules, train: Batch) -> tuple[dict[str, float], list[dict]]:
    """座標上升：每次只動一個門檻，取 train 影片層級 F1 最高的候選；同分取離原值近的、再取小的。"""
    ks = knobs(rules)
    th = {k.key: k.value for k in ks}
    by_id = {c["id"]: c for c in rules.form_checks}
    both = bool(train.truth.any()) and not bool(train.truth.all())
    cands: dict[str, list[float]] = {}
    report = []
    for k in ks:
        n, vals = _values(k, by_id[k.check], train.reps)
        reason = None
        if not both:
            reason = "train 只有一種標籤"
        elif n < MIN_TRAIN_REPS:
            reason = f"train 只有 {n} 下有這個特徵（< {MIN_TRAIN_REPS}）"
        else:
            grid = {round(float(q), 4) for q in np.percentile(vals, PERCENTILES)}
            cands[k.key] = sorted(grid | {k.value})
        report.append({"key": k.key, "n_train_reps": n, "skipped": reason})

    def row_at(k: Knob, value: float) -> np.ndarray:
        """只把 k 換成 value 時，k 所屬那條規則每一下的觸發。"""
        checks = with_values(rules, {**th, k.key: value})
        return fires(next(x for x in checks if x["id"] == k.check), train.reps)

    def f1(rows: dict[str, np.ndarray]) -> float:
        return scores(train.truth, predict(list(rows.values()), train))["f1"] or 0.0

    rows = {c["id"]: fires(c, train.reps) for c in with_values(rules, th)}
    for _ in range(MAX_PASSES):
        changed = False
        for k in (k for k in ks if k.key in cands):
            tried = [(c, row_at(k, c)) for c in cands[k.key]]
            _, c, row = max(
                ((f1({**rows, k.check: row}), -abs(c - k.value), -c), c, row) for c, row in tried
            )
            if c != th[k.key]:
                th[k.key], rows[k.check], changed = c, row, True
        if not changed:
            break
    # 怎麼調 train F1 都一樣的門檻：資料沒有提供資訊，不算校正，回原值（F1 不變）
    for k in (k for k in ks if k.key in cands):
        if len({f1({**rows, k.check: row_at(k, c)}) for c in cands[k.key]}) == 1:
            th[k.key] = k.value
            rows[k.check] = row_at(k, k.value)
            next(r for r in report if r["key"] == k.key)["skipped"] = "train 上怎麼調 F1 都一樣"
    for item, k in zip(report, ks, strict=True):
        item.update(feature=k.feature, op=k.op, before=k.value, after=th[k.key])
        item["calibrated"] = item["skipped"] is None
    return th, report


def evaluate(batch: Batch, checks: list[dict]) -> dict[str, Any]:
    rows = [fires(c, batch.reps) for c in checks]
    pred = predict(rows, batch)
    cells = {}
    for view in (*VIEWS, "all"):
        keep = np.array([view == "all" or r.video.view == view for r in batch.videos], bool)
        s = scores(batch.truth[keep], pred[keep])
        s["no_reps"] = sum(1 for r, k in zip(batch.videos, keep, strict=True) if k and not r.reps)
        s["tbd"] = s["n_good"] < MIN_PER_CLASS or s["n_bad"] < MIN_PER_CLASS
        nb, ng = s["n_bad"], s["n_good"]
        s["f1_all_bad"] = _r(2 * nb / (2 * nb + ng)) if nb else None  # 全部判壞的 F1（基準線）
        cells[view] = s
    bad_rep = batch.truth[batch.rep_video] if batch.reps else np.zeros(0, bool)
    rates = {}
    for c, row in zip(checks, rows, strict=True):
        views = set(c.get("required_view", []))
        ok = np.array([r.view in views for r in batch.reps], bool)
        rates[c["id"]] = {
            q: {"reps": int(np.sum(ok & m)), "fired": int(np.sum(row & ok & m))}
            for q, m in (("good", ~bad_rep), ("bad", bad_rep))
        }
    return {"cells": cells, "fire_rates": rates}


def or_breakdown(rules: ExerciseRules, batch: Batch) -> dict[str, Any]:
    """原門檻下，有 or 條件的規則是靠哪一個條件觸發的（疑點分析）。"""
    out = {}
    for c in rules.form_checks:
        if not c.get("or"):
            continue
        views = set(c.get("required_view", []))
        main_only = {k: v for k, v in c.items() if k != "or"}
        alts = [{**a, "id": c["id"]} for a in c["or"]]
        # 像素位移只對 shoulder_shift_norm 有意義（_diag 的 shift_raw）
        shift_th = next((a["value"] for a in alts if a["feature"] == "shoulder_shift_norm"), None)
        keys = ("reps", "fired", "main_only", "or_only", "both", "or_only_toggle",
                "or_only_raw_below")  # fmt: skip
        n = {q: dict.fromkeys(keys, 0) for q in ("good", "bad")}
        bad_rep = batch.truth[batch.rep_video] if batch.reps else []
        for r, bad in zip(batch.reps, bad_rep, strict=True):
            if r.view not in views:
                continue
            m = check_triggered(main_only, r.feats)
            a = any(check_triggered(x, r.feats) for x in alts)
            row = n["bad" if bad else "good"]
            row["reps"] += 1
            row["fired"] += m or a
            row["main_only"] += m and not a
            row["both"] += m and a
            if a and not m:
                raw = r.diag["shift_raw"]
                row["or_only"] += 1
                row["or_only_toggle"] += bool(r.diag["shoulder_toggle"])
                row["or_only_raw_below"] += (
                    shift_th is not None and raw is not None and raw <= shift_th
                )
        out[c["id"]] = {"main": f"{c['feature']} {c['op']} {c['value']}", "by_quality": n}
    return out


# ---- 輸出 ----
def _fmt(x: float | None) -> str:
    return "—" if x is None else f"{x:.2f}"


def _cell(s: dict) -> str:
    if s["tbd"]:
        return "TBD | TBD | TBD"
    return f"{_fmt(s['precision'])} | {_fmt(s['recall'])} | {_fmt(s['f1'])}"


def _rate(d: dict) -> str:
    return f"{d['fired']}／{d['reps']}" if d["reps"] else "—"


def render(res: dict) -> str:
    sp = res["split"]
    lines = [
        BEGIN,
        "",
        f"姿勢模型 `{res['pose_backend']}`，max_fps `{fps_tag(res['max_fps'])}`；"
        f"train {len(sp['train'])} 人、test {len(sp['test'])} 人（X0 manifest.csv 的 split）。"
        f"壞＝正類；一支影片計入的下裡 ≥{BAD_SHARE:.0%} 有規則觸發 ⇒ 判壞。"
        f"一格 test 的好、壞影片任一少於 {MIN_PER_CLASS} 支寫 TBD。",
    ]
    for ex, r in res["exercises"].items():
        lines += ["", f"### {ex}", ""]
        if r["status"] != "ok":
            lines.append(f"TBD：{r['reason']}。")
            continue
        cov = r["coverage"]["test"]
        lines += [
            f"Test videos in manifest {cov['manifest']}: duplicate content excluded "
            f"{cov['excluded_duplicate']}, no cache {cov['no_cache']} (both left out), "
            f"used {cov['cached']}, of which no rep counted {cov['no_reps']} (judged good).",
            "",
            "| 視角 | test 影片（好／壞） | 數不到下數 | 全判壞 F1 | 校正前 P | R | F1 | 校正後 P | R | F1 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        before, after = r["test"]["before"]["cells"], r["test"]["after"]["cells"]
        for view in (*VIEWS, "all"):
            b, a = before[view], after[view]
            name = "全部視角" if view == "all" else view
            lines.append(
                f"| {name} | {b['n_good']}／{b['n_bad']} | {b['no_reps']} | {_fmt(b['f1_all_bad'])} | "
                f"{_cell(b)} | {_cell(a)} |"
            )
        cal = r["calibration"]
        lines += [
            "",
            f"門檻（只用 train 校正；train 全部視角 F1：校正前 {_fmt(cal['train_f1_before'])}"
            f" → 校正後 {_fmt(cal['train_f1_after'])}）：",
            "",
            "| 門檻 | 特徵 | 比較 | 校正前 | 校正後 | train 可用下數 | 備註 |",
            "|---|---|---|---:|---:|---:|---|",
        ]
        for k in cal["knobs"]:
            lines.append(
                f"| {k['key']} | `{k['feature']}` | {k['op']} | {k['before']:g} | {k['after']:g}"
                f" | {k['n_train_reps']} | {k['skipped'] or 'calibrated'} |"
            )
        lines += [
            "",
            "每條規則在 test 的觸發（觸發的下／適用的下）：",
            "",
            "| 規則 | 校正前 好影片 | 校正前 壞影片 | 校正後 好影片 | 校正後 壞影片 |",
            "|---|---:|---:|---:|---:|",
        ]
        rb, ra = r["test"]["before"]["fire_rates"], r["test"]["after"]["fire_rates"]
        for cid in rb:
            lines.append(
                f"| {cid} | {_rate(rb[cid]['good'])} | {_rate(rb[cid]['bad'])} | "
                f"{_rate(ra[cid]['good'])} | {_rate(ra[cid]['bad'])} |"
            )
        for cid, bd in r["or_breakdown"].items():
            lines += [
                "",
                f"`{cid}` 靠哪個條件觸發（原門檻，train＋test 全部計入的下；主條件 `{bd['main']}`）：",
                "",
                "| 影片 | 適用的下 | 觸發 | 只靠主條件 | 只靠或條件 | 兩個都過 | 只靠或、肩膀可見性有跳 | 只靠或、改用像素位移就沒過 |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
            for q, d in bd["by_quality"].items():
                if d["reps"]:
                    lines.append(
                        f"| {q} | {d['reps']} | {d['fired']} | {d['main_only']} | {d['or_only']}"
                        f" | {d['both']} | {d['or_only_toggle']} | {d['or_only_raw_below']} |"
                    )
    lines += ["", f"results.json 的 sha256：`{res['_digest']}`", "", END]
    return "\n".join(lines)


def _markers(path: Path) -> tuple[str, int, int]:
    text = path.read_text(encoding="utf-8")
    i, j = text.find(BEGIN), text.find(END)
    if i < 0 or j < i:
        raise GCError(f"{path} 找不到 {BEGIN} … {END} 標記")
    return text, i, j


def update_result_md(path: Path, block: str) -> None:
    text, i, j = _markers(path)
    path.write_text(text[:i] + block + text[j + len(END) :], encoding="utf-8")


METHOD = "X2 (ROY-610): train-subject video-level F1; see experiments/X2_rule_baseline/RESULT.md"


def _calibrated_part(k: dict, status: str) -> dict:
    """一個門檻（主條件或 or[i]）的校正結果；沒校正就維持原狀態並寫理由。"""
    got: dict[str, Any] = {
        "value": k["after"],
        "value_status": "calibrated" if k["calibrated"] else status,
        "n_train_reps": k["n_train_reps"],
    }
    if not k["calibrated"]:
        got["not_calibrated_reason"] = k["skipped"]
    return got


def calibration_records(
    rules: ExerciseRules, knob_report: list[dict] | None, *, reason: str | None = None
) -> list[dict]:
    """每條規則的 {rule_id, calibrated[, not_calibrated_reason]}，順序同 form_checks。

    格式是 PM 12/11 在 ROY-612 定的：calibrated 是 null，或至少有數字 value 的物件。
    主條件或任一個「或」條件有校正 ⇒ 物件（各部分自己記 value_status）；都沒有 ⇒ null＋理由。
    knob_report 是 None ⇒ 這次整個動作都沒校正，全部 null，理由用 reason。
    """
    by_key = {k["key"]: k for k in knob_report or []}
    out = []
    for c in rules.form_checks:
        keys = [c["id"]] + [f"{c['id']}.or[{i}]" for i in range(len(c.get("or", [])))]
        parts = [by_key.get(k) for k in keys]
        rec: dict[str, Any] = {"rule_id": c["id"], "calibrated": None}
        if not any(p and p["calibrated"] for p in parts):
            reasons = {p["skipped"] for p in parts if p} or {reason or "not run"}
            rec["not_calibrated_reason"] = "; ".join(sorted(reasons))
            out.append(rec)
            continue
        main = _calibrated_part(parts[0], c["value_status"])
        if c.get("or"):
            main["or"] = [
                {"feature": alt["feature"], "op": alt["op"], "proposed_value": alt["value"],
                 **_calibrated_part(k, c["value_status"])}
                for alt, k in zip(c["or"], parts[1:], strict=True)
            ]  # fmt: skip
        rec["calibrated"] = {**main, "method": METHOD}
        out.append(rec)
    return out


def load_calibration(path: Path, plugin: str, rules: ExerciseRules) -> dict | None:
    """已有的 calibration.json（D12 票建的）：exercise、rules_version、rule_id 順序、
    proposed_value 都要和 rules.json 對得上，否則 GCError（不要蓋掉別人的檔）。沒有檔 ⇒ None。"""
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise GCError(f"{path} 不是合法的 JSON：{e}") from e
    recs = doc.get("rules") if isinstance(doc, dict) else None
    problems = []
    if not isinstance(recs, list):
        problems.append("沒有 rules 陣列")
    else:
        if (doc.get("exercise"), doc.get("rules_version")) != (plugin, rules.rules_version):
            problems.append(
                f"exercise／rules_version 是 {doc.get('exercise')}／{doc.get('rules_version')}，"
                f"rules.json 是 {plugin}／{rules.rules_version}"
            )
        ids = [r.get("rule_id") if isinstance(r, dict) else None for r in recs]
        if ids != [c["id"] for c in rules.form_checks]:
            problems.append(f"rule_id 順序 {ids} 和 form_checks 不同")
        else:
            problems += [
                f"{c['id']} 的 proposed_value {r.get('proposed_value')} ≠ rules.json 的 {c['value']}"
                for r, c in zip(recs, rules.form_checks, strict=True)
                if r.get("proposed_value") != c["value"]
            ]
    if problems:
        raise GCError(f"{path} 和 rules.json 對不上：" + "；".join(problems))
    return doc


def write_calibration(path: Path, plugin: str, rules: ExerciseRules, records: list[dict]) -> None:
    """已有的檔只換每條的 calibrated（和 not_calibrated_reason），其他鍵原樣留著；沒有檔就新建。"""
    doc = load_calibration(path, plugin, rules) or {
        "exercise": plugin,
        "rules_version": rules.rules_version,
        "rules": [
            {"rule_id": c["id"], "proposed_value": c["value"], "calibrated": None}
            for c in rules.form_checks
        ],
    }
    for rec, new in zip(doc["rules"], records, strict=True):
        rec.pop("not_calibrated_reason", None)
        rec.update(new)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    p.add_argument("--x0", help="X0 的輸出資料夾（manifest.csv）；預設 $GC_RUNS_DIR/x0_mendeley")
    p.add_argument("--cache-dir", help="X0 的關鍵點快取；預設 <x0>/pose_cache")
    p.add_argument("--root", help="資料集資料夾；只在用檔名找不到快取時拿來算 sha256")
    p.add_argument("--pose-backend", help="快取的姿勢模型名；預設讀 <x0>/summary.json")
    p.add_argument("--exercises", default=",".join(PLUGIN), help="逗號分隔，預設全部四個")
    p.add_argument("--exercises-dir", help="動作外掛與 calibration.json；預設 GC_EXERCISES_DIR")
    p.add_argument("--results", default=str(HERE / "results.json"))
    p.add_argument("--result-md", default=str(HERE / "RESULT.md"))
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = load_settings()
    x0 = Path(args.x0).expanduser() if args.x0 else settings.runs_dir / "x0_mendeley"
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else x0 / "pose_cache"
    root = Path(args.root).expanduser() if args.root else None
    ex_dir = Path(args.exercises_dir).expanduser() if args.exercises_dir else settings.exercises_dir
    try:
        summary_path = x0 / "summary.json"
        if not summary_path.is_file():
            raise GCError(
                f"找不到 X0 的 {summary_path}（先跑 ROY-609 的 groundedcoach.evalkit.build）"
            )
        summary = json.loads(summary_path.read_text("utf-8"))
        dup_groups = summary.get("duplicate_content")
        if not isinstance(dup_groups, list):
            raise GCError(
                f"{summary_path} 沒有 duplicate_content：X0 輸出太舊，請用 ROY-609 571f6f2 之後的版本重跑"
            )
        # PM 12/11（ROY-609）：內容逐位元相同、標籤矛盾的影片整組排除，不進計次也不進 X2
        duplicates = {rel for group in dup_groups for rel in group}
        backend = args.pose_backend or summary.get("pose_backend") or "movenet_thunder"
        max_fps = summary.get("max_fps")
        exercises = [e.strip() for e in args.exercises.split(",") if e.strip()]
        unknown = [e for e in exercises if e not in PLUGIN]
        if unknown or not exercises:
            raise GCError(f"--exercises 不認得 {unknown}；可用 {','.join(PLUGIN)}")
        videos = read_manifest(x0 / "manifest.csv")
        index = index_cache(cache_dir, backend, max_fps)
        if not index and root is None:
            raise GCError(f"{cache_dir / backend} 沒有 fps-{fps_tag(max_fps)} 的快取")
        _markers(Path(args.result_md))  # 先確認標記在，不要算完才失敗
        rules_by_ex = {e: load_plugin(PLUGIN[e], ex_dir).rules for e in exercises if PLUGIN[e]}
        for e, rules in rules_by_ex.items():  # 先驗已有的 calibration.json，不要算完才發現對不上
            load_calibration(ex_dir / PLUGIN[e] / "calibration.json", PLUGIN[e], rules)
    except (GCError, OSError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    split = {v.subject: v.split for v in videos}
    res: dict[str, Any] = {
        "pose_backend": backend,
        "max_fps": max_fps,
        "bad_share": BAD_SHARE,
        "min_per_class": MIN_PER_CLASS,
        "split": {
            s: sorted({k for k, v in split.items() if v == s}, key=int) for s in ("train", "test")
        },
        "exercises": {},
    }
    calibrations: dict[str, list[dict]] = {}  # 外掛名 → 每條規則的紀錄；每次都寫，舊值不殘留
    rules_by_ex_plugin = {PLUGIN[e]: r for e, r in rules_by_ex.items()}
    for ex in exercises:
        plugin = PLUGIN[ex]
        if plugin is None:
            res["exercises"][ex] = {"status": "pending", "reason": PENDING[ex]}
            continue
        rules = rules_by_ex[ex]
        sides: dict[str, list[Replayed]] = {"train": [], "test": []}
        for v in (v for v in videos if v.exercise == ex):
            if v.rel in duplicates:
                sides[v.split].append(Replayed(v, "duplicate"))
                continue
            path = find_cache(v, index, root, cache_dir, backend, max_fps)
            try:
                poses = load_poses(path) if path is not None else None
            except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
                poses = None  # 快取檔壞了：當成沒有快取，不重算
            if poses is None:
                sides[v.split].append(Replayed(v, "no_cache"))
                continue
            sides[v.split].append(Replayed(v, "ok", replay(poses, plugin, rules, ex_dir)))
        train, test = make_batch(sides["train"]), make_batch(sides["test"])
        if not train.videos or not test.videos:
            reason = "no usable train or test video in this run"
            res["exercises"][ex] = {"status": "no_data", "reason": reason}
            calibrations[plugin] = calibration_records(rules, None, reason=reason)
            continue
        th, knob_report = calibrate(rules, train)
        before = with_values(rules, {k.key: k.value for k in knobs(rules)})
        after = with_values(rules, th)
        cov = {
            s: {
                "manifest": len(sides[s]),
                "cached": len(b.videos),
                "excluded_duplicate": sum(r.status == "duplicate" for r in sides[s]),
                "no_cache": sum(r.status == "no_cache" for r in sides[s]),
                "no_reps": sum(1 for r in b.videos if not r.reps),
                "reps": len(b.reps),
            }
            for s, b in (("train", train), ("test", test))
        }
        both = make_batch(sides["train"] + sides["test"])
        r = {
            "status": "ok",
            "rules_version": rules.rules_version,
            "coverage": cov,
            "calibration": {
                "train_f1_before": evaluate(train, before)["cells"]["all"]["f1"],
                "train_f1_after": evaluate(train, after)["cells"]["all"]["f1"],
                "knobs": knob_report,
            },
            "test": {"before": evaluate(test, before), "after": evaluate(test, after)},
            "or_breakdown": or_breakdown(rules, both),
        }
        res["exercises"][ex] = r
        calibrations[plugin] = calibration_records(rules, knob_report)

    body = _dump(res)
    res["_digest"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
    Path(args.results).write_text(body, encoding="utf-8")
    update_result_md(Path(args.result_md), render(res))
    for plugin, records in calibrations.items():
        write_calibration(
            ex_dir / plugin / "calibration.json", plugin, rules_by_ex_plugin[plugin], records
        )
    for ex, r in res["exercises"].items():
        if r["status"] != "ok":
            print(f"x2: {ex} TBD（{r['reason']}）")
            continue
        b, a = r["test"]["before"]["cells"]["all"], r["test"]["after"]["cells"]["all"]
        print(
            f"x2: {ex} test 全部視角 n={b['n_good'] + b['n_bad']} "
            f"F1 校正前={_fmt(b['f1'])} 校正後={_fmt(a['f1'])}"
        )
    print(f"x2: digest={res['_digest']} calibration={','.join(calibrations) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
