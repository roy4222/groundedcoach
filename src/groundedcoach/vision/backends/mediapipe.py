"""MediaPipe 後端 ＝ Pose Landmarker（tasks API、VIDEO 模式）＋ 33→17 點轉接 ＋ 5 幀平滑。

MediaPipe 自己會找人、跟人，所以不用期中的 crop 追蹤（vision/tracker.py）；仍套期中的 5 幀
中位數平滑（vision/smoothing.py），讓計次行為接近 MoveNet。輸出和 MoveNet 同格式（17 點
(y, x, score)，score＝visibility），另外給 in_frame 和 extra_keypoints（其餘 16 點）。

設定（範例見 env.d/D2b.env）：
- GC_MEDIAPIPE_MODEL：heavy｜full｜lite，預設 full。12/10 的票原定 heavy；ROY-668 在 Pi 5
  實測 heavy 跑不動，上傳、即時都改用 full。lite 在 12/10 實測不準：可以跑，但印一行 warning。
- 模型檔：<GC_MODEL_DIR>/mediapipe/pose_landmarker_<大小>.task，不進 repo；
  用 scripts/fetch_pose_models.sh 下載（Hugging Face litert-community，Apache-2.0）。

`import mediapipe` 放在建後端時才做：沒裝 mediapipe 時，其他後端照樣能列出、能用。

系統庫：mediapipe 的原生庫（mediapipe/tasks/c/libmediapipe.so）在 Linux 要 libEGL.so.1 與
libGLESv2.so.2。乾淨的 Debian／Ubuntu（例：python:3.13-slim 容器）沒有，要
`apt install libegl1 libgles2`；缺的時候建後端回一行 GCError（12/11 在 Debian 12 aarch64 容器實測）。
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np

from groundedcoach.errors import GCError
from groundedcoach.schema import FramePose
from groundedcoach.vision.calibration import backend_conf_min
from groundedcoach.vision.keypoint_adapter import adapt_landmarks, empty_pose, landmarks_to_array
from groundedcoach.vision.settings import PoseSettings
from groundedcoach.vision.smoothing import KeypointSmoother
from groundedcoach.vision.view import ViewThresholds

NAME = "mediapipe"
ENV_MODEL = "GC_MEDIAPIPE_MODEL"
MODEL_SIZES = ("heavy", "full", "lite")
DEFAULT_MODEL = "full"  # ROY-668：Pi 5 跑不動 heavy，上傳、即時都用 full
MODEL_SUBDIR = "mediapipe"  # <GC_MODEL_DIR>/mediapipe/
FETCH_HINT = "scripts/fetch_pose_models.sh"

# proposed：visibility 和 MoveNet 的 score 意義不同，還沒用標註過的片子校過（ROY-714）。
# 取 0.3：ROY-684 起特徵改用後端的 conf_min，0.3 能逐字重現 D2b2 結果頁的三張表（當時 pipeline 用規則檔的 0.3）。
# 12/11 在 #36 合入後預跑：0.5 會改掉 fitnessyard 等 3 支的數字；0.2 次數相同但表 2 的對齊與一致率會變
# （固定測試片 heavy 0.2 是 6 下、0.3 是 4 下；那是 D2d 的範圍）。
CONF_MIN = 0.3
# 視角門檻（D2b2 結果頁表 3）：MediaPipe 的肩寬／軀幹長比 MoveNet 小（9 支影片的中位數比值 0.87）。
# front_min calibrated：正面 3 支 0.628–0.718、非正面 6 支 ≤0.541，取中點 0.58。
# side_max proposed：側面和 3/4 重疊，分不開；先把 MoveNet 的 proposed 0.30 乘 0.87。
VIEW_THRESHOLDS = ViewThresholds(front_min=0.58, side_max=0.26)
# MediaPipe 自己找人、跟人的三個門檻（官方預設值）
MIN_DETECTION_CONF = 0.5
MIN_PRESENCE_CONF = 0.5
MIN_TRACKING_CONF = 0.5


def model_size() -> str:
    """GC_MEDIAPIPE_MODEL；不合法 ⇒ GCError（CLI 結束碼 2）。"""
    size = os.environ.get(ENV_MODEL) or DEFAULT_MODEL
    if size not in MODEL_SIZES:
        raise GCError(f"unknown {ENV_MODEL}: {size} (known: {', '.join(MODEL_SIZES)})")
    return size


def model_relpath(size: str) -> str:
    """模型檔相對 GC_MODEL_DIR 的路徑；寫進 session.model.onnx（不放絕對路徑）。"""
    return f"{MODEL_SUBDIR}/pose_landmarker_{size}.task"


def rerun_env(ps: PoseSettings) -> dict[str, str]:
    """重跑指令要帶的 MediaPipe 設定（vision/settings.rerun_env 會呼叫）。"""
    return {ENV_MODEL: model_size()}


def _import_mediapipe():
    try:
        import mediapipe as mp
    except ImportError as e:  # 只印一行，不丟 traceback
        raise GCError(
            f"mediapipe is not installed ({e}); run `uv sync`, or set GC_POSE_BACKEND=movenet"
        ) from None
    return mp


class MediaPipeBackend:
    view_thresholds = VIEW_THRESHOLDS
    conf_min = CONF_MIN

    def __init__(self, settings: PoseSettings, fps: float = 30.0):
        size = model_size()
        self.name = f"mediapipe_{size}"
        # 校正檔（vision/backends/calibration.json）有這個模型就用那個值，沒有就是 CONF_MIN；
        # 先讀，壞檔在載模型前就擋（ROY-714；PM 12/11：heavy、full 各一筆）
        self.conf_min = backend_conf_min(self.name, CONF_MIN)
        rel = model_relpath(size)
        path = Path(settings.base.resolved_model_dir) / rel
        if not path.is_file():
            raise GCError(
                f"mediapipe model not found: {path} (download it with: {FETCH_HINT} {size}; "
                "or set GC_MODEL_DIR)"
            )
        if size == "lite":
            print(
                f"warning: {ENV_MODEL}=lite was inaccurate in the 12/10 test "
                "(8 reps counted for 6); prefer full or heavy",
                file=sys.stderr,
            )
        mp = _import_mediapipe()
        vision = mp.tasks.vision
        options = vision.PoseLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(
                model_asset_path=str(path), delegate=mp.tasks.BaseOptions.Delegate.CPU
            ),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
            min_pose_detection_confidence=MIN_DETECTION_CONF,
            min_pose_presence_confidence=MIN_PRESENCE_CONF,
            min_tracking_confidence=MIN_TRACKING_CONF,
        )
        self._mp = mp
        try:
            self._landmarker = vision.PoseLandmarker.create_from_options(options)
        except OSError as e:  # 原生庫載不起來（Linux 缺 libEGL／libGLESv2）：一行，不丟 traceback
            raise GCError(
                f"mediapipe could not load its native library: {e} (on Debian/Ubuntu: "
                "apt install libegl1 libgles2; or set GC_POSE_BACKEND=movenet)"
            ) from None
        self._smoother = KeypointSmoother()
        self._last_ts = -1
        self._meta = {"pose": self.name, "onnx": rel, "threads": None}

    def _timestamp_ms(self, t_sec: float) -> int:
        """VIDEO 模式的時間戳要嚴格遞增；同一毫秒的兩幀往後推 1 毫秒。"""
        ts = max(int(round(t_sec * 1000.0)), self._last_ts + 1)
        self._last_ts = ts
        return ts

    def process(self, rgb_frame: np.ndarray, frame_idx: int, t_sec: float) -> FramePose:
        h, w = rgb_frame.shape[:2]
        image = self._mp.Image(
            image_format=self._mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb_frame)
        )
        t0 = time.perf_counter()
        result = self._landmarker.detect_for_video(image, self._timestamp_ms(t_sec))
        pose_ms = (time.perf_counter() - t0) * 1000.0
        if result.pose_landmarks:
            lm = self._smoother.push(landmarks_to_array(result.pose_landmarks[0]))
            adapted = adapt_landmarks(lm)
        else:
            # 沒抓到人：這幀不進平滑緩衝（0 不拿去算中位數），而且緩衝清空，
            # 人回來時不拿消失前的位置算中位數（MoveNet 的 tracker 每幀都有點，沒有這個問題）
            self._smoother.reset()
            adapted = empty_pose()
        return FramePose(
            frame_idx=frame_idx,
            t_sec=t_sec,
            keypoints=adapted.keypoints,
            frame_w=w,
            frame_h=h,
            crop_box=None,
            pose_ms=pose_ms,
            extra_keypoints=adapted.extra_keypoints,
            in_frame=adapted.in_frame,
        )

    def meta(self) -> dict:
        return dict(self._meta)

    def close(self) -> None:
        landmarker, self._landmarker = self._landmarker, None
        if landmarker is not None:
            landmarker.close()


def create(settings: PoseSettings, fps: float) -> MediaPipeBackend:
    return MediaPipeBackend(settings, fps)
