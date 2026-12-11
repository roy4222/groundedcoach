"""GET /api/sessions/{session_id}（合約 Session，讀 $GC_RUNS_DIR/sessions）、
GET /api/sessions/{session_id}/report（合約 Report，經 ROY-675 的存檔層讀）。

回 session 時現場補 media（D8b1，ROY-620）：有上傳的影片就給有時效的簽名網址
`/api/sessions/{id}/video?exp=…&sig=…` 與到期時間；存檔裡的 session 不改。
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.api.media_urls import iso_utc, purge_deadline, signer_for, video_path


def with_media(sid: str, session: dict, store, signer) -> dict:
    """session 的 media 換成這次簽的網址；沒有影片就照存檔原樣（通常兩欄 null）。

    expires_at＝這個網址幾點不能用：簽名到期，或影片照保存期限被清掉，取早的那個。
    """
    video = video_path(store, sid)
    if video is None:
        return session
    exp = signer.expiry()
    deadline = purge_deadline(video)
    if deadline is not None and int(signer.clock()) < deadline < exp:
        exp = deadline
    media = dict(session.get("media") or {})
    media["video_url"] = signer.sign(f"/api/sessions/{sid}/video", exp)
    media["expires_at"] = iso_utc(exp)
    return {**session, "media": media}


async def get_session(request: Request):
    store, sid = request.app.state.jobs, request.path_params["session_id"]
    session = store.session(sid)
    if session is None:
        return error_response(404, "not_found", "session not found")
    session = await run_in_threadpool(with_media, sid, session, store, signer_for(request.app))
    return JSONResponse(session)


async def get_report(request: Request):
    try:
        report = request.app.state.jobs.report(request.path_params["session_id"])
    except ImportError:  # 報告正本在 ROY-675 的存檔層，還沒裝；代碼照 contracts/src/errors.ts
        return error_response(500, "internal", "report store is not installed")
    if report is None:
        return error_response(404, "not_found", "report not found")
    return JSONResponse(report)


routes = [
    Route("/api/sessions/{session_id}", get_session, methods=["GET"]),
    Route("/api/sessions/{session_id}/report", get_report, methods=["GET"]),
]
