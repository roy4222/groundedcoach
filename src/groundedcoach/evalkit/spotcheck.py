"""切每一下的抽查：隨機抽 N 下（不篩成功與否），每下起點／中點／終點 3 張縮圖給人看。

人在 review.csv 的 verdict 欄填 ok（這一段剛好是完整的一下）或 wrong（切錯、半下、兩下黏在一起…），
score_review 讀回來算正確率。縮圖是資料集影像的衍生物，和資料集一樣不進 repo。
"""

from __future__ import annotations

import csv
import html
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from groundedcoach.errors import GCError

REVIEW_FIELDS: tuple[str, ...] = (
    "id",
    "rel",
    "rep",
    "t_start",
    "t_end",
    "counted",
    "verdict",
    "note",
)
VERDICTS = ("ok", "wrong")
THUMB_HEIGHT = 200


@dataclass(frozen=True)
class RepSegment:
    rel: str  # 影片相對資料集根目錄
    path: Path  # 影片實際位置（讀縮圖用）
    rep: int
    t_start: float
    t_end: float
    counted: bool


def _order(r: RepSegment) -> tuple[str, int]:
    return (r.rel, r.rep)


def sample_reps(reps: list[RepSegment], *, n: int = 50, seed: int = 609) -> list[RepSegment]:
    """從全部切出來的下數均勻抽 n 下；輸入順序不影響結果。不夠 n 下就全拿。"""
    pool = sorted(reps, key=_order)
    if len(pool) <= n:
        return pool
    return sorted(random.Random(seed).sample(pool, n), key=_order)


def _grab(cap: cv2.VideoCapture, fps: float, t_sec: float) -> np.ndarray | None:
    cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, round(t_sec * fps)))
    ok, frame = cap.read()
    if not ok or frame is None:
        return None
    h, w = frame.shape[:2]
    return cv2.resize(frame, (max(1, round(w * THUMB_HEIGHT / h)), THUMB_HEIGHT))


def write_spotcheck(reps: list[RepSegment], out_dir: Path) -> Path:
    """寫 <out_dir>/index.html、每下 3 張 jpg、空白的 review.csv；回 index.html 路徑。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows_html: list[str] = []
    review: list[dict[str, Any]] = []
    for i, r in enumerate(reps, 1):
        cap = cv2.VideoCapture(str(r.path))
        fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
        cells = []
        try:
            mid = (r.t_start + r.t_end) / 2
            for tag, t in (("a", r.t_start), ("b", mid), ("c", r.t_end)):
                frame = _grab(cap, fps, t) if cap.isOpened() else None
                if frame is None:
                    cells.append(f"<td>讀不到 {t:.2f}s</td>")
                    continue
                name = f"{i:03d}_{tag}.jpg"
                cv2.imwrite(str(out_dir / name), frame)
                cells.append(f'<td><img src="{name}"><br>{t:.2f}s</td>')
        finally:
            cap.release()
        label = f"#{i} {html.escape(r.rel)} 第 {r.rep} 下" + ("" if r.counted else "（未計入）")
        rows_html.append(f"<tr><th>{label}</th>{''.join(cells)}</tr>")
        review.append(
            {
                "id": i,
                "rel": r.rel,
                "rep": r.rep,
                "t_start": round(r.t_start, 3),
                "t_end": round(r.t_end, 3),
                "counted": r.counted,
                "verdict": "",
                "note": "",
            }
        )
    with (out_dir / "review.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=REVIEW_FIELDS)
        w.writeheader()
        w.writerows(review)
    page = out_dir / "index.html"
    page.write_text(
        "<!doctype html><meta charset='utf-8'><title>X0 切每一下抽查</title>"
        f"<h1>X0 切每一下抽查（{len(reps)} 下）</h1>"
        "<p>每下看三張：起點、中點、終點。這一段剛好是完整的一下，就在 review.csv 的 verdict 填 ok；"
        "切錯、只有半下、兩下黏在一起就填 wrong，原因寫在 note。</p>"
        "<table border='1' cellpadding='4'>" + "".join(rows_html) + "</table>\n",
        encoding="utf-8",
    )
    return page


def score_review(review_csv: Path) -> dict[str, Any]:
    """{n, ok, wrong, unreviewed, accuracy}；accuracy＝ok／(ok＋wrong)，沒填的不算進分母。"""
    counts = {"ok": 0, "wrong": 0, "": 0}
    with Path(review_csv).open(encoding="utf-8") as fh:
        for line, row in enumerate(csv.DictReader(fh), 2):
            v = (row.get("verdict") or "").strip().lower()
            if v not in counts:
                raise GCError(f"{review_csv} 第 {line} 行 verdict={v!r}；只能填 ok、wrong 或留白")
            counts[v] += 1
    judged = counts["ok"] + counts["wrong"]
    return {
        "n": judged + counts[""],
        "ok": counts["ok"],
        "wrong": counts["wrong"],
        "unreviewed": counts[""],
        "accuracy": round(counts["ok"] / judged, 3) if judged else None,
    }
