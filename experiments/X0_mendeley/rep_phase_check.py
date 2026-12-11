"""抽查那 50 下的起點／中點／終點角度：分段是不是系統性偏晚（PM 12/11 的觀察，程式驗證）。

    uv run python experiments/X0_mendeley/rep_phase_check.py <資料集根目錄> <x0 輸出資料夾> <快取資料夾>

讀 <x0 輸出>/spotcheck/review.csv（只讀 id、rel、rep、t_start、t_end，不讀也不寫 verdict），
從骨架快取算計次用的角度（彎舉肘角、深蹲膝角，取兩側較小，和計次同一套 frame_features）。
「動作真正開始」＝從 t_start 往前找，最後一次角度還在 exit 門檻以上（站直／手臂伸直）的時間。
深蹲另算「起點時髖部已經下降了這一下的幾成」：髖高（hip_y_norm，軀幹長為單位，不受正面拍攝時膝角
被壓扁的影響）以整支影片最高的 5% 為站姿，(起點髖高−站姿)／(這一下最低髖高−站姿)。0＝起點還站著，1＝已在最低點。
"""

from __future__ import annotations

import csv
import statistics
import sys
from pathlib import Path

from groundedcoach.config import load_settings
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rules import load_exercise
from groundedcoach.evalkit.cache import load_or_compute


def _no_compute(fps: float):
    raise SystemExit("快取裡沒有這支影片；先跑 evalkit.build")


def main(root: Path, out: Path, cache_dir: Path) -> None:
    settings = load_settings()
    rows = list(csv.DictReader((out / "spotcheck" / "review.csv").open(encoding="utf-8")))
    print(
        "| id | 影片 | 第幾下 | 起點角度 | 中點角度 | 終點角度 | 動作開始→起點 (s) | 髖部下降 起/中/終 |"
    )
    print("|---:|---|---:|---:|---:|---:|---:|---:|")
    stats: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        exercise = r["rel"].split("/")[0]
        rules = load_exercise(exercise, settings.exercises_dir)
        conf_min, exit_th = float(rules.counter["conf_min"]), float(rules.counter["exit_threshold"])
        track, _ = load_or_compute(root / r["rel"], cache_dir, "movenet_thunder", _no_compute)
        feats = [(p.t_sec, frame_features(p, exercise, conf_min)) for p in track.poses()]
        series = [(t, counter_feature(f, rules)[0]) for t, f in feats]
        t0, t1 = float(r["t_start"]), float(r["t_end"])
        hips = [(t, f.get("hip_y_norm")) for t, f in feats]
        fracs: list[float | None] = [None, None, None]  # 起點、中點、終點的髖部下降比例
        if exercise == "squat":
            ys = sorted(y for _, y in hips if y is not None)
            win = [y for t, y in hips if t0 <= t <= t1 and y is not None]
            if ys and win and max(win) > ys[len(ys) // 20]:
                stand, bottom = ys[len(ys) // 20], max(win)
                for k, tk in enumerate((t0, (t0 + t1) / 2, t1)):
                    yk = min(hips, key=lambda ty, tk=tk: abs(ty[0] - tk))[1]
                    fracs[k] = None if yk is None else round((yk - stand) / (bottom - stand), 2)
        view = r["rel"].split("/")[2]

        def at(t: float, series=series) -> float | None:
            return min(series, key=lambda tv: abs(tv[0] - t))[1]

        a, b, c = at(t0), at((t0 + t1) / 2), at(t1)
        onset = max(
            (t for t, v in series if t <= t0 and v is not None and v >= exit_th), default=None
        )
        lag = None if onset is None else round(t0 - onset, 2)
        s = stats.setdefault(exercise, {"a": [], "b": [], "c": [], "lag": []})
        for k, fk in zip("abc", fracs, strict=True):
            if fk is not None:
                stats.setdefault(f"squat_hip_frac_{view}", {"a": [], "b": [], "c": []})[k].append(
                    fk
                )
        for k, v in (("a", a), ("b", b), ("c", c), ("lag", lag)):
            if v is not None:
                s[k].append(float(v))
        fmt = lambda v: "—" if v is None else f"{v:.0f}"  # noqa: E731
        print(
            f"| {r['id']} | `{Path(r['rel']).name}` | {r['rep']} | {fmt(a)} | {fmt(b)} | {fmt(c)} | {'—' if lag is None else lag} | {' / '.join('—' if f is None else str(f) for f in fracs)} |"
        )
    print()
    for ex, s in stats.items():
        if ex.startswith("squat_hip_frac_"):
            m = [statistics.median(s[k]) for k in "abc"]
            print(
                f"{ex}: n={len(s['a'])} 髖部下降中位數 起點 {m[0]:.2f} 中點 {m[1]:.2f} 終點 {m[2]:.2f}；"
                f"起點 ≥0.5 的 {sum(x >= 0.5 for x in s['a'])} 下"
            )
            continue
        med = {k: round(statistics.median(v), 1) if v else None for k, v in s.items()}
        print(
            f"{ex}: n={len(s['a'])} 中位數 起點 {med['a']}° 中點 {med['b']}° 終點 {med['c']}°；"
            f"動作開始到起點 中位數 {med['lag']} s（n={len(s['lag'])}）"
        )


if __name__ == "__main__":
    main(*(Path(a).expanduser() for a in sys.argv[1:4]))
