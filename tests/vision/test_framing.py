"""ROY-687 D2d 步驟 1：取景檢查（FramingObserver）。

驗收對照：1 髖與腳踝在畫面外 ⇒ framing.ok=false＋move_camera_back；全身入鏡 ⇒ ok=true、沒有提示。
2 分析到第 15 幀就經進度回呼送出暫時的提示。3 取景不合格不擋分析。
"""

from __future__ import annotations

import pytest

from groundedcoach.config import Settings
from groundedcoach.errors import GCError
from groundedcoach.pipeline import analyze_video
from groundedcoach.schema import KP, FramePose
from groundedcoach.vision import framing
from groundedcoach.vision.framing import EARLY_FRAMES, FramingObserver
from tests.fixtures.counting.d2d_poses import (
    Frame,
    ScriptBackend,
    curls,
    hold,
    in_frame,
    keypoints,
    run_frames,
    sequence,
)
from tests.test_pipeline import make_synthetic_video


def _framing(frames, **kw) -> dict:
    return run_frames(frames, **kw).session["framing"]


# ---------------------------------------------------------------- 1. 取景結果


def test_hips_and_ankles_out_of_frame_ask_to_move_back():
    f = _framing(sequence(curls(5, close=True), close=True))
    assert f == {
        "ok": False,
        "parts": {"head": 1.0, "hips": 0.0, "feet": 0.0},
        "hint_code": "move_camera_back",
        "min_ratio": 0.8,
        "basis": "proposed",
    }


def test_full_body_in_frame_is_ok():
    f = _framing(sequence(curls(5)))
    assert f["ok"] is True and f["hint_code"] is None
    assert f["parts"] == {"head": 1.0, "hips": 1.0, "feet": 1.0}


def test_ok_uses_unrounded_ratio():
    """0.7996 四捨五入是 0.8，但還是低於門檻 0.8 ⇒ 不合格。"""
    obs = FramingObserver(min_ratio=0.8)
    obs.n_frames = 5000
    obs._hits = {"head": 5000, "hips": 5000, "feet": 3998}
    f = obs.summary()
    assert f["parts"]["feet"] == 0.8 and f["ok"] is False
    assert FramingObserver(min_ratio=0.8).finish() == {"framing": None}  # 一幀都沒有 ⇒ null


def test_ratio_is_fraction_of_frames():
    """一半的幀太近：髖、腳各 0.5（低於 0.8）⇒ 不合格。"""
    frames = [*hold(2.0), *hold(2.0, close=True)]
    f = _framing(frames)
    assert f["parts"] == {"head": 1.0, "hips": 0.5, "feet": 0.5}
    assert f["ok"] is False


def test_min_ratio_from_env(monkeypatch):
    monkeypatch.setenv("GC_FRAMING_MIN_RATIO", "0.4")
    f = _framing([*hold(2.0), *hold(2.0, close=True)])
    assert f["ok"] is True and f["min_ratio"] == 0.4
    monkeypatch.setenv("GC_FRAMING_MIN_RATIO", "abc")
    with pytest.raises(GCError, match="GC_FRAMING_MIN_RATIO"):
        framing.framing_min_ratio()


def test_backend_without_in_frame_falls_back_to_conf_min():
    """in_frame 是 None（MoveNet）⇒ 退回 score ≥ 後端的 conf_min。合成姿勢 score 0.9 ⇒ 都算在畫面內。"""
    f = _framing(sequence(curls(2, close=True), close=True), in_frame_known=False)
    assert f["parts"] == {"head": 1.0, "hips": 1.0, "feet": 1.0}
    obs = FramingObserver(conf_min=0.95)  # 門檻比 score 高 ⇒ 全部不算
    res = run_frames(sequence(curls(1)), in_frame_known=False, observers=[obs], rep_gates=[])
    assert res.session["framing"]["parts"] == {"head": 0.0, "hips": 0.0, "feet": 0.0}


def test_head_needs_nose_or_both_ears():
    kp = keypoints(Frame(170.0))
    inf = in_frame(kp)
    inf[KP["nose"]] = False
    pose = FramePose(frame_idx=0, t_sec=0.0, keypoints=kp, frame_w=1000, frame_h=1000, in_frame=inf)
    assert framing.parts_in_frame(pose, 0.3)["head"] is True  # 雙耳都在
    inf[KP["left_ear"]] = False
    assert framing.parts_in_frame(pose, 0.3)["head"] is False


# ---------------------------------------------------------------- 2. 提前提醒、3. 不擋分析


def test_early_hint_via_on_progress_and_analysis_still_counts(tmp_path):
    frames = sequence(curls(5, close=True), close=True)
    seconds = len(frames) / 30.0
    video = make_synthetic_video(tmp_path / "close.mp4", seconds=seconds, fps=30)
    calls: list[tuple[int, int, str | None]] = []

    def on_progress(done, total, note=None):
        calls.append((done, total, note))

    settings = Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs")
    res = analyze_video(
        video,
        "bicep_curl",
        settings=settings,
        backend=ScriptBackend(frames),
        on_progress=on_progress,
    )
    notes = [n for _, _, n in calls]
    assert EARLY_FRAMES == 15
    assert notes[: EARLY_FRAMES - 1] == [None] * (EARLY_FRAMES - 1)
    assert calls[EARLY_FRAMES - 1][0] == 15 and notes[EARLY_FRAMES - 1] == "move_camera_back"
    assert set(notes[EARLY_FRAMES - 1 :]) == {"move_camera_back"}
    # 3. 取景不合格不擋分析：次數照算，session 多一個 framing
    s = res.session
    assert s["summary"]["reps_counted"] == 5
    assert s["framing"]["ok"] is False and s["framing"]["hint_code"] == "move_camera_back"


def test_no_hint_when_full_body(tmp_path):
    frames = sequence(curls(2))
    video = make_synthetic_video(tmp_path / "full.mp4", seconds=len(frames) / 30.0, fps=30)
    seen: list = []
    analyze_video(
        video,
        "bicep_curl",
        settings=Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs"),
        backend=ScriptBackend(frames),
        on_progress=lambda done, total, note=None: seen.append(note),
    )
    assert seen and set(seen) == {None}


def test_progress_callback_without_note_still_works(tmp_path):
    """只收兩個參數的舊回呼：手機太近也照舊只傳 (done, total)，不會因為多一個 note 而壞。"""
    frames = sequence(curls(1), close=True)
    video = make_synthetic_video(tmp_path / "v.mp4", seconds=len(frames) / 30.0, fps=30)
    got: list = []
    analyze_video(
        video,
        "bicep_curl",
        settings=Settings(data_dir=tmp_path, runs_dir=tmp_path / "runs"),
        backend=ScriptBackend(frames),
        on_progress=lambda done, total: got.append(done),
    )
    assert got
