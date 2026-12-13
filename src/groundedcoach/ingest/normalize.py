"""把上傳的影片變成骨架分析吃得下的樣子（D7a2）：h264、yuv420p、轉正、不超過 720p、沒有聲音與中繼資料。

尺寸規則：不超過 720p＝短邊 ≤ max_side（預設 720；1280×720 不縮、1920×1080 縮成 1280×720、
iPhone 直拍 1080×1920 縮成 720×1280）。票面原寫「長邊 ≤ 720」，和驗收第 5 步「1280×720 不重新編碼」
矛盾，PM 12/11 定成短邊（見 ROY-680 留言）。

流程（normalize_async）：
  1. probe：讀不出影片軌 → not_a_video。
  2. 秒數超過上限（容許 DURATION_TOLERANCE_SEC 的誤差）→ video_too_long；檔頭沒寫秒數的
     （瀏覽器錄的 WebM）轉檔時只轉到上限再多 1 秒，轉完量出來超過一樣退回。
  3. 這台 ffmpeg 沒有對應的解碼器 → unsupported_codec。
  4. 已經是 h264 8-bit 4:2:0、不超過 max_side、沒有旋轉 → 快速路徑：不重新編碼，只重新封裝，
     去掉聲音、字幕、資料軌與中繼資料（含定位資訊）。其他一律轉檔：照旋轉資訊轉正、縮小、轉 8-bit。
     不做 HDR 色調對應。
  5. 沒解完 → decode_failed：比對轉檔後與 ffprobe 的秒數（截斷的檔 ffmpeg 照樣回 0，只解得出前段），
     ffmpeg 以非 0 結束也算。不加 -xerror：它讓手機片常見的小解碼錯誤（例：開頭缺參考幀）也整支退回。
  6. 整個流程超過 timeout_sec → 砍掉 ffmpeg → timeout。被取消（站逾時）時也一定砍掉 ffmpeg。

輸出先寫到同資料夾的暫存檔，成功才改名成 dst；失敗時不留半成品。原始檔要不要刪由呼叫端決定。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from groundedcoach.ingest.probe import (
    FFMPEG,
    FFPROBE,
    FORMAT_WHITELIST,
    PROBE_TIMEOUT_SEC,
    PROTOCOL_WHITELIST,
    IngestError,
    VideoFacts,
    ffmpeg_url,
    probe,
)

NORMALIZED_NAME = "normalized.mp4"
DURATION_TOLERANCE_SEC = 0.5  # 容器與影片軌的秒數常差零點幾秒；60.2 秒的片不算超過 60 秒
SHORT_OUTPUT_TOLERANCE_SEC = 0.5  # 轉完比原本短超過這個（且超過 5%）＝沒解完
X264_PRESET = "veryfast"  # Pi 上太慢就改更快的預設（ultrafast），畫質對骨架影響不大
X264_CRF = "23"
PASSTHROUGH_CODECS = ("h264",)
PASSTHROUGH_PIX_FMTS = ("yuv420p", "yuvj420p")
PROGRESS_STEP_PCT = 5  # 進度每多 5% 才發一則事件，免得 run log 太長
STDERR_KEEP = 4000

# ffmpeg 的錯誤訊息裡表示「這台解不了這種編碼」的寫法（其他非 0 結束都算 decode_failed）
_UNSUPPORTED_RE = re.compile(
    r"Decoder \(codec [^)]*\) not found|No decoder|Decoding requested, but no decoder"
    r"|doesn't support hardware accelerated|Failed to get pixel format|Unsupported codec"
    r"|Unknown decoder|is not supported by this",
    re.IGNORECASE,
)
_ENCODER_MISSING_RE = re.compile(r"Unknown encoder|Encoder not found|encoder .* not found", re.I)
_DISK_FULL_RE = re.compile(r"No space left on device", re.I)

Mode = Literal["passthrough", "transcode"]
ProgressFn = Callable[[int, int], None]


@dataclass(frozen=True)
class NormalizeResult:
    mode: Mode
    source: VideoFacts
    output: VideoFacts
    reasons: tuple[str, ...]  # 為什麼要轉檔（快速路徑時是空的）
    ms: int

    def summary(self) -> dict[str, Any]:
        """給 ctx.data 與 log：沒有路徑。"""
        return {
            "mode": self.mode,
            "reasons": list(self.reasons),
            "ms": self.ms,
            "source": self.source.to_dict(),
            "output": self.output.to_dict(),
        }


# ---- 判斷 ----


def limited_side(width: int, height: int) -> int:
    """受 max_side 限制的那一邊：短邊（720p 的定義；見模組說明）。"""
    return min(width, height)


def transcode_reasons(facts: VideoFacts, max_side: int) -> tuple[str, ...]:
    """要轉檔的理由；空的＝可以走快速路徑（只重新封裝）。"""
    reasons = []
    if facts.codec not in PASSTHROUGH_CODECS:
        reasons.append(f"codec {facts.codec}")
    if facts.pix_fmt not in PASSTHROUGH_PIX_FMTS or facts.bit_depth != 8:
        reasons.append(f"pix_fmt {facts.pix_fmt}")
    if facts.rotation:
        reasons.append(f"rotation {facts.rotation}")
    if limited_side(facts.width, facts.height) > max_side:
        reasons.append(f"size {facts.width}x{facts.height}")
    return tuple(reasons)


def target_size(facts: VideoFacts, max_side: int) -> tuple[int, int]:
    """轉正後縮到 limited_side ≤ max_side，寬高取偶數（yuv420p 要求），不放大。"""
    w, h = facts.display_size
    scale = min(1.0, max_side / limited_side(w, h))

    def even(x: float) -> int:
        return max(2, round(x * scale) // 2 * 2)

    return even(w), even(h)


_CODECS: dict[str, frozenset[str]] = {}  # ffmpeg 路徑 → 解得了的編碼；只記成功的結果


def decodable_codecs(ffmpeg: str = FFMPEG) -> frozenset[str]:
    """這台 ffmpeg 解得了的影片編碼（`ffmpeg -codecs` 第一欄是 D 的）。第一次查完就記住。

    查不到（ffmpeg 不在、超時、列表是空的）丟 IngestError，不記住：下一份工作會再查一次。
    """
    if ffmpeg in _CODECS:
        return _CODECS[ffmpeg]
    try:
        out = subprocess.run(
            [ffmpeg, "-hide_banner", "-codecs"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SEC,
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise IngestError("internal", "ffmpeg is not installed on this machine") from None
    except subprocess.TimeoutExpired:
        raise IngestError("timeout", "ffmpeg -codecs did not answer in time") from None
    names = set()
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] == "D" and parts[0][2] == "V":
            names.add(parts[1])
    if not names:
        raise IngestError("internal", "ffmpeg did not list any video decoders")
    _CODECS[ffmpeg] = frozenset(names)
    return _CODECS[ffmpeg]


def check_decodable(facts: VideoFacts, *, ffmpeg: str = FFMPEG) -> None:
    if facts.codec not in decodable_codecs(ffmpeg):
        raise IngestError("unsupported_codec", f"this server cannot decode {facts.codec} video")


def check_duration(facts: VideoFacts, max_duration_sec: float | None) -> None:
    if max_duration_sec is None or facts.duration_sec is None:
        return
    if facts.duration_sec > max_duration_sec + DURATION_TOLERANCE_SEC:
        raise IngestError(
            "video_too_long",
            f"video is {facts.duration_sec:.1f}s; the limit is {max_duration_sec:g}s",
        )


# ---- ffmpeg 子程序 ----


def ffmpeg_command(
    src: Path,
    out: Path,
    facts: VideoFacts,
    *,
    mode: Mode,
    max_side: int,
    cap_sec: float | None = None,
    ffmpeg: str = FFMPEG,
) -> list[str]:
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-protocol_whitelist",
        PROTOCOL_WHITELIST,
        "-format_whitelist",
        FORMAT_WHITELIST,
        "-i",
        ffmpeg_url(src),
    ]
    if cap_sec is not None:
        cmd += ["-t", f"{cap_sec:g}"]
    cmd += ["-map", f"0:{facts.stream_index}", "-an", "-sn", "-dn"]
    cmd += ["-map_metadata", "-1", "-map_chapters", "-1"]
    if mode == "passthrough":
        cmd += ["-c:v", "copy"]
    else:
        w, h = target_size(facts, max_side)
        # 轉正由 ffmpeg 自動做（autorotate 會在這串濾鏡前面加上轉向，輸出不留旋轉資訊）
        cmd += ["-vf", f"scale={w}:{h},setsar=1"]
        cmd += ["-c:v", "libx264", "-preset", X264_PRESET, "-crf", X264_CRF]
        cmd += ["-pix_fmt", "yuv420p"]
    cmd += ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-f", "mp4"]
    cmd.append(ffmpeg_url(out))
    return cmd


async def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
    with contextlib.suppress(Exception):
        await asyncio.shield(proc.wait())


async def run_ffmpeg(
    cmd: list[str],
    *,
    timeout_sec: float,
    on_out_time: Callable[[float], None] | None = None,
) -> tuple[int, str]:
    """跑 ffmpeg（-progress pipe:1）；回 (結束碼, stderr 尾段)。超時 → IngestError(timeout)。

    被取消（例：流程總管判這一站逾時）時先砍掉 ffmpeg 再把 CancelledError 往上丟。
    """
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise IngestError("internal", "ffmpeg is not installed on this machine") from None

    async def read_progress() -> None:
        assert proc.stdout is not None
        async for raw in proc.stdout:
            key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
            if key in ("out_time_us", "out_time_ms") and on_out_time is not None:
                with contextlib.suppress(ValueError):
                    on_out_time(int(value) / 1_000_000)  # 兩個鍵的單位都是微秒

    async def read_stderr() -> bytes:
        assert proc.stderr is not None
        return await proc.stderr.read()

    try:
        _, err, rc = await asyncio.wait_for(
            asyncio.gather(read_progress(), read_stderr(), proc.wait()), timeout=timeout_sec
        )
    except asyncio.TimeoutError:
        await _kill(proc)
        raise IngestError(
            "timeout", f"converting the video took longer than {timeout_sec:g}s"
        ) from None
    except BaseException:
        await _kill(proc)
        raise
    return rc, err.decode("utf-8", "replace")[-STDERR_KEEP:]


def _ffmpeg_failure(rc: int, stderr: str, facts: VideoFacts) -> IngestError:
    if _ENCODER_MISSING_RE.search(stderr):
        return IngestError("internal", "the libx264 encoder is missing on this machine")
    if _DISK_FULL_RE.search(stderr):
        return IngestError("internal", "the server ran out of disk space while converting")
    if _UNSUPPORTED_RE.search(stderr):
        return IngestError("unsupported_codec", f"this server cannot decode {facts.codec} video")
    return IngestError("decode_failed", f"the video could not be decoded (ffmpeg exit {rc})")


def _log_stderr(stderr: str, src: Path) -> None:
    text = stderr.replace(str(src.resolve()), "<upload>").strip()
    if text:
        print(f"[ingest] ffmpeg stderr (tail): {text[-1000:]}", file=sys.stderr, flush=True)


# ---- 主流程 ----


async def normalize_async(
    src: Path | str,
    dst: Path | str,
    *,
    max_side: int = 720,
    timeout_sec: float = 300.0,
    max_duration_sec: float | None = None,
    on_progress: ProgressFn | None = None,
    ffmpeg: str = FFMPEG,
    ffprobe: str = FFPROBE,
) -> NormalizeResult:
    """檢查並正規化 src → dst（mp4）。失敗丟 IngestError（code 見模組說明），不留 dst。

    on_progress(current, total)：轉檔進度百分比（0–100 的整數），每多 PROGRESS_STEP_PCT 才呼叫；
    在呼叫端的 event loop 裡呼叫（可以直接接 ctx.progress）。
    """
    src, dst = Path(src), Path(dst)
    t0 = time.perf_counter()
    deadline = t0 + timeout_sec

    def remaining() -> float:
        left = deadline - time.perf_counter()
        if left <= 0:
            raise IngestError("timeout", f"checking the video took longer than {timeout_sec:g}s")
        return left

    async def probe_async(path: Path) -> VideoFacts:
        limit = min(PROBE_TIMEOUT_SEC, remaining())
        return await asyncio.to_thread(probe, path, timeout_sec=limit, ffprobe=ffprobe)

    facts = await probe_async(src)
    check_duration(facts, max_duration_sec)
    reasons = transcode_reasons(facts, max_side)
    mode: Mode = "transcode" if reasons else "passthrough"
    if mode == "transcode":  # 第一次要跑 ffmpeg -codecs，丟到執行緒，不卡住 API 的 event loop
        await asyncio.to_thread(check_decodable, facts, ffmpeg=ffmpeg)

    # 只轉到上限再多 1 秒，轉完再量：檔頭沒寫秒數、或寫的比實際短（騙過上面的檢查）都擋得到
    cap = None if max_duration_sec is None else max_duration_sec + 1

    total = facts.duration_sec or cap
    last_pct = -PROGRESS_STEP_PCT

    def out_time(sec: float) -> None:
        nonlocal last_pct
        if on_progress is None or not total:
            return
        pct = max(0, min(99, int(100 * sec / total)))
        if pct >= last_pct + PROGRESS_STEP_PCT:
            last_pct = pct
            on_progress(pct, 100)

    tmp = dst.with_name(f".{dst.name}.part")
    cmd = ffmpeg_command(src, tmp, facts, mode=mode, max_side=max_side, cap_sec=cap, ffmpeg=ffmpeg)
    try:
        rc, stderr = await run_ffmpeg(cmd, timeout_sec=remaining(), on_out_time=out_time)
        if rc != 0:
            _log_stderr(stderr, src)
            raise _ffmpeg_failure(rc, stderr, facts)
        output = await probe_async(tmp)
        _check_output(facts, output, max_side=max_side, max_duration_sec=max_duration_sec)
        os.replace(tmp, dst)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
    if on_progress is not None:
        on_progress(100, 100)
    ms = round((time.perf_counter() - t0) * 1000)
    return NormalizeResult(mode=mode, source=facts, output=output, reasons=reasons, ms=ms)


def _check_output(
    source: VideoFacts, output: VideoFacts, *, max_side: int, max_duration_sec: float | None
) -> None:
    """轉完再驗一次：秒數沒有少太多、沒有超過上限、格式真的是骨架分析要的。

    原片的秒數是拿容器的、而且有聲音軌時，不比「少太多」：那個秒數可能是聲音的長度。
    """
    container_with_audio = source.duration_from_container and source.has_audio
    if source.duration_sec is not None and not container_with_audio:
        got = output.duration_sec or 0.0
        short = source.duration_sec - got
        if short > max(SHORT_OUTPUT_TOLERANCE_SEC, 0.05 * source.duration_sec):
            raise IngestError(
                "decode_failed",
                f"only {got:.1f}s of {source.duration_sec:.1f}s could be decoded",
            )
    check_duration(output, max_duration_sec)
    problems = []
    if output.codec != "h264" or output.pix_fmt not in PASSTHROUGH_PIX_FMTS:
        problems.append(f"{output.codec}/{output.pix_fmt}")
    if output.rotation:
        problems.append(f"rotation {output.rotation}")
    if limited_side(output.width, output.height) > max_side:
        problems.append(f"size {output.width}x{output.height}")
    if output.has_audio:
        problems.append("audio track")
    if problems:
        raise IngestError("internal", "normalized video is not as expected: " + ", ".join(problems))


def normalize(
    src: Path | str,
    dst: Path | str,
    *,
    max_side: int = 720,
    timeout_sec: float = 300.0,
    max_duration_sec: float | None = None,
    on_progress: ProgressFn | None = None,
    ffmpeg: str = FFMPEG,
    ffprobe: str = FFPROBE,
) -> NormalizeResult:
    """normalize_async 的同步版（測試與指令列用；event loop 裡請用 normalize_async）。"""
    return asyncio.run(
        normalize_async(
            src,
            dst,
            max_side=max_side,
            timeout_sec=timeout_sec,
            max_duration_sec=max_duration_sec,
            on_progress=on_progress,
            ffmpeg=ffmpeg,
            ffprobe=ffprobe,
        )
    )


def resolve_video_ref(video_ref: str | None, runs_dir: Path) -> Path:
    """video_ref（相對 $GC_RUNS_DIR，D1e 存上傳檔的位置）→ 絕對路徑；不在 runs_dir 底下就拒絕。

    API 收下檔案後才會有工作，找不到檔＝後端自己出錯：照 C1c 錯誤代碼表回 internal。
    """
    ref = (video_ref or "").strip()
    if not ref:
        raise IngestError("internal", "job has no video_ref")
    base = runs_dir.resolve()
    path = (base / ref).resolve()
    if Path(ref).is_absolute() or ".." in Path(ref).parts or not path.is_relative_to(base):
        raise IngestError("internal", "video_ref must be a path inside GC_RUNS_DIR")
    if not path.is_file():
        raise IngestError("internal", "the uploaded video is not on disk")
    return path
