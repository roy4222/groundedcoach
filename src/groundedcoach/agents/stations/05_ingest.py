"""05 上傳檢查與轉檔（D7a2）：排在骨架站之前，把 ctx.video_ref 換成正規化後的檔。

- 不是影片、太長、壞掉、解不了、超時 → 這一站 failed，error.code 是 not_a_video、video_too_long、
  decode_failed、unsupported_codec、timeout（C1c 的錯誤代碼表）；必要站，後面的站不會跑。
- 成功：uploads/<job_id>/normalized.mp4（h264、yuv420p、轉正、短邊 ≤ GC_INGEST_MAX_SIDE、沒有聲音
  與中繼資料），原始上傳檔立刻刪掉（GC_INGEST_KEEP_ORIGINAL=1 才留）。失敗時原始檔留著，給 D7a3 清。
- 進度：轉檔百分比（current／total＝0–100）。log 印一行 `ingest: passthrough|transcode …`。
- 工作從既有 session 開始（options.start_from_session）時跳過。
- 這一站只處理檔案，不是 MCP 工具，所以直接用 groundedcoach.ingest（不經 ctx.mcp）。
"""

from __future__ import annotations

import sys

from groundedcoach.agents.base import JobContext, Station, StationError, starts_from_session
from groundedcoach.config import load_settings
from groundedcoach.ingest import (
    NORMALIZED_NAME,
    IngestError,
    IngestSettingsError,
    load_ingest_settings,
    normalize_async,
    resolve_video_ref,
)


def _describe(facts: dict) -> str:
    fps = f"{facts['fps']:g}fps" if facts.get("fps") else "?fps"
    sec = f"{facts['duration_sec']:.1f}s" if facts.get("duration_sec") else "?s"
    rot = f" rot{facts['rotation']}" if facts.get("rotation") else ""
    audio = " +audio" if facts.get("has_audio") else ""
    return (
        f"{facts['codec']} {facts['pix_fmt']} {facts['width']}x{facts['height']}"
        f"{rot} {fps} {sec}{audio}"
    )


class IngestStation(Station):
    name = "ingest"
    display_name = "Check video"
    required = True
    skip_if = starts_from_session

    async def run(self, ctx: JobContext) -> None:
        try:
            settings = load_ingest_settings()
        except IngestSettingsError as e:
            raise StationError("internal", str(e)) from None
        runs_dir = load_settings().runs_dir.resolve()
        try:
            src = resolve_video_ref(ctx.video_ref, runs_dir)
            dst = src.with_name(NORMALIZED_NAME)
            result = await normalize_async(
                src,
                dst,
                max_side=settings.max_side,
                timeout_sec=settings.timeout_sec,
                max_duration_sec=settings.max_duration_sec,
                on_progress=ctx.progress,
            )
        except IngestError as e:
            raise StationError(e.code, e.message) from None

        ctx.video_ref = dst.relative_to(runs_dir).as_posix()
        summary = result.summary()
        ctx.data["ingest"] = summary
        if not settings.keep_original and src != dst:
            try:
                src.unlink(missing_ok=True)
            except OSError as e:  # 轉檔已經成功：刪不掉只記 log，留給 D7a3 的到期清理
                print(
                    f"ingest: could not delete the original upload ({e.strerror})", file=sys.stderr
                )
        print(
            f"ingest: {result.mode} job={ctx.job_id} {_describe(summary['source'])}"
            f" -> {_describe(summary['output'])} ({result.ms} ms)",
            file=sys.stderr,
            flush=True,
        )


station = IngestStation()
