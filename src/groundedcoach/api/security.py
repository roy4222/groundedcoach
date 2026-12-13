"""守門入口（D7a1）：D1e 預先登記的掛點 `groundedcoach.api.security` 只呼叫 install(app)。

預設關門：沒設 GC_API_KEYS 又沒設 GC_API_OPEN=1 → GCError，`python -m groundedcoach.api`
印一行原因、結束碼 1。GC_API_OPEN=1 時不查示範碼、不限流（印一行警告）；大小上限、
來源檢查、/mcp 不對外、存取紀錄照常。GC_API_NO_CODE=1 只不查示範碼，限流照常（也印一行警告）。
細節見 guard.py、upload_guard.py、docs/security/api.md。
"""

from __future__ import annotations

import sys

from groundedcoach.api import guard, upload_guard
from groundedcoach.api.guard_settings import settings_for


def install(app) -> None:
    settings = settings_for(app)
    if settings.open:
        print(
            "[api] WARNING: GC_API_OPEN=1: demo code and rate limits are OFF "
            "(size limit, CORS, /mcp block and access log stay on)",
            file=sys.stderr,
        )
    elif settings.no_code:
        print(
            "[api] WARNING: GC_API_NO_CODE=1: demo code is OFF; rate limits stay on "
            "(size limit, CORS, /mcp block and access log stay on too)",
            file=sys.stderr,
        )
    guard.install(app)
    upload_guard.install(app)
