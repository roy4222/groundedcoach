"""GET /api/sessions/{session_id}/keyframes/{keyframe_id}：回一張關鍵幀 JPEG（D2a3，ROY-656）。

路徑以合約 C1 步驟 1 為準；keyframe_id＝session 的 keyframes[].id（例：rep1_bottom）。
檔案在 `$GC_RUNS_DIR/keyframes/<session_id>/<keyframe_id>.jpg`（runs_dir 從 app.state.settings 拿）。
id 不合格、檔案不存在、解析後落在關鍵幀資料夾外（../、編碼過的 ..、絕對路徑、symlink）一律 404，
而且不讀檔。錯誤格式照合約：{error:{code,message}}。
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from groundedcoach.vision.keyframes import resolve_keyframe

# 個人影像：不讓瀏覽器或中間的快取留副本
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def read_keyframe(path: Path) -> bytes:
    """唯一讀檔的地方（測試用它確認被擋的請求沒有讀到檔）。檔案 200 KB 以下，一次讀完。

    resolve_keyframe 檢查完到這裡讀之間，檔案可能被換成 symlink：用 O_NOFOLLOW 開、
    開了再確認是一般檔，不是就丟 OSError（端點回 404）。
    """
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"not a regular file: {path}")
        return f.read()


def _not_found() -> JSONResponse:
    return JSONResponse(
        {"error": {"code": "not_found", "message": "keyframe not found"}}, status_code=404
    )


async def get_keyframe(request: Request) -> Response:
    path = await run_in_threadpool(  # 檔案系統的事不卡 event loop
        resolve_keyframe,
        request.app.state.settings.runs_dir,
        request.path_params["session_id"],
        request.path_params["keyframe_id"],
    )
    if path is None:
        return _not_found()
    try:
        data = await run_in_threadpool(read_keyframe, path)
    except OSError:  # 剛好被 purge 掉
        return _not_found()
    return Response(data, media_type="image/jpeg", headers=HEADERS)


routes = [
    Route("/api/sessions/{session_id}/keyframes/{keyframe_id}", get_keyframe, methods=["GET"]),
]
