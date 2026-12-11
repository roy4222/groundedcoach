"""高腳杯深蹲真片慢測試：Mendeley 公開資料集的兩支深蹲片（PM 代 Boss 12/11 定）。

資料不進 repo：`GC_MENDELEY_DIR` 指到資料集根目錄（底下有 `squat/good/side/…`）。
沒設、片不在、姿勢模型不在 ⇒ skip。每支片每種跑法在這個檔只跑一次姿勢模型（快取在 module fixture）。
人眼次數和每下蹲到底的時間見 docs/standards/goblet_squat.md「計次校正」。

跑法：default ＝ 照設定建後端（產品路徑；#49 起預設 MediaPipe）；movenet ＝ MoveNet＋crop 追蹤器
（備援後端，ROY-731 修的那個）；movenet_full ＝ MoveNet 關掉 crop、每幀全幀推論。
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from groundedcoach.config import EXERCISES_DIR, load_settings
from groundedcoach.counting.rules import load_exercise
from groundedcoach.errors import GCError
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
HOWS = ("default", "movenet", "movenet_full")

Run = Callable[[str, str], tuple[AnalysisResult, int]]


def _clip(key: str) -> tuple[Path, int]:
    root = os.environ.get("GC_MENDELEY_DIR")
    if not root:
        pytest.skip("GC_MENDELEY_DIR 沒設（指到 Mendeley 資料集根目錄）")
    rel, human = CLIPS[key]
    video = Path(root) / rel
    if not video.is_file():
        pytest.skip(f"Mendeley clip not found: {rel}")
    return video, human


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Run:
    cache: dict[tuple[str, str], tuple[AnalysisResult, int]] = {}

    def get(key: str, how: str) -> tuple[AnalysisResult, int]:
        assert how in HOWS, how
        if (key, how) not in cache:
            video, human = _clip(key)
            s = dataclasses.replace(load_settings(), runs_dir=tmp_path_factory.mktemp("runs"))
            fps = probe(video).fps
            try:
                if how == "default":
                    backend = make_pose_model(s, fps)
                else:
                    ps = dataclasses.replace(load_pose_settings(s), backend="movenet")
                    backend = MoveNetBackend(ps, fps)
            except GCError as e:
                pytest.skip(f"pose backend not available: {e}")
            if how == "default" and isinstance(backend, MoveNetBackend):
                backend.close()  # 設定本來就是 MoveNet（例 GC_POSE_BACKEND=movenet）：共用那份結果
                cache[key, how] = get(key, "movenet")
                return cache[key, how]
            if how == "movenet_full":
                backend.tracker = PrimaryPersonTracker(
                    backend.model, TrackerConfig(lost_frames=0), KeypointSmoother()
                )
            cache[key, how] = (
                analyze_video(video, EX, settings=s, pose_model=backend),
                human,
            )
        return cache[key, how]

    return get


@pytest.mark.slow
@pytest.mark.parametrize("key", ["good", "bad"])
def test_counter_within_one_rep_when_legs_stay_in_view(run: Run, key: str):
    """計次門檻本身：關掉 crop（每幀全幀推論）時，兩支都和人眼差 ≤ 1 下（fenris 實測 12／13、15／15）。"""
    res, human = run(key, "movenet_full")
    n = res.session["summary"]["reps_counted"]
    assert abs(n - human) <= 1, f"{key}: 程式 {n}、人眼 {human}"


@pytest.mark.slow
@pytest.mark.parametrize("how", ["movenet", "default"])
@pytest.mark.parametrize("key", ["good", "bad"])
def test_counts_within_one_rep_end_to_end(run: Run, key: str, how: str):
    """整條路徑和人眼差 ≤ 1 下。movenet：fenris 改前 10／13、13／15（腿被擋時 crop 框縮到上半身），
    ROY-731 改後 14／13、15／15；default：照設定建的後端（產品路徑）。"""
    res, human = run(key, how)
    n = res.session["summary"]["reps_counted"]
    assert abs(n - human) <= 1, f"{key}: 程式 {n}、人眼 {human}"


@pytest.mark.slow
@pytest.mark.parametrize("how", ["movenet", "default"])
def test_bad_clip_triggers_a_rule(run: Run, how: str):
    """壞的那支至少一下計入的有規則 id 的 flag。"""
    res, _ = run("bad", how)
    rule_ids = {fc["id"] for fc in load_exercise(EX, EXERCISES_DIR).form_checks}
    flagged = [r for r in res.rows if r.counted and rule_ids & set(r.flags)]
    assert flagged, [(r.rep, r.counted, r.flags) for r in res.rows]
