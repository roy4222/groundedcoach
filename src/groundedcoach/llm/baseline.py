"""Baseline（D2）：等間隔抽幀直接給 LLM，當對照。影格只在記憶體與請求裡，不進 log（§10）。"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2

from groundedcoach.errors import GCError
from groundedcoach.llm.client import LLMClient, LLMResult
from groundedcoach.llm.prompts import baseline_messages

BASELINE_UPLOAD_WARNING = {
    "zh": "注意：此模式會把影格上傳到雲端 LLM",
    "en": "Warning: this mode uploads video frames to the cloud LLM",
}
JPEG_QUALITY = 80


def _pick_indices(total: int, n: int) -> list[int]:
    """total 幀裡等間隔取 n 個（取各段中點）。"""
    n = min(n, total)
    return [int((i + 0.5) * total / n) for i in range(n)]


def _encode(frame, max_side: int) -> bytes:
    h, w = frame.shape[:2]
    scale = max_side / max(h, w)
    if scale < 1:
        frame = cv2.resize(
            frame,
            (max(1, round(w * scale)), max(1, round(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise GCError("cannot encode frame as JPEG")
    return buf.tobytes()


def sample_frames(video: Path, n: int = 8, max_side: int = 512) -> list[bytes]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise GCError(f"cannot open video: {video}")
    try:
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total <= 0:  # 有些容器不報幀數：先數一遍
            total = 0
            while cap.grab():
                total += 1
            cap.release()
            cap = cv2.VideoCapture(str(video))
        if total <= 0:
            raise GCError(f"video has no frames: {video}")
        wanted = _pick_indices(total, n)
        picked: dict[int, bytes] = {}
        idx = 0
        # 逐幀讀（mp4v 的 seek 不可靠），只解碼要的那幾幀。
        while len(picked) < len(wanted) and cap.grab():
            if idx in wanted:
                ok, frame = cap.retrieve()
                if ok:
                    picked[idx] = _encode(frame, max_side)
            idx += 1
    finally:
        cap.release()
    if not picked:
        raise GCError(f"video has no frames: {video}")
    return [picked[i] for i in wanted if i in picked]


def baseline_coach(
    video: Path, exercise: str, lang: str, client: LLMClient, n_frames: int = 8
) -> LLMResult:
    print(BASELINE_UPLOAD_WARNING.get(lang, BASELINE_UPLOAD_WARNING["en"]), file=sys.stderr)
    frames = sample_frames(video, n=n_frames)
    return client.chat(
        baseline_messages(frames, exercise, lang),
        mode="baseline",
        lang=lang,
        session_id=None,
        prompt_ref="baseline_v1",
        n_images=len(frames),
    )
