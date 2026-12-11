"""90 到期清理（D7a3，ROY-634）：每份工作結束時順手刪掉過期的上傳影片、正規化影片與關鍵幀。

- 不是必要站：清理失敗不影響這份工作的結果，只把這一站標 failed。
- 這份工作自己的 `uploads/<job_id>/` 與 `keyframes/<session_id>/` 不刪（報告剛寫好，證據幀還要用）。
- 必要站失敗時總管會跳過這一站；那份工作留下的檔等下一份工作或手動指令
  `python -m groundedcoach.ingest.retention` 清。
- 保存期限讀 GC_RETENTION_HOURS（預設 24）；時間上限沿用 GC_ORCH_STATION_TIMEOUT，不另外定。
  別份同時在跑的工作不受保護：期限不要設得比一份工作跑完的時間還短（測試才用 1 秒）。
- 清理規則（只動 runs 目錄底下 uploads/、keyframes/ 的過期一般檔）寫在 ingest/retention.py。
"""

from __future__ import annotations

import asyncio
import logging

from groundedcoach.agents import JobContext, Station, StationError
from groundedcoach.config import load_settings
from groundedcoach.ingest import retention

logger = logging.getLogger(__name__)


class _Retention(Station):
    name = "retention"
    display_name = "Clean up expired files"
    required = False

    async def run(self, ctx: JobContext) -> None:
        runs_dir = load_settings().runs_dir
        if not runs_dir.exists():
            return  # 還沒有任何工作寫過檔，沒東西可清
        keep = {"uploads": {ctx.job_id}, "keyframes": {ctx.session_id or ""}}
        try:
            result = await asyncio.to_thread(
                retention.sweep, None, retention.default_older_than(), runs_dir=runs_dir, keep=keep
            )
        except retention.RetentionError as exc:
            # 訊息可能帶路徑：事件裡只放代碼與固定說明，細節進本機 log
            logger.warning("retention: %s", exc)
            raise StationError(
                "retention_refused", "runs dir or retention setting rejected"
            ) from exc
        ctx.data["retention"] = {
            "deleted": len(result.deleted),
            "removed_dirs": len(result.removed_dirs),
            "failed": len(result.failed),
        }
        for line in result.failed:
            logger.warning("retention: %s", line)
        if result.failed:
            raise StationError(
                "retention_failed", f"{len(result.failed)} files could not be deleted"
            )


station = _Retention()
