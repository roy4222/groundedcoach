"""高腳杯深蹲真片慢測試：Mendeley 公開資料集的兩支深蹲片（PM 代 Boss 12/11 定）。

資料不進 repo：`GC_MENDELEY_DIR` 指到資料集根目錄（底下有 `squat/good/side/…`）。
沒設、片不在、不是 movenet 後端、姿勢模型不在 ⇒ skip。每支片每種跑法（產品路徑、全幀）只跑一次姿勢模型（快取在 module fixture）。
人眼次數和每下蹲到底的時間見 docs/standards/goblet_squat.md「計次校正」。
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR, Settings, load_settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.pipeline import AnalysisResult, analyze_video, make_pose_model
from groundedcoach.vision.backends.movenet import MoveNetBackend
from groundedcoach.vision.settings import load_pose_settings
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.tracker import PrimaryPersonTracker, TrackerConfig
from groundedcoach.vision.video import probe

EX = "goblet_squat"
# 挑法照 X0 videos.csv：側面、mean_kp_conf ≥ 0.5、沒被排除、編號最小。值是人眼數的完整次數。
CLIPS = {
    "good": ("squat/good/side/subject_002_squat_good_side.mp4", 13),
    "bad": ("squat/bad/side/subject_001_squat_bad_side.mp4", 15),
}
TRACKER_XFAIL = (
    "共用的 crop 追蹤器在腿被馬賽克／遮擋時把框縮到上半身、腿被裁掉，計次偏少"
    "（goblet_squat.md「計次校正」）；ROY-731 修追蹤器，修好後拿掉這個 xfail"
)

Run = Callable[[str, bool], tuple[AnalysisResult, int]]


def _clip(key: str) -> tuple[Path, int]:
    root = os.environ.get("GC_MENDELEY_DIR")
    if not root:
        pytest.skip("GC_MENDELEY_DIR 沒設（指到 Mendeley 資料集根目錄）")
    rel, human = CLIPS[key]
    video = Path(root) / rel
    if not video.is_file():
        pytest.skip(f"Mendeley clip not found: {rel}")
    return video, human


def _real_video_skip_reason(s: Settings) -> str | None:
    """照 tests/test_pipeline.py 的先例：不是 movenet 後端（例如 fake）或 onnx 不在 ⇒ 回 skip 原因。

    設定打錯（例如 variant 拼錯）不吞成 skip，照樣報錯。
    """
    ps = load_pose_settings(s)
    if ps.backend != "movenet":
        return f"真片慢測試要 movenet 後端，現在是 {ps.backend}"
    onnx = dataclasses.replace(s, pose_model=ps.movenet_variant).resolved_pose_onnx  # 同 movenet.py
    if not onnx.is_file():
        return f"pose onnx not found: {onnx}（設 GC_DATA_DIR／GC_MODEL_DIR 指到資料）"
    return None


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Run:
    cache: dict[tuple[str, bool], tuple[AnalysisResult, int]] = {}

    def get(key: str, full_frame: bool) -> tuple[AnalysisResult, int]:
        if (key, full_frame) not in cache:
            video, human = _clip(key)
            s = dataclasses.replace(load_settings(), runs_dir=tmp_path_factory.mktemp("runs"))
            reason = _real_video_skip_reason(s)
            if reason:
                pytest.skip(reason)
            backend = make_pose_model(s, probe(video).fps)
            if full_frame:
                if not isinstance(backend, MoveNetBackend):
                    pytest.skip("只有 MoveNet 後端有 crop 追蹤器可關")
                backend.tracker = PrimaryPersonTracker(
                    backend.model, TrackerConfig(lost_frames=0), KeypointSmoother()
                )
            cache[key, full_frame] = (
                analyze_video(video, EX, settings=s, pose_model=backend),
                human,
            )
        return cache[key, full_frame]

    return get


@pytest.mark.slow
@pytest.mark.parametrize("key", ["good", "bad"])
def test_counter_within_one_rep_when_legs_stay_in_view(run: Run, key: str):
    """計次門檻本身：關掉 crop（每幀全幀推論）時，兩支都和人眼差 ≤ 1 下（fenris 實測 12／13、15／15）。"""
    res, human = run(key, True)
    n = res.session["summary"]["reps_counted"]
    assert abs(n - human) <= 1, f"{key}: 程式 {n}、人眼 {human}"


@pytest.mark.slow
@pytest.mark.xfail(strict=True, raises=AssertionError, reason=TRACKER_XFAIL)
@pytest.mark.parametrize("key", ["good", "bad"])
def test_counts_within_one_rep_end_to_end(run: Run, key: str):
    """產品路徑（預設後端＋crop 追蹤）：目標和人眼差 ≤ 1 下。fenris 現在 10／13、13／15。"""
    res, human = run(key, False)
    n = res.session["summary"]["reps_counted"]
    assert abs(n - human) <= 1, f"{key}: 程式 {n}、人眼 {human}"


@pytest.mark.slow
def test_bad_clip_triggers_a_rule(run: Run):
    """壞的那支（產品路徑）至少一下計入的有規則 id 的 flag。"""
    res, _ = run("bad", False)
    rule_ids = {fc["id"] for fc in load_exercise(EX, EXERCISES_DIR).form_checks}
    flagged = [r for r in res.rows if r.counted and rule_ids & set(r.flags)]
    assert flagged, [(r.rep, r.counted, r.flags) for r in res.rows]
