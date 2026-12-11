"""上傳的檔是什麼（D7a2）：用 ffprobe 讀出編碼、寬高、fps、秒數、旋轉角、位元深度、有沒有聲音。

- 只認 mp4／mov（含 3gp）與 mkv／webm 兩種容器（FORMAT_WHITELIST），只准讀本機檔
  （protocol_whitelist=file）。偽裝成影片的播放清單（m3u8、concat）會讓 ffmpeg 去讀別的檔，
  所以在 ffprobe 這一步就擋掉，結果是 not_a_video。
- ffprobe 讀不出影片軌（文字檔、圖片、只有聲音、檔尾索引被截掉的 mp4）→ IngestError(not_a_video)。
- 錯誤訊息是一行英文，不放路徑（會進進度事件與工作狀態）。
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from groundedcoach.errors import GCError

FFPROBE = "ffprobe"
FFMPEG = "ffmpeg"
# ffprobe 回的 format_name 是「mov,mp4,m4a,3gp,3g2,mj2」「matroska,webm」；白名單比對其中任一個名字
FORMAT_WHITELIST = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
PROTOCOL_WHITELIST = "file"
PROBE_TIMEOUT_SEC = 30.0

_BIT_DEPTH_RE = re.compile(r"(\d{1,2})(?:le|be)$")
_HMS_RE = re.compile(r"^(\d+):(\d{2}):(\d{2}(?:\.\d+)?)$")


# C1c contracts/src/errors.ts 裡、這一站會用到的代碼（測試比對兩邊，不在表裡的代碼丟不出去）
INGEST_ERROR_CODES = (
    "not_a_video",
    "unsupported_codec",
    "video_too_long",
    "decode_failed",
    "timeout",
    "internal",
)


class IngestError(GCError):
    """上傳檢查或轉檔失敗。code 照 C1c 的錯誤代碼表（not_a_video、video_too_long、
    decode_failed、unsupported_codec、timeout；機器本身的問題用 internal）。"""

    def __init__(self, code: str, message: str) -> None:
        if code not in INGEST_ERROR_CODES:
            raise ValueError(f"IngestError code {code!r} is not in INGEST_ERROR_CODES")
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class VideoFacts:
    """一支影片的影片軌。width／height 是檔裡存的寬高（還沒照旋轉資訊轉正）。

    rotation：播放時要順時針轉幾度才是正的（0、90、180、270；iPhone 直拍通常是 90）。
    duration_sec：None＝檔頭沒寫（例：瀏覽器 MediaRecorder 錄的 WebM）。
    duration_from_container：影片軌沒寫秒數、duration_sec 是拿容器的（可能含聲音軌，不一定是影片的長度）。
    """

    codec: str
    width: int
    height: int
    fps: float | None
    duration_sec: float | None
    rotation: int
    bit_depth: int
    pix_fmt: str | None
    has_audio: bool
    format_name: str
    stream_index: int  # 影片軌在檔裡的 index（ffmpeg -map 0:<index>）
    duration_from_container: bool = False

    @property
    def display_size(self) -> tuple[int, int]:
        """照旋轉資訊轉正後的寬高。"""
        if self.rotation % 180 == 90:
            return self.height, self.width
        return self.width, self.height

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ffmpeg_url(path: Path | str) -> str:
    """本機檔一律加 file:，檔名長得像 URL 或選項時 ffmpeg 也不會誤會。"""
    return "file:" + str(Path(path).resolve())


def _float(raw: Any) -> float | None:
    try:
        x = float(raw)
    except (TypeError, ValueError):
        return None
    return x if x > 0 and x == x and x != float("inf") else None


def _rate(raw: Any) -> float | None:
    if not isinstance(raw, str) or "/" not in raw:
        return _float(raw)
    num, _, den = raw.partition("/")
    n, d = _float(num), _float(den)
    return round(n / d, 3) if n and d else None


def _stream_duration(stream: dict[str, Any]) -> float | None:
    """影片軌自己的秒數。mkv／webm 沒有 duration 欄位，寫在標籤 DURATION（00:00:04.000000000）。

    不直接用容器的秒數：容器的秒數含聲音軌，聲音比影片長時會誤判成沒解完或太長。
    """
    sec = _float(stream.get("duration"))
    if sec is not None:
        return sec
    tags = stream.get("tags") or {}
    raw = tags.get("DURATION") or tags.get("duration")
    m = _HMS_RE.match(str(raw or "").strip())
    if not m:
        return None
    return _float(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)))


def _rotation(stream: dict[str, Any]) -> int:
    """display matrix 的 rotation 是逆時針角度（iPhone 直拍 -90）；舊版 ffprobe 只有 tags.rotate（順時針）。"""
    for sd in stream.get("side_data_list") or []:
        if "rotation" in sd:
            try:
                return round(-float(sd["rotation"]) / 90) * 90 % 360
            except (TypeError, ValueError):
                break
    tag = (stream.get("tags") or {}).get("rotate")
    try:
        return round(float(tag) / 90) * 90 % 360 if tag is not None else 0
    except (TypeError, ValueError):
        return 0


def _bit_depth(stream: dict[str, Any]) -> int:
    raw = stream.get("bits_per_raw_sample")
    if isinstance(raw, str) and raw.isdigit() and int(raw) > 0:
        return int(raw)
    m = _BIT_DEPTH_RE.search(stream.get("pix_fmt") or "")
    return int(m.group(1)) if m else 8


def facts_from_ffprobe(info: dict[str, Any]) -> VideoFacts:
    """ffprobe -print_format json -show_format -show_streams 的結果 → VideoFacts。"""
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video"
            and not (s.get("disposition") or {}).get("attached_pic")  # 音樂檔的封面圖
        ),
        None,
    )
    if video is None:
        raise IngestError("not_a_video", "the file has no video stream")
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    if width <= 0 or height <= 0:
        raise IngestError("not_a_video", "the video stream has no frame size")
    stream_sec = _stream_duration(video)
    container_sec = None if stream_sec else _float(fmt.get("duration"))
    return VideoFacts(
        codec=str(video.get("codec_name") or "unknown"),
        width=width,
        height=height,
        fps=_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")),
        duration_sec=stream_sec or container_sec,
        rotation=_rotation(video),
        bit_depth=_bit_depth(video),
        pix_fmt=video.get("pix_fmt"),
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        format_name=str(fmt.get("format_name") or ""),
        stream_index=int(video.get("index") or 0),
        duration_from_container=container_sec is not None,
    )


def probe(
    path: Path | str, *, timeout_sec: float = PROBE_TIMEOUT_SEC, ffprobe: str = FFPROBE
) -> VideoFacts:
    """讀一支影片的影片軌。讀不出來 → IngestError(not_a_video)；超時 → IngestError(timeout)。"""
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-hide_banner",
        "-protocol_whitelist",
        PROTOCOL_WHITELIST,
        "-format_whitelist",
        FORMAT_WHITELIST,
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        ffmpeg_url(path),
    ]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout_sec, stdin=subprocess.DEVNULL
        )
    except FileNotFoundError:
        raise IngestError("internal", "ffprobe is not installed on this machine") from None
    except subprocess.TimeoutExpired:
        raise IngestError("timeout", f"ffprobe took longer than {timeout_sec:g}s") from None
    if out.returncode != 0:
        raise IngestError("not_a_video", "ffprobe could not read a video from the file")
    try:
        info = json.loads(out.stdout or "{}")
    except json.JSONDecodeError:
        raise IngestError("not_a_video", "ffprobe returned no readable result") from None
    return facts_from_ffprobe(info)
