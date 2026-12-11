"""GET /api/sessions/{session_id}/video：回這一場上傳的影片，支援 Range（D8b1，ROY-620）。

合約 contracts/src/session.ts 的選填端點；iPhone Safari 播影片一定先送 Range，要回 206。
瀏覽器的 <video> 帶不了示範碼，所以這個端點標 gc_auth="signed"：帶示範碼，或帶
`GET /api/sessions/{id}` 回的 media.video_url（有時效的簽名網址）都可以（守門在 guard.py）。
上傳過、但影片已照保存期限清掉（D7a3）→ 410 media_expired；其他沒有影片的情況
（不是上傳的、還沒分析完、id 不對）→ 404 not_found。
"""

from __future__ import annotations

import os

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.api.media_urls import uploaded_job, video_path, video_type

# 個人影像：不讓瀏覽器或中間的快取留副本
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _find(store, session_id: str):
    """(路徑, stat) 或 (None, 錯誤回應)。stat 在這裡做，FileResponse 不再自己 stat。"""
    path = video_path(store, session_id)
    if path is not None:
        try:
            return path, os.stat(path)
        except OSError:  # 剛好被清掉
            pass
    if uploaded_job(store, session_id) is not None:
        return None, error_response(410, "media_expired", "this session's video has been deleted")
    return None, error_response(404, "not_found", "this session has no video")


async def get_video(request: Request) -> Response:
    store, sid = request.app.state.jobs, request.path_params["session_id"]
    path, found = await run_in_threadpool(_find, store, sid)
    if path is None:
        return found
    # FileResponse 自己處理 Range（206、416）與 Accept-Ranges
    return FileResponse(path, media_type=video_type(path), headers=HEADERS, stat_result=found)


get_video.gc_auth = "signed"

routes = [
    Route("/api/sessions/{session_id}/video", get_video, methods=["GET"]),
]
