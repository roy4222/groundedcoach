"""POST /api/jobs（上傳影片，回 202＋job_id）、GET /api/jobs/{job_id}（合約 JobStatus）。"""

from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import PurePosixPath

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from groundedcoach.api.app import error_response
from groundedcoach.api.jobs import (
    JobRequest,
    execute,
    make_event,
    ms_between,
    new_job_id,
    now_iso,
    session_id_for,
)
from groundedcoach.api.settings import LANGS
from groundedcoach.counting.rules import list_exercises

USER_ID_RE = re.compile(r"^[a-z0-9_-]{3,64}$")  # C1c 的 UserProfile.user_id
EXT_RE = re.compile(r"^\.[a-z0-9]{1,8}$")
CHUNK = 1 << 20
_TRUE, _FALSE = {"true", "1"}, {"false", "0"}


class BadRequest(Exception):
    pass


def _text(form, name: str) -> str | None:
    v = form.get(name)
    if v is None:
        return None
    if not isinstance(v, str):
        raise BadRequest(f"field {name} must be text, not a file")
    return v.strip()


def _bool(form, name: str) -> bool:
    v = _text(form, name)
    if v is None or v == "":
        return False
    if v.lower() in _TRUE:
        return True
    if v.lower() in _FALSE:
        return False
    raise BadRequest(f"field {name} must be true or false, got {v!r}")


def _validate(form, settings) -> dict:
    exercise = _text(form, "exercise")
    if not exercise:
        raise BadRequest("missing field: exercise")
    allowed = list_exercises(settings.exercises_dir)
    if exercise not in allowed:
        raise BadRequest(f"unknown exercise {exercise!r}; allowed: {', '.join(allowed)}")
    user_id = _text(form, "user_id")
    if not user_id:
        raise BadRequest("missing field: user_id")
    if not USER_ID_RE.match(user_id):
        raise BadRequest("user_id must match ^[a-z0-9_-]{3,64}$")
    lang = _text(form, "lang") or settings.default_lang
    if lang not in LANGS:
        raise BadRequest(f"lang must be one of {', '.join(LANGS)}, got {lang!r}")
    video = form.get("video")
    if not isinstance(video, UploadFile):
        raise BadRequest("missing file field: video")
    return {
        "exercise": exercise,
        "user_id": user_id,
        "lang": lang,
        "video": video,
        "options": {
            "consent_cloud": _bool(form, "consent_cloud"),
            "compare": _bool(form, "compare"),
        },
    }


def _copy(src, dest) -> None:
    src.seek(0)
    with open(dest, "wb") as out:
        shutil.copyfileobj(src, out, CHUNK)  # 一次 1 MB，不整包讀進記憶體


async def create_job(request: Request):
    created_at = now_iso()
    st = request.app.state
    store, settings = st.jobs, st.settings
    # Starlette 解析 multipart 時，檔案超過 1 MB 就落到暫存檔，不整包放記憶體
    form = await request.form(max_files=1, max_fields=20)
    try:
        try:
            fields = _validate(form, settings)
        except BadRequest as e:
            return error_response(400, "bad_request", str(e))
        job_id = new_job_id()
        suffix = PurePosixPath(fields["video"].filename or "").suffix.lower()
        ext = suffix if EXT_RE.match(suffix) else ""  # 只取副檔名；原檔名不落地
        up_dir = store.upload_dir(job_id)
        up_dir.mkdir(parents=True, exist_ok=False)
        dest = up_dir / f"source{ext}"
        try:
            await run_in_threadpool(_copy, fields["video"].file, dest)
        except Exception:
            shutil.rmtree(up_dir, ignore_errors=True)
            raise
    finally:
        await form.close()

    req = JobRequest(
        job_id=job_id,
        session_id=session_id_for(job_id),
        user_id=fields["user_id"],
        exercise=fields["exercise"],
        lang=fields["lang"],
        video_ref=dest.relative_to(settings.runs_dir).as_posix(),
        created_at=created_at,
        options=fields["options"],
    )
    store.create(req)
    uploaded = make_event(job_id, "upload", "Upload", "end", "done")
    uploaded["ms"] = ms_between(created_at, uploaded["ts"])  # 上傳完成＝收到請求到存檔完成
    store.on_event(job_id, uploaded)
    task = asyncio.create_task(execute(req, store, st.runner))
    st.tasks.add(task)
    task.add_done_callback(st.tasks.discard)
    # 合約 JobCreated：只有 job_id；進度用 GET /api/jobs/{job_id} 查
    return JSONResponse(
        {"job_id": job_id}, status_code=202, headers={"Location": f"/api/jobs/{job_id}"}
    )


async def get_job(request: Request):
    status = request.app.state.jobs.get(request.path_params["job_id"])
    if status is None:
        return error_response(404, "not_found", "job not found")
    return JSONResponse(status)


routes = [
    Route("/api/jobs", create_job, methods=["POST"]),
    Route("/api/jobs/{job_id}", get_job, methods=["GET"]),
]
