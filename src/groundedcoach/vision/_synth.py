"""合成角度序列：假姿勢後端與計次測試共用（從 tests/fixtures/counting/synth.py 搬進套件）。

放在套件裡，裝成 wheel 後假後端也讀得到；tests 那個檔只重新匯出，簽名要穩。
每一下是餘弦曲線 top→bottom→top；序列前後各 lead_sec 停在 top。
回傳 [(t_sec, value)]，value 為 None 表示關鍵點看不到。
"""

from __future__ import annotations

import math


def curl_sequence(
    reps: int,
    fps: float,
    bottom_deg: float,
    top_deg: float,
    rep_sec: float,
    jitter: tuple[float, float, int] | None = None,
    gap: tuple[int, float] | None = None,
    *,
    lead_sec: float = 1.0,
) -> list[tuple[float, float | None]]:
    """jitter=(lo, hi, n)：每一下下降途中第一次 ≤ lo 之後，插入 n 幀 hi／lo 交替（hi 先）。
    gap=(第幾下(1 起算), 秒數)：在那一下的中點（最低點）插入該秒數的 None，之後時間順延。
    """
    mid = (top_deg + bottom_deg) / 2.0
    amp = (top_deg - bottom_deg) / 2.0
    vals: list[float | None] = []
    n_lead = round(lead_sec * fps)
    n_rep = round(rep_sec * fps)
    vals += [float(top_deg)] * n_lead
    for r in range(1, reps + 1):
        jittered = False
        for i in range(n_rep):
            if gap is not None and gap[0] == r and i == n_rep // 2:
                vals += [None] * round(gap[1] * fps)
            v = mid + amp * math.cos(2 * math.pi * i / n_rep)
            vals.append(v)
            if jitter is not None and not jittered and i < n_rep // 2 and v <= jitter[0]:
                lo, hi, n = jitter
                vals += [float(hi) if k % 2 == 0 else float(lo) for k in range(n)]
                jittered = True
    vals += [float(top_deg)] * (n_lead + 1)
    return [(k / fps, v) for k, v in enumerate(vals)]
