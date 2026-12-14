"""ROY-785 PR5a：徒手深蹲「起身時髖先抬」（hip_rise_first）先平滑再算速度比，骨架抖動時和前端判得一樣。

合成骨架照搬前端 src/web/src/lib/live/fixtures/synth.ts 的深蹲（BODY.squat、toFrame、synth、shake、seeded），
起身的關鍵姿勢照 bodyweight.test.ts 的 hipsFirst：屁股先往上、上身越來越前傾（lean 48）；上身角度不變一起起來（lean 30）。
33 點換成後端的 COCO 17 點；前端看不到的點（可見度 < 0.5）後端給 0.1。雜訊用同一個種子的 mulberry32，
每個點 x、y 各加 ±3 像素（和前端 shake 一樣的順序取亂數）。

改前後端不平滑：相鄰兩幀的髖、肩上升速度被雜訊打亂，速度比常常掉到 0，「連續 0.2 秒 > 1.5」幾乎不會成立
（審查者量到：前端 1.80 標要改、後端 0.00 判通過）。改後和前端 engine.ts 一樣先平滑（前後各 2 幀平均）。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from groundedcoach.config import EXERCISES_DIR
from groundedcoach.counting.features import counter_feature, frame_features
from groundedcoach.counting.rep_table import build_rep_row
from groundedcoach.counting.rules import load_exercise
from groundedcoach.counting.state_machine import RepCounter
from groundedcoach.schema import KP, FramePose

EX = "squat"
W, H, FPS = 1280, 720, 30
# MediaPipe 33 點的編號（前端 IDX）→ COCO 17 點的名字
MP = {"shoulder": (11, 12), "elbow": (13, 14), "wrist": (15, 16), "hip": (23, 24),
      "knee": (25, 26), "ankle": (27, 28)}  # fmt: skip
FACE = {"nose": 0, "left_eye": 2, "right_eye": 5, "left_ear": 7, "right_ear": 8}
REST = {"angle": 178, "lean": 5, "arm": 2}


def _rad(d: float) -> float:
    return d * math.pi / 180


def _place(vertex, frm, deg, length):
    a = math.atan2(frm[1] - vertex[1], frm[0] - vertex[0]) + _rad(deg)
    return (vertex[0] + length * math.cos(a), vertex[1] + length * math.sin(a))


def _up(bottom, deg, length):
    return (bottom[0] + length * math.sin(_rad(deg)), bottom[1] - length * math.cos(_rad(deg)))


def squat_body(angle: float, lean: float, arm: float) -> dict[str, tuple[float, float]]:
    """前端 BODY.squat：腳踝不動，小腿往前傾 arm 度，膝角＝angle，人面向右（+x）。"""
    ankle = (600.0, 690.0)
    knee = _up(ankle, arm, 150)
    hip = _place(knee, ankle, angle, 150)
    shoulder = _up(hip, lean, 200)
    elbow = (shoulder[0] + 90, shoulder[1] + 10)
    return {"hip": hip, "shoulder": shoulder, "elbow": elbow, "wrist": (elbow[0] + 80, elbow[1]),
            "knee": knee, "ankle": ankle}  # fmt: skip


def to_frame(body) -> list[list[float]]:
    """前端 toFrame（visible='right'）：33 點 [x, y, 可見度]，正規化到 0–1。"""
    norm = lambda p, vis: [p[0] / W, p[1] / H, vis]  # noqa: E731
    pts = [norm(body["shoulder"], 0.95) for _ in range(33)]
    for j, (left, right) in MP.items():
        pts[right] = norm(body[j], 0.95)
        pts[left] = norm(body[j], 0.95 if j in ("shoulder", "hip") else 0.3)
    return pts


def synth(keys: list[dict]) -> list[tuple[float, list[list[float]]]]:
    """前端 synth：每個關鍵姿勢花 sec 秒線性走到。"""
    times = [0.0]
    for k in keys[1:]:
        times.append(times[-1] + k["sec"])
    out = []
    for i in range(round(times[-1] * FPS) + 1):
        t = i / FPS
        k = 1
        while k < len(keys) - 1 and times[k] < t:
            k += 1
        u = min(1.0, max(0.0, (t - times[k - 1]) / ((times[k] - times[k - 1]) or 1)))
        a, b = keys[k - 1], keys[k]
        pose = {f: a[f] + (b[f] - a[f]) * u for f in ("angle", "lean", "arm")}
        out.append((t, to_frame(squat_body(**pose))))
    return out


def seeded(seed: int):
    """前端 seeded（mulberry32），回 [-1, 1)。"""
    s = seed & 0xFFFFFFFF

    def rand() -> float:
        nonlocal s
        s = (s + 0x6D2B79F5) & 0xFFFFFFFF
        x = ((s ^ (s >> 15)) * (s | 1)) & 0xFFFFFFFF
        x ^= (x + ((x ^ (x >> 7)) * (x | 61))) & 0xFFFFFFFF
        return ((x ^ (x >> 14)) & 0xFFFFFFFF) / 4294967296 * 2 - 1

    return rand


def shake(frames, px: float, rand):
    """前端 shake：每個點 x、y 各加 ±px 像素（先 x 後 y、一點一點照順序取亂數）。"""
    return [
        (t, [[x + rand() * px / W, y + rand() * px / H, vis] for x, y, vis in pts])
        for t, pts in frames
    ]


def to_coco(pts) -> np.ndarray:
    """33 點 → COCO 17 點 (y, x, score)；前端看不到的點（< 0.5）給 0.1。"""
    kp = np.zeros((17, 3), dtype=np.float64)
    names = {**FACE, **{f"{s}_{j}": MP[j][i] for j in MP for i, s in enumerate(("left", "right"))}}
    for name, idx in names.items():
        x, y, vis = pts[idx]
        kp[KP[name]] = (y, x, vis if vis >= 0.5 else 0.1)
    return kp


def hips_first(lean: float) -> list[dict]:
    """bodyweight.test.ts 的 hipsFirst：起身時先停在膝角 133°、上身往前倒到 lean，再站直。"""
    return [
        {"sec": 0, **REST},
        {"sec": 0.6, **REST},
        {"sec": 1.0, "angle": 88, "lean": 30, "arm": 32},
        {"sec": 0.6, "angle": 133, "lean": lean, "arm": 15},
        {"sec": 0.9, **REST},
        {"sec": 1.0, **REST},
    ]


def hip_rise(frames) -> list[dict]:
    """後端整條：每幀特徵 → 計次 → 每下 rep row；回每一下 hip_rise_first 那一筆 rule_check。"""
    rules = load_exercise(EX, EXERCISES_DIR)
    counter = RepCounter(rules)
    out = []
    for k, (t, pts) in enumerate(frames):
        feats = frame_features(FramePose(k, t, to_coco(pts), frame_w=W, frame_h=H), EX, 0.3)
        ev = counter.update(t, *counter_feature(feats, rules), feats)
        if ev is not None:
            row = build_rep_row(ev, rules, EX, "side", 0.9)
            assert row.counted, row.reject_reason
            out.append(next(c for c in row.rule_checks if c["rule_id"] == "hip_rise_first"))
    return out


def test_port_matches_the_frontend_random_stream():
    """mulberry32 照前端：種子 1、42 的前五個數（2026-12-14 用 node 跑前端 seeded 的同一段程式算的）。"""
    want = {
        1: [0.2541478811763227, -0.994528557639569, 0.05489407991990447, 0.9621019349433482,
            0.9367557964287698],
        42: [0.20220750384032726, -0.10341888200491667, 0.7049315869808197, 0.33946808287873864,
             -0.6503722025081515],
    }  # fmt: skip
    for seed, values in want.items():
        rand = seeded(seed)
        assert [rand() for _ in range(5)] == values


# 前端 engine.ts 對同一組資料算的「髖先抬」值（髖÷肩上升速度，持續 0.2 秒的那段的最小值）：
# 2026-12-14 在 Mac mini 用 node 22 直接跑 engine.ts 的 analyze(…, { final: true })（ROY-785 PR5a 的 PR 描述有指令）。
# 種子 → (屁股先抬 lean 48, 一起起來 lean 30)；None＝沒有雜訊。前端前者都判要改、後者都判通過。
FRONTEND = {
    None: (2.357, 1.0),
    1: (2.087, 0.941),
    2: (1.885, 0.928),
    3: (1.693, 0.954),
    7: (1.806, 0.991),
    42: (2.098, 0.96),
}


def _frames(lean: float, seed: int | None):
    frames = synth(hips_first(lean))
    return frames if seed is None else shake(frames, 3, seeded(seed))


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42])
def test_hips_first_is_flagged_with_3px_jitter(seed):
    """屁股先抬（lean 48）＋每點 ±3 像素：改前速度比被雜訊打成 0 或拉低（5 個種子 4 個判通過，前端都判要改）；
    改後先平滑，標 hip_rise_first，值和前端一樣。"""
    (check,) = hip_rise(_frames(48, seed))
    assert check["status"] == "flagged", check
    assert check["value"] == pytest.approx(FRONTEND[seed][0], abs=1e-3)


@pytest.mark.parametrize("seed", [1, 2, 3, 7, 42])
def test_rising_together_is_not_flagged_with_3px_jitter(seed):
    """上身角度不變一起起來（lean 30）＋同樣的雜訊：平滑後也不誤標，值和前端一樣。"""
    (check,) = hip_rise(_frames(30, seed))
    assert check["status"] == "ok", check
    assert check["value"] == pytest.approx(FRONTEND[seed][1], abs=1e-3)


def test_without_jitter_the_decision_is_unchanged_and_matches_the_frontend():
    """沒有雜訊：屁股先抬照標、一起起來照不標（改前也是這樣，改前屁股先抬那下的值是 3.063）；
    改後值和前端一樣（2.357、1.0）。"""
    (first,) = hip_rise(_frames(48, None))
    (same,) = hip_rise(_frames(30, None))
    assert first["status"] == "flagged" and same["status"] == "ok"
    assert (first["value"], same["value"]) == pytest.approx(FRONTEND[None], abs=1e-3)
