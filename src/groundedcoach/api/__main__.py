"""`uv run python -m groundedcoach.api`：只綁 127.0.0.1，埠用 GC_API_PORT（預設 8080）。

拒絕啟動（結束碼 1、stderr 印一行原因）：沒設 GC_API_OPEN=1 又沒有守門模組、
設定值不合法、fixture runner 找不到合約範例檔。
"""

from __future__ import annotations

import os
import sys

from groundedcoach.errors import GCError


def main() -> int:
    from groundedcoach.api.app import create_app
    from groundedcoach.api.settings import HOST, load_api_settings

    try:
        settings = load_api_settings()
        app = create_app(settings)
    except GCError as e:
        print(f"groundedcoach.api: {e}", file=sys.stderr)
        return 1

    import uvicorn

    print(
        f"[api] http://{HOST}:{settings.port} runner={settings.runner} "
        f"runs_dir={settings.runs_dir}",
        file=sys.stderr,
    )
    uvicorn.run(
        app,
        host=HOST,
        port=settings.port,
        log_level=os.environ.get("GC_API_LOG_LEVEL", "info"),
        # uvicorn 的存取紀錄會印整個網址（含影片簽名網址的 ?exp=…&sig=…，D8b1）；
        # 每次呼叫已經記在 runs/api_access.jsonl（守門的 AccessLog，不記查詢字串）
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
