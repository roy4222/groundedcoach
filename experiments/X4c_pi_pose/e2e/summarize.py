"""X4c step 2 (ROY-668): raw files of one run_e2e.sh run → the Markdown tables in RESULT.md.

  uv run python experiments/X4c_pi_pose/e2e/summarize.py experiments/X4c_pi_pose/e2e/raw/<stamp>

Reads <stamp>.upload.csv, .upload.proc.jsonl, .videos.txt and .live.csv (whichever exist) and
prints the upload-path table, the live-load table and the rule checks (RESULT.md Setup, step 2).
A run_soak.sh stamp (<stamp>.soak.csv, .soak_jobs.csv, .soak.videos.txt) prints the soak tables and
rule 6; a res720.sh stamp (<stamp>.res720.csv, .res720.proc.jsonl, .res720.videos.txt) prints the
720p table and rule 7.
Nothing is estimated: a cell that the raw files do not have is TBD.
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ORDER = [
    "mediapipe:heavy",
    "mediapipe:full",
    "movenet:thunder",
    "mediapipe:lite",
    "movenet:lightning",
]
NAMES = {
    "mediapipe:heavy": "MediaPipe heavy",
    "mediapipe:full": "MediaPipe full",
    "movenet:thunder": "MoveNet Thunder",
    "mediapipe:lite": "MediaPipe lite (ref)",
    "movenet:lightning": "MoveNet Lightning (ref)",
}
REQUIRED = ORDER[:3]
UPLOAD_BUDGET_S = 90.0
FRAMES_60S = 1800  # 60 s at 30 fps
LIVE_MAX_DROP_PCT = 1.0
LIVE_MIN_FPS_RATIO = 0.98
LIVE_MIN_FRAMES_PER_REP = 15
TBD = "TBD"


def num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def videos(prefix: Path, kind: str = "") -> dict[str, dict]:
    p = prefix.with_name(prefix.name + kind + ".videos.txt")
    out = {}
    if p.exists():
        for line in p.read_text().splitlines():
            kv = dict(part.split("=", 1) for part in line.split() if "=" in part)
            if "label" in kv:
                out[kv["label"]] = kv
    return out


def upload_rows(prefix: Path) -> list[dict]:
    p = prefix.with_name(prefix.name + ".upload.csv")
    if not p.exists():
        return []
    rows = list(csv.DictReader(p.open()))
    proc_p = prefix.with_name(prefix.name + ".upload.proc.jsonl")
    procs = (
        [json.loads(x) for x in proc_p.read_text().splitlines() if x.strip()]
        if proc_p.exists()
        else []
    )
    for i, r in enumerate(rows):  # proc.jsonl has one line per CSV row, same order
        pr = procs[i] if i < len(procs) else {}
        r["spec"] = f"{r['backend']}:{r['variant']}"
        r["cores_req"] = pr.get("cores", TBD)
        r["wall_s"] = (pr.get("stats") or {}).get("wall_s", TBD)
        r["loadavg_before"] = pr.get("loadavg_before", TBD)
        r["throttled_before"] = pr.get("throttled_before", TBD)
        fps = num(r["e2e_fps"])
        r["est_60s"] = round(FRAMES_60S / fps, 1) if fps else TBD
    return rows


def live_rows(prefix: Path) -> list[dict]:
    p = prefix.with_name(prefix.name + ".live.csv")
    if not p.exists():
        return []
    rows = list(csv.DictReader(p.open()))
    for r in rows:
        r["spec"] = f"{r['backend']}:{r['variant']}"
    return rows


def holds(r: dict) -> tuple[bool | None, str]:
    """Rule 2 for one live row → (holds?, why)."""
    drop, fps, feed = num(r["drop_pct"]), num(r["processed_fps"]), num(r["feed_fps"])
    if drop is None or fps is None or feed is None or r.get("status") != "ok":
        return None, "not measured"
    why = []
    if drop > LIVE_MAX_DROP_PCT:
        why.append(f"drop {drop:g} % > {LIVE_MAX_DROP_PCT:g} %")
    if fps < LIVE_MIN_FPS_RATIO * feed:
        why.append(f"{fps:g} fps < {LIVE_MIN_FPS_RATIO * feed:g}")
    mfr = num(r["min_frames_per_rep"])
    if mfr is not None and mfr < LIVE_MIN_FRAMES_PER_REP:
        why.append(f"min frames/rep {mfr:g} < {LIVE_MIN_FRAMES_PER_REP}")
    return (not why), ("; ".join(why) if why else "ok")


def order_key(r: dict) -> tuple:
    spec = r["spec"]
    return (ORDER.index(spec) if spec in ORDER else 99,)


def clip(v: dict) -> str:
    """Alias line of a clip: resolution, fps, frames, length, sha256 (never the path)."""
    return (
        f"{v.get('width', TBD)}x{v.get('height', TBD)}, {v.get('fps', TBD)} fps, "
        f"{v.get('frames', TBD)} frames, {v.get('duration_s', TBD)} s, sha256 `{v.get('sha256', TBD)}`"
    )


def print_upload(rows: list[dict], vids: dict) -> None:
    for label in dict.fromkeys(r["video"] for r in rows):
        v = vids.get(label, {})
        print(f"\n#### Upload path — `{label}` — {clip(v)}\n")
        print("| model | cores | threads | e2e fps | pose ms p50 | pose ms p95 | CPU % | RSS MB | "
              "process wall s | est. 60 s clip @ 30 fps (s) | temp °C before → after | "
              "get_throttled before → after | loadavg before |")  # fmt: skip
        print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|")
        sel = sorted(
            (r for r in rows if r["video"] == label), key=lambda r: (r["cores_req"], order_key(r))
        )
        for r in sel:
            print(f"| {NAMES.get(r['spec'], r['spec'])} | {r['cores_req']} | {r['threads']} | {r['e2e_fps']} | "
                  f"{r['pose_ms_p50']} | {r['pose_ms_p95']} | {r['cpu_pct']} | {r['rss_mb']} | {r['wall_s']} | "
                  f"{r['est_60s']} | {r['temp_before']} → {r['temp_after']} | "
                  f"{r['throttled_before']} → {r['throttled']} | {r['loadavg_before']} |")  # fmt: skip


def print_live(rows: list[dict], vids: dict) -> None:
    for label in dict.fromkeys(r["video"] for r in rows):
        v = vids.get(label, {})
        first = next(r for r in rows if r["video"] == label)
        print(
            f"\n#### Live load — `{label}` — {clip(v)}; fed at {first['feed_fps']} fps "
            f"for {first['seconds']} s\n"
        )
        print("| model | cores | offered | processed | dropped (%) | processed fps | latency ms p50 / p95 | "
              "pose ms p50 / p95 | process CPU % | machine idle % (idle cores of 4) | RSS MB | "
              "temp °C before → after | get_throttled before → after | reps | frames/rep min / median | "
              "feeder max lag ms | holds (rule 2) |")  # fmt: skip
        print("|---|---:|---:|---:|---:|---:|---|---|---:|---|---:|---|---|---:|---|---:|---|")
        sel = sorted(
            (r for r in rows if r["video"] == label), key=lambda r: (r["cores"], order_key(r))
        )
        for r in sel:
            ok, why = holds(r)
            mark = TBD if ok is None else ("yes" if ok else f"no ({why})")
            print(f"| {NAMES.get(r['spec'], r['spec'])} | {r['cores']} | {r['offered']} | {r['processed']} | "
                  f"{r['dropped']} ({r['drop_pct']}) | {r['processed_fps']} | {r['lat_ms_p50']} / {r['lat_ms_p95']} | "
                  f"{r['pose_ms_p50']} / {r['pose_ms_p95']} | {r['proc_cpu_pct']} | {r['sys_idle_pct']} ({r['idle_cores']}) | "
                  f"{r['rss_peak_mb']} | {r['temp_before']} → {r['temp_after']} | "
                  f"{r['throttled_before']} → {r['throttled_after']} | {r['reps_counted']} | "
                  f"{r['min_frames_per_rep']} / {r['median_frames_per_rep']} | {r['producer_max_lag_ms']} | {mark} |")  # fmt: skip


def print_rules(up: list[dict], live: list[dict], vids: dict | None = None) -> None:
    """A model × cores with a row missing for any video gets TBD, never a verdict."""
    print("\n#### Rule checks\n")
    want = set(vids or {}) | {r["video"] for r in up} | {r["video"] for r in live}
    if up:
        print("Upload (rule 1): 4-core rows, slower video → 1800 ÷ e2e fps.\n")
        print("| model | e2e fps per video (4 cores) | slower | est. 60 s clip (s) | ≤ 90 s? |")
        print("|---|---|---:|---:|---|")
        for spec in ORDER:
            sel = [r for r in up if r["spec"] == spec and str(r["cores_req"]) == "4"]
            fps = {r["video"]: num(r["e2e_fps"]) for r in sel}
            missing = sorted(want - set(fps))
            if not fps or None in fps.values() or missing:
                note = f"TBD (no row: {', '.join(missing)})" if missing else TBD
                print(f"| {NAMES[spec]} | {note} | TBD | TBD | TBD |")
                continue
            slow = min(fps.values())
            est = FRAMES_60S / slow
            per = ", ".join(f"{k} {v:g}" for k, v in fps.items())
            print(
                f"| {NAMES[spec]} | {per} | {slow:g} | {est:.1f} | {'yes' if est <= UPLOAD_BUDGET_S else 'no'} |"
            )
    if live:
        print("\nLive (rule 2): holds on both videos?\n")
        print("| model | cores | holds on every video |")
        print("|---|---:|---|")
        for spec in ORDER:
            for cores in sorted({r["cores"] for r in live}):
                sel = [r for r in live if r["spec"] == spec and r["cores"] == cores]
                if not sel:
                    continue
                res = [holds(r) for r in sel]
                missing = sorted(want - {r["video"] for r in sel})
                if missing:
                    verdict = f"TBD (no row: {', '.join(missing)})"
                elif any(ok is None for ok, _ in res):
                    verdict = TBD
                elif all(ok for ok, _ in res):
                    verdict = "yes"
                else:
                    verdict = "no: " + "; ".join(
                        f"{r['video']} {why}"
                        for r, (ok, why) in zip(sel, res, strict=True)
                        if not ok
                    )
                print(f"| {NAMES[spec]} | {cores} | {verdict} |")


# ---- soak (rule 6) and 720p (rule 7) ----

SOAK_MIN_MINUTES = 10.0
RES720_MAX_REP_DIFF = 1


def _read_csv(p: Path) -> list[dict]:
    return list(csv.DictReader(p.open(encoding="utf-8"))) if p.exists() else []


def _stages(text: str) -> dict[str, str]:
    return dict(part.split(":", 1) for part in (text or "").split("|") if ":" in part)


def _median(vals: list[float]) -> float | None:
    vals = sorted(vals)
    if not vals:
        return None
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def soak_verdict(samples: list[dict], jobs: list[dict]) -> tuple[bool | None, str]:
    """Rule 6: every get_throttled sample 0x0, every upload done, >= 10 minutes of uploads."""
    if not samples or not jobs:
        return None, "no samples or no uploads"
    why = []
    bad = sorted({s["throttled"] for s in samples} - {"0x0"})
    if bad:
        why.append(f"get_throttled {', '.join(bad)}")
    failed = [j for j in jobs if j["state"] != "done"]
    if failed:
        why.append(
            f"{len(failed)} upload(s) not done ({failed[0]['state']} {failed[0]['error_code']})"
        )
    end = num(jobs[-1]["end_s"])
    if end is None or end / 60 < SOAK_MIN_MINUTES:
        why.append(f"uploads ran {TBD if end is None else f'{end / 60:.2f}'} min < 10")
    return (not why), "; ".join(why)


def print_soak(prefix: Path) -> bool:
    samples = _read_csv(prefix.with_name(prefix.name + ".soak.csv"))
    jobs = _read_csv(prefix.with_name(prefix.name + ".soak_jobs.csv"))
    if not samples and not jobs:
        return False
    vids = videos(prefix, ".soak")
    label, v = next(iter(vids.items()), (TBD, {}))
    end = num(jobs[-1]["end_s"]) if jobs else None
    print(f"\n#### Soak — `{label}` — {clip(v)}; uploaded back to back through the local API "
          f"for {TBD if end is None else f'{end / 60:.2f}'} min, a sample every 30 s\n")  # fmt: skip
    models = sorted({j["report_model"] for j in jobs})
    stubs = sorted({j["stub_calls"] for j in jobs})
    print(f"Not real in this run: report `meta.model` = {', '.join(models)} in every upload "
          f"(`null` = the fallback wrote the report: no OpenRouter key on the Pi); tool calls "
          f"marked stub: {', '.join(stubs)}. The table is about heat and throttling, not latency.\n")  # fmt: skip
    temps = [t for t in (num(s["temp_c"]) for s in samples) if t is not None]
    cpu = [c for c in (num(s["backend_cpu_pct"]) for s in samples) if c is not None]
    rss = [r for r in (num(s["backend_rss_mb"]) for s in samples) if r is not None]
    idle = [i for i in (num(s["machine_idle_pct"]) for s in samples) if i is not None]
    ok, why = soak_verdict(samples, jobs)
    print("| uploads | done | not done | samples | temp °C min / max | get_throttled seen | "
          "backend CPU % median (min–max) | backend RSS MB max | machine idle % median | holds (rule 6) |")  # fmt: skip
    print("|---:|---:|---:|---:|---|---|---|---:|---:|---|")
    done = sum(j["state"] == "done" for j in jobs)
    print(f"| {len(jobs)} | {done} | {len(jobs) - done} | {len(samples)} | "
          f"{min(temps, default=TBD)} / {max(temps, default=TBD)} | "
          f"{', '.join(sorted({s['throttled'] for s in samples}))} | "
          f"{_median(cpu) if cpu else TBD} ({min(cpu, default=TBD)}–{max(cpu, default=TBD)}) | "
          f"{max(rss, default=TBD)} | {_median(idle) if idle else TBD} | "
          f"{TBD if ok is None else ('yes' if ok else f'no ({why})')} |")  # fmt: skip
    print(
        "\nEvery sample (`backend CPU %` = CPU seconds of the backend process tree since the "
        "previous sample ÷ 30 s × 100, so 100 = one core; `procs` = processes in that tree):\n"
    )
    print("| t (s) | UTC | temp °C | get_throttled | backend CPU % | backend RSS MB | procs | "
          "machine idle % | loadavg | uploads done | upload running |")  # fmt: skip
    print("|---:|---|---:|---|---:|---:|---:|---:|---|---:|---|")
    for s in samples:
        print(f"| {s['t_s']} | {s['utc']} | {s['temp_c']} | {s['throttled']} | {s['backend_cpu_pct']} | "
              f"{s['backend_rss_mb']} | {s['backend_procs']} | {s['machine_idle_pct']} | {s['loadavg']} | "
              f"{s['jobs_done']} | {s['job_running']} |")  # fmt: skip
    print("\nEvery upload (stage times from the job status; `vision` contains `pose`):\n")
    print("| upload | start s | wall s | state | total ms | vision ms | pose ms | count ms | pose model | "
          "reps | report meta.model | stub calls |")  # fmt: skip
    print("|---:|---:|---:|---|---:|---:|---:|---:|---|---:|---|---|")
    for j in jobs:
        st = _stages(j["stages_ms"])
        print(f"| {j['job']} | {j['start_s']} | {j['wall_s']} | {j['state']} | {j['total_ms']} | "
              f"{st.get('vision', TBD)} | {st.get('pose', TBD)} | {st.get('count', TBD)} | {j['pose']} | "
              f"{j['reps']} | {j['report_model']} | {j['stub_calls']} |")  # fmt: skip
    return True


def res720_verdicts(rows: list[dict], procs: list[dict]) -> list[dict]:
    """Rule 7 per model: |reps 720p − reps original| ≤ 1 and 1800 ÷ e2e fps (720p) ≤ 90 s."""
    by = {(p["backend"], r["video"]): (r, p) for r, p in zip(rows, procs, strict=False)}
    out = []
    for backend in dict.fromkeys(p["backend"] for p in procs):
        orig = next(((r, p) for (b, vid), (r, p) in by.items()
                     if b == backend and not vid.endswith("_720p")), None)  # fmt: skip
        small = next(((r, p) for (b, vid), (r, p) in by.items()
                      if b == backend and vid.endswith("_720p")), None)  # fmt: skip
        rec = {"backend": backend, "ok": None, "why": "missing a row"}
        if orig and small:
            r_o, r_s, fps = (
                num(orig[1].get("reps")),
                num(small[1].get("reps")),
                num(small[0]["e2e_fps"]),
            )
            if None in (r_o, r_s) or not fps:
                rec["why"] = "reps or e2e fps unreadable"
            else:
                est = FRAMES_60S / fps
                diff = int(r_s - r_o)
                why = []
                if abs(diff) > RES720_MAX_REP_DIFF:
                    why.append(f"reps differ by {diff:+d}")
                if est > UPLOAD_BUDGET_S:
                    why.append(f"{est:.1f} s > 90 s")
                rec.update(reps_orig=int(r_o), reps_720p=int(r_s), diff=diff, est=round(est, 1),
                           ok=not why, why="; ".join(why))  # fmt: skip
        out.append(rec)
    return out


def print_res720(prefix: Path) -> bool:
    rows = _read_csv(prefix.with_name(prefix.name + ".res720.csv"))
    pj = prefix.with_name(prefix.name + ".res720.proc.jsonl")
    procs = [json.loads(x) for x in pj.read_text().splitlines() if x.strip()] if pj.exists() else []
    if not rows:
        return False
    vids = videos(prefix, ".res720")
    print("\n#### 720p uploads (rule 7)\n")
    for label, v in vids.items():
        print(f"- `{label}` — {clip(v)}")
    print("\n| video | model | cores | e2e fps | pose ms p50 / p95 | CPU % | RSS MB | process wall s | "
          "reps | est. 60 s clip @ 30 fps (s) | temp °C before → after | get_throttled | loadavg before |")  # fmt: skip
    print("|---|---|---:|---:|---|---:|---:|---:|---:|---:|---|---|---|")
    for r, p in zip(rows, procs, strict=False):
        fps = num(r["e2e_fps"])
        est = f"{FRAMES_60S / fps:.1f}" if fps else TBD
        print(f"| `{r['video']}` | {NAMES.get(p['backend'], p['backend'])} | {p['cores']} | {r['e2e_fps']} | "
              f"{r['pose_ms_p50']} / {r['pose_ms_p95']} | {r['cpu_pct']} | {r['rss_mb']} | "
              f"{p['stats'].get('wall_s', TBD)} | {p.get('reps', TBD)} | {est} | "
              f"{r['temp_before']} → {r['temp_after']} | {r['throttled']} | {p['loadavg_before']} |")  # fmt: skip
    print("\n| model | reps original | reps 720p | difference | est. 60 s clip @ 720p (s) | "
          "adopt 720p (rule 7) |")  # fmt: skip
    print("|---|---:|---:|---:|---:|---|")
    for v in res720_verdicts(rows, procs):
        mark = TBD if v["ok"] is None else ("yes" if v["ok"] else f"no ({v['why']})")
        print(f"| {NAMES.get(v['backend'], v['backend'])} | {v.get('reps_orig', TBD)} | "
              f"{v.get('reps_720p', TBD)} | {v['diff']:+d} | {v.get('est', TBD)} | {mark} |"
              if v["ok"] is not None else
              f"| {NAMES.get(v['backend'], v['backend'])} | TBD | TBD | TBD | TBD | TBD ({v['why']}) |")  # fmt: skip
    return True


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    prefix = Path(argv[0])
    if print_soak(prefix) | print_res720(prefix):
        return 0
    vids = videos(prefix)
    up, live = upload_rows(prefix), live_rows(prefix)
    if not up and not live:
        print(f"summarize: no raw files for {prefix.name}", file=sys.stderr)
        return 2
    if up:
        print_upload(up, vids)
    if live:
        print_live(live, vids)
    print_rules(up, live, vids)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
